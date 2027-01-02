"""Tests for the rule that picks which test suites a change runs."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import select_suites

NOTHING = (False, False)
SERVICE_ONLY = (True, False)
EVERYTHING = (True, True)


def chosen(*paths: str) -> tuple[bool, bool]:
    """Give the suites a list of changed files selects.

    Args:
        *paths: Changed files, relative to the repository root.

    Returns:
        Whether the service suite and the model-package suites are selected.
    """
    selection = select_suites.select(paths)
    return selection.service, selection.models


class SelectTests(unittest.TestCase):
    """Which suites a list of changed files selects."""

    def test_documents_alone_select_nothing(self) -> None:
        """Markdown outside ``packages/`` is a document wherever it is."""
        self.assertEqual(chosen("CHANGELOG.md"), NOTHING)
        self.assertEqual(chosen("docs/guides/releasing.md", "README.md"), NOTHING)

    def test_markdown_in_a_package_is_code(self) -> None:
        """A package's tests read its Markdown, so it selects every suite."""
        self.assertEqual(chosen("packages/seldon-model-contract/SPEC.md"), EVERYTHING)

    def test_code_the_worker_does_not_use_selects_the_service_suite(self) -> None:
        """Web pages, the API and unrelated tests cannot change a forecast."""
        for path in (
            "app/seldon/web/templates/base.html",
            "app/seldon/web/views.py",
            "app/seldon/read/nights.py",
            "app/seldon/api/views.py",
            "app/seldon/tests/test_web.py",
            "deploy-contract.yaml",
        ):
            with self.subTest(path=path):
                self.assertEqual(chosen(path), SERVICE_ONLY)

    def test_code_the_worker_uses_selects_everything(self) -> None:
        """Builds, worker code and what the worker's tests load."""
        for path in (
            "app/Dockerfile",
            "app/seldon/forecasting/worker.py",
            "app/seldon/web/__init__.py",
            "app/seldon/read/__init__.py",
            "app/seldon/tests/test_forecast_worker.py",
            "app/seldon/tests/test_intake_engine.py",
            "app/seldon/tests/worker_unused_paths.py",
            ".github/workflows/tests.yml",
        ):
            with self.subTest(path=path):
                self.assertEqual(chosen(path), EVERYTHING)

    def test_an_unknown_file_selects_everything(self) -> None:
        """A new directory or file type is code until someone lists it."""
        self.assertEqual(chosen("new-directory/thing.xyz"), EVERYTHING)
        self.assertEqual(chosen("app/seldon/website/page.py"), EVERYTHING)
        self.assertEqual(chosen("docs/figure.png"), EVERYTHING)

    def test_documents_do_not_change_what_code_selects(self) -> None:
        """A mixed change selects what its code files alone select."""
        self.assertEqual(chosen("README.md", "app/seldon/web/views.py"), SERVICE_ONLY)
        self.assertEqual(chosen("README.md", "app/seldon/models.py"), EVERYTHING)


class ReasonTests(unittest.TestCase):
    """What the summary says about a selected suite."""

    def test_a_file_name_cannot_break_the_summary_table(self) -> None:
        """Whoever opens a pull request chooses its file names."""
        selection = select_suites.select(["a|`b`\n\u00e9.py", "c.py"])

        self.assertEqual(selection.service_reason, "`a\\|'b'\\n\\xe9.py` and 1 more")


