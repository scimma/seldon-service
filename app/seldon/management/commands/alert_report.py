"""Read-only reports on alert intake: history, coverage, latency, gaps, lag.

Each subcommand reads the stored records and prints plain text, or JSON with
``--json``. None of them writes anything. The figures come from the read
module (``seldon.read``), which the web API calls too, so both give the same
numbers.

Outcomes belong to a model deployment and one of its heads, so coverage and
latency are reported per deployment and head: two releases running side by
side over the same detections are counted apart, and a failure (the service
giving up) is counted in its own column, never as a product or a refusal.

Nights follow Rubin's dayObs, as the SCiMMA crossmatch service does: a night
runs from 12:00 UTC to 12:00 UTC and is named by the date at its start.
A detection's night comes from its observation time, an MJD in TAI, turned
into UTC by subtracting the 37-second TAI-UTC offset in force since 2017.
"""

import json
import logging
from argparse import ArgumentParser, ArgumentTypeError
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from pydantic import ValidationError

from seldon.config.brokers import load_broker_settings
from seldon.models import IntakeSkip, OutcomeClaim, night_of
from seldon.read import iso, night_start
from seldon.read.nights import (
    COVERAGE_DEFINITION,
    INTAKE_LAG_DEFINITION,
    LATENCY_DEFINITION,
    coverage,
    gaps,
    intake_lag,
    latency,
)
from seldon.read.objects import object_report

logger = logging.getLogger("seldon.reports")

COVERAGE_HELP = COVERAGE_DEFINITION
LATENCY_HELP = LATENCY_DEFINITION
INTAKE_LAG_HELP = INTAKE_LAG_DEFINITION


def parse_night(text: str) -> date:
    """Read a night name given on the command line.

    Args:
        text: The night as ``YYYY-MM-DD``.

    Returns:
        The date.

    Raises:
        ArgumentTypeError: If the text is not a date.
    """
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ArgumentTypeError(f"not a night (YYYY-MM-DD): {text!r}") from exc


def parse_moment(text: str) -> datetime:
    """Read a time given on the command line; a naive time is taken as UTC.

    Args:
        text: An ISO 8601 time.

    Returns:
        The aware time.

    Raises:
        ArgumentTypeError: If the text is not an ISO 8601 time.
    """
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ArgumentTypeError(f"not an ISO 8601 time: {text!r}") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment


def share_text(share: float | None) -> str:
    """Write a share as a percentage.

    Args:
        share: A fraction, or ``None`` when nothing was counted.

    Returns:
        The percentage to one decimal, or ``-``.
    """
    return "-" if share is None else f"{share * 100:.1f}%"


def duration_text(seconds: float | None) -> str:
    """Write a duration compactly.

    Args:
        seconds: The duration, or ``None`` for something that never happened.

    Returns:
        ``never``, ``<n>s``, ``<n>m``, ``<h>h<mm>m``, or ``<d>d<hh>h``.
    """
    if seconds is None:
        return "never"
    whole = int(round(seconds))
    if abs(whole) < 60:
        return f"{whole}s"
    minutes = whole // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h{minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d{hours:02d}h"


