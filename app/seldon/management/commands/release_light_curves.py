"""Release the light curves of detections whose object left the forecasting window.

A scheduled job runs this, hourly by default. It empties the point lists of
the deliveries of every detection that may be released (see
``seldon.intake.retention``), one object per transaction, until nothing is
left or its time cap passes; the next run continues from there. Only one
run works at a time: a run that finds another holding the retention lock
exits without doing anything.

It judges the window on the wall clock, and only the release function
takes another time, for tests and rehearsals. Only the consumer applies
migrations, so a run that starts on a new image before the consumer has
migrated says it is skipped, changes nothing and exits without an error,
so its Job does not count as failed; the next scheduled run tries again.
"""

import logging
from argparse import ArgumentParser
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from seldon.intake.retention import DEFAULT_RELEASE_AFTER, release_light_curves
from seldon.schema import unapplied_migrations

logger = logging.getLogger("seldon.intake")

#: Seconds after which a run starts no new object, by default; kept under
#: the scheduled job's deadline.
DEFAULT_TIME_CAP_SECONDS = 600


class Command(BaseCommand):
    """Release the light curves of detections past the forecasting window."""

    help = (
        "Empty the delivery point lists of detections whose object left the "
        "forecasting window and that no live deployment still owes, until "
        "done or the time cap."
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
            help="Seconds after which no new object is started (default %(default)s).",
        )
        parser.add_argument(
            "--release-after-days",
            type=float,
            default=DEFAULT_RELEASE_AFTER.days,
            help=(
                "Days after an object's qualifying observation its light "
                "curves are kept (default %(default)s)."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run once and report what was done.

        Args:
            *args: Unused.
            **options: The parsed options.

        Raises:
            CommandError: If an object could not be released.
        """
        pending = unapplied_migrations()
        if pending:
            self.stdout.write(
                f"{pending} migrations are not applied yet; the consumer applies "
                "them on start. Skipped; nothing released."
            )
            return
        result = release_light_curves(
            timezone.now(),
            timedelta(seconds=options["time_cap"]),
            timedelta(days=options["release_after_days"]),
        )
        if result.skipped:
            self.stdout.write("Another run holds the retention lock; nothing done.")
            return
        self.stdout.write(
            f"Released {result.released} detections of {result.objects} objects; "
            f"{result.remaining} objects left."
        )
        if result.failed:
            raise CommandError(
                f"{result.failed} objects could not be released; see the log. "
                "The next run tries them again."
            )
