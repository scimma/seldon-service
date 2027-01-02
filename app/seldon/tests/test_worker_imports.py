"""The list of paths a forecast worker does not use stays true.

A change to a listed path skips the model-package tests, so a worker that came
to depend on one would go untested.
"""

import json
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from seldon.tests.worker_unused_paths import worker_uses

# Django's startup checks also load the web, API and chat code. They are left
# out: a change there that stops a worker starting also stops the service suite.
PROBE = """
import importlib, json, sys
import django

django.setup()
from django.core.management import load_command_class

load_command_class("seldon", "forecast_worker")
for name in sys.argv[1:]:
    importlib.import_module(name)
files = [getattr(module, "__file__", None) for module in list(sys.modules.values())]
print(json.dumps([file for file in files if file]))
"""


def loaded_paths() -> set[str]:
    """List the files under ``app/`` that a worker and its tests load.

    Returns:
        Paths relative to the repository root.
    """
    base = Path(settings.BASE_DIR)
    tests = [
        f"seldon.tests.{path.stem}"
        for pattern in ("test_forecast_worker*.py", "test_packaging.py")
        for path in (base / "seldon" / "tests").glob(pattern)
    ]
    result = subprocess.run(
        [sys.executable, "-c", PROBE, *tests],
        capture_output=True,
        text=True,
        check=True,
        cwd=base,
    )
    files = map(Path, json.loads(result.stdout.strip().splitlines()[-1]))
    return {
        f"app/{file.relative_to(base).as_posix()}"
        for file in files
        if file.is_relative_to(base)
    }


class WorkerImportsTests(SimpleTestCase):
    """What a worker loads is never on the list of paths it does not use."""

    def test_a_worker_loads_nothing_listed_as_unused(self) -> None:
        """List a file here in ``USED``, or stop the worker loading it."""
        loaded = loaded_paths()

        self.assertIn("app/seldon/forecasting/worker.py", loaded)
        self.assertIn("app/seldon/tests/test_forecast_worker.py", loaded)
        self.assertEqual([path for path in sorted(loaded) if not worker_uses(path)], [])