class Command(BaseCommand):
    """Print read-only reports on alert intake."""

    help = (
        "Read-only reports on alert intake: one object's outcomes, coverage "
        "per deployment head per broker per night, publish-to-stored latency "
        "per deployment head, stream gaps, and intake skips. Nights run 12:00 to 12:00 UTC, named by their start "
        "date. Add --json to any report for JSON output."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare the subcommands and their options.

        Args:
            parser: The command's argument parser.
        """
        reports = parser.add_subparsers(dest="report", required=True)

        obj = reports.add_parser(
            "object",
            help="Every product, refusal and failure of one Rubin object, by "
            "deployment and head, in observation order.",
        )
        obj.add_argument("dia_object_id", type=int, help="Rubin diaObjectId.")

        coverage = reports.add_parser(
            "coverage", help=COVERAGE_HELP, description=COVERAGE_HELP
        )
        self._add_night_range(coverage)

        latency = reports.add_parser(
            "latency", help=LATENCY_HELP, description=LATENCY_HELP
        )
        latency.add_argument(
            "--percentile",
            type=float,
            default=90.0,
            help="Percentile to report, above 0 and at most 100 (default 90).",
        )
        latency.add_argument(
            "--threshold-minutes",
            type=float,
            default=10.0,
            help="Report the share stored within this many minutes (default 10).",
        )
        latency.add_argument(
            "--since",
            type=parse_moment,
            help="Only products stored at or after this ISO 8601 time "
            "(UTC if no offset).",
        )
        latency.add_argument(
            "--until",
            type=parse_moment,
            help="Only products stored before this ISO 8601 time.",
        )

        gaps = reports.add_parser(
            "gaps",
            help="Confirmed and suspected stream gaps per broker, with the "
            "time since each broker's last new delivery.",
        )
        gaps.add_argument(
            "--broker",
            action="append",
            help="Only this broker; repeat for several.",
        )
        gaps.add_argument(
            "--since",
            type=parse_moment,
            help="Only gaps ending at or after this ISO 8601 time.",
        )

        skips = reports.add_parser(
            "skips",
            help="Intake skips counted per night, broker, and reason.",
        )
        self._add_night_range(skips)
        skips.add_argument(
            "--broker",
            action="append",
            help="Only this broker; repeat for several.",
        )
        skips.add_argument(
            "--list",
            action="store_true",
            help="Also list each skip.",
        )

        intake_lag = reports.add_parser(
            "intake-lag", help=INTAKE_LAG_HELP, description=INTAKE_LAG_HELP
        )
        self._add_night_range(intake_lag)

        for subparser in (obj, coverage, latency, gaps, skips, intake_lag):
            subparser.add_argument(
                "--json", action="store_true", help="Print JSON instead of text."
            )

    @staticmethod
    def _add_night_range(parser: ArgumentParser) -> None:
        """Add the first-night and last-night options.

        Args:
            parser: A subcommand's parser.
        """
        parser.add_argument(
            "--from-night",
            type=parse_night,
            help="First night to include, YYYY-MM-DD.",
        )
        parser.add_argument(
            "--to-night",
            type=parse_night,
            help="Last night to include, YYYY-MM-DD.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Build the chosen report and print it.

        Args:
            *args: Unused.
            **options: The parsed options.

        Raises:
            CommandError: If an option is out of range or the object is
                unknown.
        """
        builders = {
            "object": (self._object_report, self._print_object),
            "coverage": (self._coverage_report, self._print_coverage),
            "latency": (self._latency_report, self._print_latency),
            "gaps": (self._gaps_report, self._print_gaps),
            "skips": (self._skips_report, self._print_skips),
            "intake-lag": (self._intake_lag_report, self._print_intake_lag),
        }
        build, render = builders[options["report"]]
        result = build(options)
        if options["json"]:
            self.stdout.write(json.dumps(result, indent=2))
        else:
            render(result)

    def _object_report(self, options: dict[str, Any]) -> dict[str, Any]:
        """Collect one object's outcomes in observation order.

        Args:
            options: The parsed options.

        Returns:
            The report.

        Raises:
            CommandError: If the object was never received.
        """
        result = object_report(options["dia_object_id"])
        if result is None:
            raise CommandError(
                f"No diaObject {options['dia_object_id']} has been received."
            )
        return result

    def _print_object(self, result: dict[str, Any]) -> None:
        """Print an object report as text.

        Args:
            result: The report.
        """
        self.stdout.write(f"diaObject {result['dia_object_id']}")
        event = result["qualifying_event"]
        if event is None:
            self.stdout.write("  not qualified")
        else:
            self.stdout.write(
                f"  qualified on diaSource {event['dia_source_id']} by "
                f"{event['broker']} (reliability {event['reliability_score']} "
                f"vs cut {event['reliability_cut']}, SN-like "
                f"{event['sn_like_score']} vs threshold "
                f"{event['sn_like_threshold']}) at {event['qualified_at']}"
            )
        if not result["records"]:
            self.stdout.write("  no products, refusals or failures")
        for record in result["records"]:
            self.stdout.write(
                f"  diaSource {record['dia_source_id']}  "
                f"observed {record['observed_utc']} (night {record['night']})  "
                f"{record['kind']}  {record['package_name']} "
                f"{record['package_version']} {record['head']}"
            )
            if record["kind"] == OutcomeClaim.State.PRODUCT:
                caveats = ", ".join(record["caveats"]) or "none"
                line = f"      {record['output_kind']}, caveats {caveats}"
                if record["predicted_class"] is not None:
                    line += f", class {record['predicted_class']}"
                self.stdout.write(line)
            elif record["kind"] == OutcomeClaim.State.REFUSAL:
                self.stdout.write(f"      {record['code']}: {record['message']}")
            else:
                self.stdout.write(f"      failed: {record['reason']}")
            event = record["qualifying_event"] or {}
            self.stdout.write(
                f"      qualifying event diaSource "
                f"{event.get('dia_source_id')} by {event.get('broker')}"
            )
            self.stdout.write(
                f"      delivered by {', '.join(record['brokers']) or '-'}; "
                f"stored {record['stored_at']}"
            )
        for detection in result["unresolved_detections"]:
            self.stdout.write(
                f"  diaSource {detection['dia_source_id']}  observed "
                f"{detection['observed_utc']} (night {detection['night']})  "
                f"{detection['state']}, no outcome yet; delivered by "
                f"{', '.join(detection['brokers']) or '-'}"
            )

    def _coverage_report(self, options: dict[str, Any]) -> dict[str, Any]:
        """Count owed detections by outcome, per night, deployment head, broker.

        Args:
            options: The parsed options.

        Returns:
            The report.
        """
        return coverage(options["from_night"], options["to_night"])

    def _print_coverage(self, result: dict[str, Any]) -> None:
        """Print a coverage report as two tables.

        Args:
            result: The report.
        """
        self.stdout.write(f"{'night':<10}  {'broker':<12} {'owed':>6} {'missed':>6}")
        if not result["nights"]:
            self.stdout.write("(no owed detections)")
        for night in result["nights"]:
            detections = night["detections"]
            rows = list(detections["brokers"].items()) + [("all", detections["all"])]
            for broker, counts in rows:
                self.stdout.write(
                    f"{night['night']:<10}  {broker:<12} {counts['owed']:>6} "
                    f"{counts['missed']:>6}"
                )
        self.stdout.write("")
        self.stdout.write(
            f"{'night':<10}  {'deployment':<28} {'head':<16} {'broker':<12} "
            f"{'detections':>10} {'products':>8} {'refused':>7} {'failed':>6} "
            f"{'due':>6} {'covered':>8}"
        )
        if not any(night["heads"] for night in result["nights"]):
            self.stdout.write("(no detections due to a live deployment)")
        for night in result["nights"]:
            for head in night["heads"]:
                label = f"{head['package_name']} {head['package_version']}"
                rows = list(head["brokers"].items()) + [("all", head["all"])]
                for broker, counts in rows:
                    self.stdout.write(
                        f"{night['night']:<10}  {label:<28} {head['head']:<16} "
                        f"{broker:<12} {counts['detections']:>10} "
                        f"{counts['products']:>8} {counts['refusals']:>7} "
                        f"{counts['failures']:>6} {counts['due']:>6} "
                        f"{share_text(counts['share']):>8}"
                    )
        self.stdout.write(
            "owed/missed: delivered detections owed, or qualified too late; "
            "detections: owed detections due to the deployment head; due: no "
            "outcome yet; covered: share ending in a product or a refusal "
            "(failures are not covered); all: each detection once; retired "
            "deployments are left out."
        )

    def _latency_report(self, options: dict[str, Any]) -> dict[str, Any]:
        """Measure publish-to-stored latency of products outside replays.

        Args:
            options: The parsed options.

        Returns:
            The report.

        Raises:
            CommandError: If the percentile or threshold is out of range.
        """
        percentile = options["percentile"]
        if not 0 < percentile <= 100:
            raise CommandError("--percentile must be above 0 and at most 100.")
        if timedelta(minutes=options["threshold_minutes"]) <= timedelta(0):
            raise CommandError("--threshold-minutes must be positive.")
        return latency(
            percentile, options["threshold_minutes"], options["since"], options["until"]
        )

    def _print_latency(self, result: dict[str, Any]) -> None:
        """Print a latency report as text, one block per deployment head.

        Args:
            result: The report.
        """
        rank = f"{result['percentile']:g}th percentile"
        window = ""
        if result["since"] or result["until"]:
            window = (
                f" stored from {result['since'] or 'the start'} to "
                f"{result['until'] or 'now'}"
            )
        self.stdout.write(f"Products{window}, per deployment head:")
        if not result["heads"]:
            self.stdout.write("  (no products)")
        for head in result["heads"]:
            excluded = head["excluded"]
            self.stdout.write(
                f"{head['package_name']} {head['package_version']} "
                f"{head['head']}: {head['products']} products"
            )
            self.stdout.write(f"  measured: {head['measured']}")
            self.stdout.write(
                f"  left out: {excluded['replayed']} replayed (received more "
                f"than {result['silence_minutes']:g} min after publication), "
                f"{excluded['no_published_at']} without a publish time, "
                f"{excluded['reforecast']} re-forecasts, "
                f"{excluded['no_delivery']} without a delivery"
            )
            self.stdout.write(
                "  " + self._latency_line(rank, head, result["threshold_minutes"])
            )
            for broker, summary in head["by_broker"].items():
                self.stdout.write(
                    f"  triggered by {broker}: {summary['measured']} measured; "
                    + self._latency_line(rank, summary, result["threshold_minutes"])
                )

    @staticmethod
    def _latency_line(rank: str, summary: dict[str, Any], threshold: float) -> str:
        """Describe a latency summary in one line.

        Args:
            rank: The percentile's name.
            summary: The summary.
            threshold: The threshold, in minutes.

        Returns:
            The line.
        """
        value = summary["percentile_minutes"]
        value_text = "-" if value is None else f"{value:.1f} min"
        return (
            f"{rank}: {value_text}; within {threshold:g} min: "
            f"{summary['within_threshold']} "
            f"({share_text(summary['share_within_threshold'])})"
        )

    def _gaps_report(self, options: dict[str, Any]) -> dict[str, Any]:
        """List stream gaps and each broker's time since its last delivery.

        Args:
            options: The parsed options.

        Returns:
            The report.
        """
        return gaps(
            options["since"], options["broker"], _enabled_brokers(), timezone.now()
        )

    def _print_gaps(self, result: dict[str, Any]) -> None:
        """Print a gaps report as text.

        Args:
            result: The report.
        """
        self.stdout.write(f"As of {result['now']}")
        if not result["brokers"]:
            self.stdout.write("(no brokers have delivered or are enabled)")
        for broker in result["brokers"]:
            since = duration_text(broker["seconds_since_last_delivery"])
            last = broker["last_delivery_received_at"]
            self.stdout.write(
                f"{broker['broker']}: last new delivery "
                + (f"{since} ago ({last})" if last else since)
                + f"; {len(broker['gaps'])} gap(s)"
            )
            for gap in broker["gaps"]:
                self.stdout.write(
                    f"  {gap['kind']:<9} {gap['started_at']} to {gap['ended_at']} "
                    f"({duration_text(gap['duration_seconds'])})"
                )

    def _skips_report(self, options: dict[str, Any]) -> dict[str, Any]:
        """Count intake skips per night, broker, and reason.

        Args:
            options: The parsed options.

        Returns:
            The report, with each skip listed when ``--list`` was given.
        """
        skips = IntakeSkip.objects.order_by("occurred_at", "pk")
        if options["from_night"] is not None:
            skips = skips.filter(occurred_at__gte=night_start(options["from_night"]))
        if options["to_night"] is not None:
            end = night_start(options["to_night"] + timedelta(days=1))
            skips = skips.filter(occurred_at__lt=end)
        if options["broker"]:
            skips = skips.filter(broker__in=options["broker"])

        counts: Counter = Counter()
        listed = []
        for skip in skips:
            night = night_of(skip.occurred_at).isoformat()
            counts[(night, skip.broker, skip.reason)] += 1
            if options["list"]:
                listed.append(
                    {
                        "night": night,
                        "broker": skip.broker,
                        "reason": skip.reason,
                        "occurred_at": iso(skip.occurred_at),
                        "raw_identifier": skip.raw_identifier,
                    }
                )
        result: dict[str, Any] = {
            "counts": [
                {"night": night, "broker": broker, "reason": reason, "count": count}
                for (night, broker, reason), count in sorted(counts.items())
            ]
        }
        if options["list"]:
            result["skips"] = listed
        return result

    def _print_skips(self, result: dict[str, Any]) -> None:
        """Print a skips report as text.

        Args:
            result: The report.
        """
        self.stdout.write(f"{'night':<10}  {'broker':<12} {'reason':<24} {'count':>6}")
        if not result["counts"]:
            self.stdout.write("(no intake skips)")
        for row in result["counts"]:
            self.stdout.write(
                f"{row['night']:<10}  {row['broker']:<12} {row['reason']:<24} "
                f"{row['count']:>6}"
            )
        for skip in result.get("skips", []):
            self.stdout.write(
                f"  {skip['occurred_at']}  {skip['broker']}  {skip['reason']}  "
                f"{skip['raw_identifier'] or '(no identifier)'}"
            )

    def _intake_lag_report(self, options: dict[str, Any]) -> dict[str, Any]:
        """Summarize publication-to-commit lag per publication night and broker.

        Args:
            options: The parsed options.

        Returns:
            The report.
        """
        return intake_lag(options["from_night"], options["to_night"])

    def _print_intake_lag(self, result: dict[str, Any]) -> None:
        """Print an intake-lag report as a table.

        Args:
            result: The report.
        """
        overflow = result["overflow_seconds"]

        def lag_text(seconds: int | None) -> str:
            if seconds is None:
                return "-"
            return ">1h" if seconds >= overflow else f"{seconds}s"

        self.stdout.write(
            f"{'night':<10}  {'broker':<12} {'alerts':>8} {'median':>7} "
            f"{'p90':>7} {'max':>7} {'<=10min':>8} {'unknown':>8}"
        )
        if not result["rows"]:
            self.stdout.write("(no intake-lag counts)")
        for row in result["rows"]:
            self.stdout.write(
                f"{row['night']:<10}  {row['broker']:<12} {row['count']:>8} "
                f"{lag_text(row['median_seconds']):>7} "
                f"{lag_text(row['p90_seconds']):>7} "
                f"{lag_text(row['max_seconds']):>7} "
                f"{share_text(row['share_within_10_minutes']):>8} "
                f"{row['unknown_publication']:>8}"
            )
        self.stdout.write(
            "night: publication night; alerts: alerts with a publication time; "
            "lags from publication to commit, >1h meaning an hour or more; "
            "unknown: alerts without a publication time, by receipt night."
        )


def _enabled_brokers() -> Iterable[str]:
    """Name the brokers the consumer is configured to read.

    Returns:
        Each enabled broker's name; none if the settings cannot be read,
        which is logged.
    """
    try:
        return [broker.name for broker in load_broker_settings() if broker.enabled]
    except ValidationError:
        logger.warning("Broker settings could not be read; listing seen brokers only")
        return []
