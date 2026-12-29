"""Tests for the ``summarize_nights`` command the scheduled job runs.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import date, timedelta
from io import StringIO
from typing import Any
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from seldon.models import (
    ClassScore,
    ClassScoreState,
    NightSummary,
    NightSummaryState,
    ToolCall,
)
from seldon.read import night_store
from seldon.read.class_store import RefreshResult
from seldon.read.night_store import SUMMARY_LOCK_KEY
from seldon.tests.test_night_store import NOW, SummaryFixture

COMMAND = "seldon.management.commands.summarize_nights"
COMMAND_NOW = COMMAND + ".timezone.now"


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

    def test_run_refreshes_the_class_scores(self) -> None:
        """A run stores the object's latest class scores, detection 33's,
        and marks the first build complete."""
        self.assertIn("caught up: True", run())

        self.assertEqual(ClassScore.objects.get().dia_source_id, 33)
        self.assertTrue(ClassScoreState.objects.get().complete)

    def test_class_scores_get_a_quarter_of_the_time(self) -> None:
        """With a cap of 100 seconds the class scores may use 25."""
        with mock.patch(
            COMMAND + ".refresh_class_scores", return_value=RefreshResult()
        ) as refresh:
            run("--time-cap", "100")

        self.assertEqual(refresh.call_args.args[1], timedelta(seconds=25))

    def test_run_deletes_old_tool_calls(self) -> None:
        """A record past the retention goes; if that fails, the nights are
        stored and the run fails."""
        for age in (89, 91):
            ToolCall.objects.create(
                called_at=NOW - timedelta(days=age),
                tool="describe_seldon",
                outcome="ok",
                seconds=0.1,
            )
        self.assertIn("Old tool call records deleted: 1", run())
        self.assertEqual(ToolCall.objects.count(), 1)

        with (
            mock.patch(COMMAND + ".delete_old_calls", side_effect=RuntimeError("no")),
            self.assertRaisesMessage(CommandError, "old tool call records"),
        ):
            run()
        self.assertEqual(NightSummary.objects.count(), 11)

    def test_failed_class_scores_do_not_stop_the_nights(self) -> None:
        """When the class scores fail, every night is still stored and the
        command exits with an error."""
        with (
            mock.patch(COMMAND + ".refresh_class_scores", side_effect=RuntimeError),
            self.assertLogs("seldon.nights", "ERROR"),
            self.assertRaisesMessage(CommandError, "class scores failed"),
        ):
            run()

        self.assertEqual(NightSummary.objects.count(), 11)


class SummarizeNightsBeforeMigrationTests(TransactionTestCase):
    """A run on a new image that starts before the consumer has migrated."""

    def tearDown(self) -> None:
        """Leave the test database at the latest schema for other tests."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_run_before_the_consumer_migrated_skips_cleanly(self) -> None:
        """The database lacks the columns this code reads (as when 0.7.0's
        run started before 0014 was applied). The run says it is skipped,
        exits without an error, and stores nothing."""
        MigrationExecutor(connection).migrate([("seldon", "0013_night_summaries")])

        output = run()

        self.assertIn("migrations are not applied yet", output)
        self.assertFalse(NightSummaryState.objects.exists())
        self.assertFalse(NightSummary.objects.exists())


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
