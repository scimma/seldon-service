"""Bring the stored class scores and Nights summaries up to date, once.

A scheduled job runs this every few minutes. It first reads the class
products stored since the last run into each object's latest class scores,
in at most a quarter of its time. Then it recomputes the current
night and every night whose inputs changed since its summary was stored,
newest first, until nothing is left or its time cap is reached; the next
run continues from there. Only one run works at a time: a run that finds
another holding the summary lock summarizes nothing, and the class scores
have a lock of their own. Last it deletes the chat tools' call records that
are past their retention. A failed night or class-score refresh does not stop the
rest; the command then exits with an error.

Only the consumer applies migrations, so a run that starts on a new image
before the consumer has migrated would read tables or columns that do not
exist yet. It says it is skipped, stores nothing and exits without an
error, so its Job does not count as failed; the next scheduled run tries
again.
"""

import logging
import time
from argparse import ArgumentParser
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from seldon.mcp.records import delete_old_calls
from seldon.models import NightSummary
from seldon.read.class_store import refresh_class_scores
from seldon.read.night_store import summarize_nights
from seldon.schema import unapplied_migrations

logger = logging.getLogger("seldon.nights")

#: Seconds after which a run takes no new nights, by default; kept under
#: the scheduled job's deadline.
DEFAULT_TIME_CAP_SECONDS = 240

#: The share of the time cap the class scores may use before the nights.
CLASS_SCORE_SHARE = 0.25


class Command(BaseCommand):
    """Refresh the class scores, then the Nights summaries that are stale."""

    help = (
        "Refresh each object's latest class scores, then recompute the current night and every night whose stored Nights "
        "summary is out of date, newest first, until done or the time cap."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare the options.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument(
            "--time-cap",
            type=float,
            default=DEFAULT_TIME_CAP_SECONDS,
            help="Seconds after which no new night is started (default %(default)s).",
        )
        parser.add_argument(
            "--rebuild",
            action="store_true",
            help="Recompute every stored night, not only those that changed.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run once and report what was done.

        Args:
            *args: Unused.
            **options: The parsed options.

        Raises:
            CommandError: If a part failed, so the scheduled job's run shows
                as failed.
        """
        pending = unapplied_migrations()
        if pending:
            self.stdout.write(
                f"{pending} migrations are not applied yet; the consumer applies "
                "them on start. Skipped; nothing stored."
            )
            return
        if options["rebuild"]:
            marked = NightSummary.objects.update(fingerprint={})
            logger.info("Marked %d stored nights for recompute", marked)
        started = time.monotonic()
        problems = []
        if not self._refresh_scores(options["time_cap"] * CLASS_SCORE_SHARE):
            problems.append("the class scores failed to refresh")
        left = options["time_cap"] - (time.monotonic() - started)
        result = summarize_nights(timezone.now(), timedelta(seconds=left))
        if result.skipped:
            self.stdout.write("Another run holds the summary lock; nothing done.")
        else:
            self.stdout.write(
                f"Nights summarized: {result.summarized}, failed: {result.failed}, "
                f"still stale: {result.pending}, all up to date: {result.checked}"
            )
        if result.failed:
            problems.append(f"{result.failed} night(s) failed to summarize")
        if not self._delete_old_calls():
            problems.append("old tool call records could not be deleted")
        if problems:
            raise CommandError(f"{'; '.join(problems)}; see the log.")

    def _delete_old_calls(self) -> bool:
        """Delete the tool call records past their retention.

        Returns:
            Whether it ran without an error.
        """
        try:
            deleted = delete_old_calls(timezone.now())
        except Exception:
            logger.exception("Deleting old tool call records failed")
            return False
        if deleted:
            self.stdout.write(f"Old tool call records deleted: {deleted}")
        return True

    def _refresh_scores(self, seconds: float) -> bool:
        """Refresh the class scores and report what was done.

        Args:
            seconds: The time the refresh may use.

        Returns:
            Whether it ran without an error.
        """
        try:
            result = refresh_class_scores(timezone.now(), timedelta(seconds=seconds))
        except Exception:
            logger.exception("Refreshing the class scores failed")
            return False
        if result.skipped:
            self.stdout.write("Another run holds the class score lock; none read.")
        else:
            self.stdout.write(
                f"Class scores: {result.read} products read, "
                f"caught up: {result.caught_up}"
            )
        return True
