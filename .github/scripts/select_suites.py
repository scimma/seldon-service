"""Pick the test suites a change needs, for .github/workflows/tests.yml.

- Only documents changed: no suite.
- Any code changed: the service suite.
- Code a forecast worker may use changed: the model-package suites as well.

A document is a Markdown file outside ``packages/``; the packages' tests read
theirs. Every other file is code. ``app/seldon/tests/worker_unused_paths.py``
lists the code a worker does not use.

When the changed files cannot be worked out, every suite runs.
"""

import logging
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app" / "seldon" / "tests"))

from worker_unused_paths import worker_uses  # noqa: E402

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Selection:
    """The suites to run, and why.

    Attributes:
        service: Run the service suite.
        models: Run both forecasters' model-package suites.
        service_reason: Why the service suite was or was not selected.
        models_reason: Why the model-package suites were or were not selected.
    """

    service: bool
    models: bool
    service_reason: str
    models_reason: str


def is_document(path: str) -> bool:
    """Say whether a file is a document.

    Args:
        path: A file, relative to the repository root.

    Returns:
        True for Markdown outside ``packages/``.
    """
    return path.endswith(".md") and not path.startswith("packages/")


def select(paths: Sequence[str]) -> Selection:
    """Pick the suites for a list of changed files.

    Args:
        paths: Changed files, relative to the repository root.

    Returns:
        The suites to run.
    """
    code = [path for path in paths if not is_document(path)]
    worker = [path for path in code if worker_uses(path)]
    return Selection(
        service=bool(code),
        models=bool(worker),
        service_reason=_reason(code, "no code changed"),
        models_reason=_reason(worker, "nothing a forecast worker uses changed"),
    )


def _reason(paths: Sequence[str], otherwise: str) -> str:
    """Name the first file that selected a suite.

    Args:
        paths: The files that selected it.
        otherwise: What to say when there are none.

    Returns:
        A short phrase for the summary.
    """
    if not paths:
        return otherwise
    # A file name is the author's text: keep it inside one table cell.
    name = ascii(paths[0])[1:-1].replace("`", "'").replace("|", "\\|")
    more = f" and {len(paths) - 1} more" if len(paths) > 1 else ""
    return f"`{name}`{more}"


def _everything(reason: str) -> Selection:
    """Select every suite.

    Args:
        reason: Why.

    Returns:
        The selection.
    """
    return Selection(True, True, reason, reason)


def changed_files(before: str, after: str) -> list[str]:
    """List the files that differ between two commits.

    A renamed file is listed under both names.

    Args:
        before: The older commit.
        after: The newer commit.

    Returns:
        Paths relative to the repository root.

    Raises:
        subprocess.CalledProcessError: If Git cannot compare the commits.
    """
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", before, after, "--"],
        check=True,
        capture_output=True,
    )
    return [os.fsdecode(name) for name in result.stdout.split(b"\0") if name]


def select_for_event(event: str, before: str) -> Selection:
    """Pick the suites for the checked-out commit.

    Args:
        event: The GitHub event name.
        before: For a push, the commit the branch was at before it.

    Returns:
        The suites to run.
    """
    if event == "pull_request":
        # GitHub checks out the merge of the pull request into its base, whose
        # first parent is the base.
        revisions = ("HEAD^1", "HEAD")
    elif event == "push":
        revisions = (before, "HEAD")
    else:
        return _everything("started by hand")
    try:
        if event == "pull_request":  # fails unless HEAD is a merge
            subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", "HEAD^2"],
                check=True,
                capture_output=True,
            )
        return select(changed_files(*revisions))
    except subprocess.CalledProcessError:
        logger.warning("Could not compare %s with %s", *revisions)
        return _everything("the changed files could not be worked out")


def main() -> None:
    """Write the selection to the workflow's outputs and summary."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    selection = select_for_event(
        os.environ["EVENT_NAME"], os.environ.get("BEFORE_SHA", "")
    )
    logger.info("%s", selection)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"service={str(selection.service).lower()}\n")
        output.write(f"models={str(selection.models).lower()}\n")
    rows = (
        ("Service and contract tests", selection.service, selection.service_reason),
        ("Model packages, both forecasters", selection.models, selection.models_reason),
    )
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write("| Suite | Selected | Why |\n|---|---|---|\n")
        for name, chosen, reason in rows:
            summary.write(f"| {name} | {'Yes' if chosen else 'No'} | {reason} |\n")


if __name__ == "__main__":
    main()
