"""Tests for the ``summarize_nights`` command the scheduled job runs.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import date
from io import StringIO
from typing import Any
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection, connections
from django.test import TransactionTestCase

from seldon.models import NightSummary, NightSummaryState
from seldon.read import night_store
from seldon.read.night_store import SUMMARY_LOCK_KEY
from seldon.tests.test_night_store import NOW, SummaryFixture

COMMAND_NOW = "seldon.management.commands.summarize_nights.timezone.now"


def run(*args: str) -> str:
    """Run the command at the fixture's time and capture what it printed.

    Args:
        *args: Command-line arguments.

    Returns:
        Its standard output.
    """
    out = StringIO()
    with mock.patch(COMMAND_NOW, return_value=NOW):
        call_command("summarize_nights", *args, stdout=out)
    return out.getvalue()


class SummarizeNightsCommandTests(SummaryFixture):
    """A run on stored outcomes."""

    def test_run_stores_every_night_and_reports(self) -> None:
        """A first run stores 12 through 22 November and says so."""
        output = run()

        self.assertIn("Nights summarized: 11", output)
        self.assertIn("all up to date: True", output)
        self.assertEqual(NightSummary.objects.count(), 11)
        self.assertIsNotNone(NightSummaryState.objects.get().checked_at)

    def test_rebuild_recomputes_unchanged_nights(self) -> None:
        """With nothing changed, a plain run recomputes only the current
        night and a rebuild recomputes all eleven."""
        run()

        self.assertIn("Nights summarized: 1,", run())
        self.assertIn("Nights summarized: 11,", run("--rebuild"))

    def test_failed_night_makes_the_run_fail_after_storing_the_rest(self) -> None:
        """A night whose computation raises makes the command fail, after the
        other ten nights are stored."""
        real = night_store.night_figures

        def failing(night: date) -> dict[str, Any]:
            if night == date(2026, 11, 13):
                raise RuntimeError("boom")
            return real(night)

        with mock.patch.object(night_store, "night_figures", side_effect=failing):
            with self.assertRaisesMessage(CommandError, "1 night(s) failed"):
                run()

        self.assertEqual(NightSummary.objects.count(), 10)

    def test_missing_table_is_an_error_and_stores_nothing(self) -> None:
        """Before the consumer has migrated, the run fails and writes no
        state."""
        with mock.patch.object(
            connection.introspection, "table_names", return_value=[]
        ):
            with self.assertRaises(CommandError):
                run()

        self.assertFalse(NightSummaryState.objects.exists())


class SummarizeNightsLockTests(TransactionTestCase):
    """A run while another holds the lock."""

    def test_held_lock_exits_cleanly(self) -> None:
        """The command says another run is active and stores nothing."""
        other = connections.create_connection("default")
        try:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(%s)", [SUMMARY_LOCK_KEY])

            output = run()

            self.assertIn("Another run holds the summary lock", output)
            self.assertFalse(NightSummary.objects.exists())
        finally:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [SUMMARY_LOCK_KEY])
            other.close()
