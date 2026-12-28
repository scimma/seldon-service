"""Show how the chat tools were used.

Prints how many calls each tool had by outcome, with the median time, and
then the newest calls with their arguments. The records do not say who
called. They are kept for ``SELDON_TOOL_CALL_RETENTION_DAYS`` days.
"""

import json
from argparse import ArgumentParser
from collections import defaultdict
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from seldon.models import ToolCall
from seldon.read import percentile_value


def _text(value: Any) -> str:
    """Render what a caller sent, safe to print in a terminal.

    Args:
        value: The stored value.

    Returns:
        Its JSON, with every character outside ASCII escaped.
    """
    return json.dumps(value, separators=(",", ":"))


class Command(BaseCommand):
    """Print the recorded tool calls."""

    help = (
        "Show how often the chat tools were called, how it ended, and the newest calls."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare the options.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument(
            "--days",
            type=int,
            default=30,
            help="How many days back to count (default %(default)s).",
        )
        parser.add_argument(
            "--recent",
            type=int,
            default=20,
            help="How many of the newest calls to list (default %(default)s).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Print the counts and the newest calls.

        Args:
            *args: Unused.
            **options: The parsed options.

        Raises:
            CommandError: If a number is negative.
        """
        if options["days"] < 0 or options["recent"] < 0:
            raise CommandError("--days and --recent cannot be negative.")
        since = timezone.now() - timedelta(days=options["days"])
        calls = ToolCall.objects.filter(called_at__gte=since)
        times: dict[tuple[str, str], list[float]] = defaultdict(list)
        for tool, outcome, seconds in calls.values_list("tool", "outcome", "seconds"):
            times[(tool, outcome)].append(seconds)
        total = sum(len(found) for found in times.values())
        self.stdout.write(f"{total} calls in the last {options['days']} days")
        for (tool, outcome), found in sorted(times.items()):
            median = percentile_value(found, 50)
            self.stdout.write(
                f"  {tool:<30} {outcome:<22} {len(found):>6}  median {median:.2f} s"
            )
        newest = calls.order_by("-called_at", "-pk")[: options["recent"]]
        for call in newest:
            undeclared = (
                f" undeclared={_text(call.undeclared)}" if call.undeclared else ""
            )
            self.stdout.write(
                f"{call.called_at:%Y-%m-%d %H:%M:%S} {call.tool} {call.outcome} "
                f"results={call.results} {call.seconds:.2f} s "
                f"{_text(call.arguments)}{undeclared}"
            )