class RepositoryTestCase(unittest.TestCase):
    """A temporary Git repository to compare commits in."""

    def setUp(self) -> None:
        """Create the repository with one commit and work inside it."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(directory.name)
        self.git("init", "--quiet", "--initial-branch=main")
        self.first = self.commit({"app/seldon/models.py": "one\n" * 50})

    def git(self, *arguments: str) -> str:
        """Run Git with a fixed identity.

        Args:
            *arguments: The Git command and its arguments.

        Returns:
            What Git printed, without the last newline.
        """
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.org"]
        return subprocess.run(
            ["git", *identity, *arguments], check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, files: dict[str, str]) -> str:
        """Write files and commit everything.

        Args:
            files: Content by path.

        Returns:
            The commit's hash.
        """
        for name, content in files.items():
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "change")
        return self.git("rev-parse", "HEAD")


class ChangeTests(RepositoryTestCase):
    """How each event finds its changed files."""

    def suites(self, event: str, before: str = "") -> tuple[bool, bool]:
        """Give the suites selected for the checked-out commit.

        Args:
            event: The GitHub event name.
            before: The commit before a push.

        Returns:
            Whether the service suite and the model-package suites are selected.
        """
        selection = select_suites.select_for_event(event, before)
        return selection.service, selection.models

    def test_a_push_compares_with_the_commit_before_it(self) -> None:
        """All of the pushed commits count, not only the last."""
        self.commit({"app/seldon/web/views.py": "page\n"})
        second = self.commit({"README.md": "text\n"})

        self.assertEqual(self.suites("push", self.first), SERVICE_ONLY)
        self.commit({"README.md": "more text\n"})
        self.assertEqual(self.suites("push", second), NOTHING)

    def test_a_pull_request_compares_with_its_base(self) -> None:
        """Changes that came from the base branch do not count."""
        self.git("switch", "--quiet", "--create", "topic")
        self.commit({"README.md": "text\n"})
        self.git("switch", "--quiet", "main")
        self.commit({"app/seldon/models.py": "two\n"})
        self.git("merge", "--quiet", "--no-ff", "--message", "merge", "topic")

        self.assertEqual(self.suites("pull_request"), NOTHING)

    def test_renaming_code_to_a_document_counts_as_code(self) -> None:
        """The old path is judged too."""
        Path("docs").mkdir()
        self.git("mv", "app/seldon/models.py", "docs/models.md")
        self.commit({})

        self.assertEqual(self.suites("push", self.first), EVERYTHING)

    def test_unusual_file_names_are_read_whole(self) -> None:
        """Git quotes such names by default, which would hide the suffix."""
        self.commit({"docs/caf\u00e9 notes.md": "text\n", 'docs/a "b"\n.md': "text\n"})

        self.assertEqual(self.suites("push", self.first), NOTHING)

    def test_an_unusable_comparison_selects_everything(self) -> None:
        """A new branch, a rewritten history and a non-merge checkout."""
        self.commit({"README.md": "text\n"})

        self.assertEqual(self.suites("push", "0" * 40), EVERYTHING)
        self.assertEqual(self.suites("push", "1" * 40), EVERYTHING)
        self.assertEqual(self.suites("push", ""), EVERYTHING)
        self.assertEqual(self.suites("pull_request"), EVERYTHING)

    def test_a_manual_run_selects_everything(self) -> None:
        """Whatever the last commit changed."""
        self.commit({"README.md": "text\n"})

        self.assertEqual(self.suites("workflow_dispatch"), EVERYTHING)


class ReportTests(RepositoryTestCase):
    """What the script hands to the workflow."""

    def test_writes_outputs_and_a_summary(self) -> None:
        """The jobs read the outputs; people read the summary."""
        self.commit({"app/seldon/web/views.py": "page\n"})
        output, summary = Path("output"), Path("summary")
        environment = {
            **os.environ,
            "EVENT_NAME": "push",
            "BEFORE_SHA": self.first,
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
        }

        subprocess.run(
            ["python3", select_suites.__file__],
            check=True,
            capture_output=True,
            env=environment,
        )

        self.assertEqual(output.read_text(), "service=true\nmodels=false\n")
        text = summary.read_text()
        self.assertRegex(text, r"Service.*\| Yes \|.*app/seldon/web/views\.py")
        self.assertRegex(text, r"Model packages.*\| No \|")


if __name__ == "__main__":
    unittest.main()
