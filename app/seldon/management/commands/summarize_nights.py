"""Bring the stored Nights summaries up to date, once.

A scheduled job runs this every few minutes. It recomputes the current
night and every night whose inputs changed since its summary was stored,
newest first, until nothing is left or its time cap is reached; the next
run continues from there. Only one run works at a time: a run that finds
another holding the summary lock exits without doing anything.

Only the consumer applies migrations, so a run that starts on a new image
before the consumer has migrated would read tables or columns that do not
exist yet. It says it is skipped, stores nothing and exits without an
error, so its Job does not count as failed; the next scheduled run tries
again.
"""

import logging
from argparse import ArgumentParser
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from seldon.models import NightSummary
from seldon.read.night_store import summarize_nights
from seldon.schema import unapplied_migrations

logger = logging.getLogger("seldon.nights")

#: Seconds after which a run takes no new nights, by default; kept under
#: the scheduled job's deadline.
DEFAULT_TIME_CAP_SECONDS = 240


class Command(BaseCommand):
    """Recompute the stored Nights summaries that are out of date."""

    help = (
        "Recompute the current night and every night whose stored Nights "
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
            CommandError: If a night failed, so the scheduled job's run shows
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
        result = summarize_nights(
            timezone.now(), timedelta(seconds=options["time_cap"])
        )
        if result.skipped:
            self.stdout.write("Another run holds the summary lock; nothing done.")
            return
        self.stdout.write(
            f"Nights summarized: {result.summarized}, failed: {result.failed}, "
            f"still stale: {result.pending}, all up to date: {result.checked}"
        )
        if result.failed:
            raise CommandError(
                f"{result.failed} night(s) failed to summarize; see the log."
            )
