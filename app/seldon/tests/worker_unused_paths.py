"""Paths a forecast worker does not use, so changing them skips its tests.

``.github/scripts/select_suites.py`` reads this list to decide whether a change
needs the model-package tests, which build both forecaster images. Any code
that is not listed runs them, so leave a path out when in doubt. The service
suite covers everything here on every code change.

``test_worker_imports.py`` fails when a worker, or a test of one, loads a module
listed here. Standard library only: the script runs outside the image.
"""

#: Relative to the repository root. A trailing slash covers a directory.
UNUSED = (
    ".gitignore",
    "deploy-contract.yaml",
    "app/seldon/api/",
    "app/seldon/comparison/",
    "app/seldon/mcp/",
    "app/seldon/read/",
    "app/seldon/replay/",
    "app/seldon/tests/",
    "app/seldon/web/",
)

#: Used after all, though inside a directory above.
USED = (
    "app/seldon/read/__init__.py",
    "app/seldon/web/__init__.py",
    "app/seldon/tests/__init__.py",
    "app/seldon/tests/fixtures/",
    "app/seldon/tests/test_alert_report.py",
    "app/seldon/tests/test_forecast_worker.py",
    "app/seldon/tests/test_forecast_worker_concurrency.py",
    "app/seldon/tests/test_intake_engine.py",
    "app/seldon/tests/test_packaging.py",
    "app/seldon/tests/worker_unused_paths.py",
)


def _listed(path: str, entries: tuple[str, ...]) -> bool:
    """Say whether a path is one of the entries or inside one.

    Args:
        path: A file, relative to the repository root.
        entries: Files, and directories with a trailing slash.

    Returns:
        True when an entry covers the path.
    """
    return any(
        path.startswith(entry) if entry.endswith("/") else path == entry
        for entry in entries
    )


def worker_uses(path: str) -> bool:
    """Say whether a change to a file could matter to a forecast worker.

    Args:
        path: A file, relative to the repository root.

    Returns:
        False only for a listed path.
    """
    return _listed(path, USED) or not _listed(path, UNUSED)
