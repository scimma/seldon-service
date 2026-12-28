"""Queries about intake and forecasting night by night.

Coverage and latency are reported per deployment and head: two releases
running side by side over the same detections are counted apart, and a
failure (the service giving up) is counted in its own column, never as a
product or a refusal.
"""

import math
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any, NamedTuple

from django.db.models import Max, QuerySet, Sum
from django.utils import timezone

from seldon.config.intake import get_intake_settings
from seldon.models import (
    Delivery,
    Detection,
    HeadRefusal,
    HeadRevision,
    IntakeLagCount,
    ModelDeployment,
    NightSummary,
    NightSummaryState,
    OutcomeClaim,
    Product,
    ProductFailure,
    StreamGap,
    night_of,
)
from seldon.read import (
    SETTLED,
    TAI_MINUS_UTC,
    iso,
    mjd_to_utc,
    night_start,
    percentile_value,
    utc_to_mjd,
)
from seldon.read.caveats import service_caveat

#: Detection states counted in coverage: owed, or qualified too late.
COVERED_STATES = (Detection.State.OWED, Detection.State.MISSED)

COVERAGE_DEFINITION = (
    "Coverage per deployment head, per broker, per night. For each night: "
    "the owed and missed detections each broker delivered (pending "
    "detections are left out). Then for each head of each deployment that is "
    "not retired: the owed detections due an outcome from it (it has a claim "
    "for them, or its head revision in effect when they became owed is "
    "enabled), counted by how they ended (product, refusal, failure, or still "
    "due) and the share that ended in a product or a refusal; failures are "
    "not covered. A detection belongs to the night of its observation time "
    "(MJD TAI, less 37 s, in UTC); a night runs from 12:00 UTC to 12:00 UTC "
    "and is named by its start date, so a detection at 11:59 UTC is in the "
    "earlier night. A detection several brokers delivered counts once for "
    "each; the 'all' row counts it once."
)

LATENCY_DEFINITION = (
    "Latency from the broker publishing the triggering delivery to a product "
    "being stored, per deployment head. The triggering delivery is the "
    "qualifying broker's delivery when the detection was the object's "
    "qualifying event when it became owed, otherwise the detection's "
    "earliest-received delivery. Left out and counted apart: replayed "
    "deliveries (received more than the silence period after publication), "
    "deliveries without a publish time, and re-forecasts (the same deployment "
    "had already stored an outcome for the detection before this product was "
    "owed, as when a head is enabled later with an earlier start; another "
    "deployment's earlier outcome does not count). The percentile is by "
    "nearest rank."
)

#: Lag within which an alert counts as taken in on time, in seconds.
INTAKE_LAG_TARGET_SECONDS = 600

INTAKE_LAG_DEFINITION = (
    "Lag from a broker publishing an alert to the consumer committing its "
    "work, per broker per night, from the intake-lag record (kept after the "
    "pending sweep deletes deliveries). Nights are grouped by publication "
    "night (12:00 to 12:00 UTC, named by its start date); an alert without a "
    "publication time is counted apart, under the night it was received. "
    "For each broker and night: alerts measured, median, 90th percentile "
    "(nearest rank) and maximum lag to one second, and the share within 10 "
    "minutes. Lags of an hour or more share one bucket, shown as more than "
    "one hour (>1h)."
)

NIGHTLY_SUMMARY_DEFINITION = (
    "Per night (12:00 to 12:00 UTC, named by its start date): alerts taken "
    "in per broker, from the intake-lag record by publication night (by "
    "receipt night for an alert without a publication time); owed and "
    "missed detections and, per head of every deployment, retired ones "
    "included, the owed detections due an outcome from it by how they ended, "
    "as in the coverage report (a retired deployment is owed only detections "
    "that became owed before it was retired), by observation night; and per "
    "deployment head, the median and 90th percentile (nearest rank) latency "
    "from publication to a stored product, as in the latency report, for "
    "products stored that night. Detections, heads and latency are stored "
    "per night by a background job and are as of each night's "
    "summarized_at; checked_at is when the job last found every stored night "
    "up to date. A pending night has not been stored yet and shows only its "
    "alerts."
)

#: The rules the stored Nights summaries follow; raise it when the figures a
#: night's summary holds would change, so every stored night is recomputed.
#: Version 2: a detection whose light curve was released is never due.
SUMMARY_RULES_VERSION = 2


def coverage(
    from_night: date | None,
    to_night: date | None,
    include_retired: bool = False,
) -> dict[str, Any]:
    """Count owed detections by outcome, per night, deployment head, broker.

    Args:
        from_night: The first night, or ``None`` for no lower bound.
        to_night: The last night, inclusive, or ``None`` for no upper bound.
        include_retired: Whether to count retired deployments' heads too.
            A retired deployment is counted by the claims it made, and is
            owed only detections that became owed before it was retired.

    Returns:
        The report: its definition, the TAI-UTC offset, and per night the
        owed and missed detections per broker and in all, and per counted
        deployment head the due detections by outcome per broker and in all.
    """
    detections = Detection.objects.filter(state__in=COVERED_STATES)
    if from_night is not None:
        detections = detections.filter(
            observed_mjd__gte=utc_to_mjd(night_start(from_night))
        )
    if to_night is not None:
        end = night_start(to_night + timedelta(days=1))
        detections = detections.filter(observed_mjd__lt=utc_to_mjd(end))

    found: dict[int, tuple[date, str, datetime | None]] = {}
    brokers_of: dict[int, list[str]] = defaultdict(list)
    rows = Delivery.objects.filter(detection__in=detections).values_list(
        "detection_id",
        "detection__observed_mjd",
        "detection__state",
        "detection__owed_at",
        "broker",
    )
    for detection_id, observed_mjd, state, owed_at, broker in rows:
        found.setdefault(
            detection_id, (night_of(mjd_to_utc(observed_mjd)), state, owed_at)
        )
        brokers_of[detection_id].append(broker)

    lifecycle: dict[date, dict[str, Counter]] = defaultdict(
        lambda: defaultdict(Counter)
    )
    lifecycle_all: dict[date, Counter] = defaultdict(Counter)
    for detection_id, (night, state, _) in found.items():
        for broker in brokers_of[detection_id]:
            lifecycle[night][broker][state] += 1
        lifecycle_all[night][state] += 1

    outcomes = _outcomes_by_head(detections, found, include_retired)
    deployments = ModelDeployment.objects.all()
    if not include_retired:
        deployments = deployments.filter(retired_at__isnull=True)
    counted = {deployment.pk: deployment for deployment in deployments}
    per_head: dict[date, dict[tuple[int, str], dict[str, Counter]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(Counter))
    )
    per_head_all: dict[date, dict[tuple[int, str], Counter]] = defaultdict(
        lambda: defaultdict(Counter)
    )
    for key, by_detection in outcomes.items():
        for detection_id, kind in by_detection.items():
            night = found[detection_id][0]
            for broker in brokers_of[detection_id]:
                per_head[night][key][broker][kind] += 1
            per_head_all[night][key][kind] += 1

    def order(key: tuple[int, str]) -> tuple[str, str, str]:
        deployment = counted[key[0]]
        return deployment.package_name, deployment.package_version, key[1]

    nights = []
    for night in sorted(lifecycle_all):
        heads = []
        for key in sorted(per_head_all[night], key=order):
            deployment = counted[key[0]]
            heads.append(
                {
                    "package_name": deployment.package_name,
                    "package_version": deployment.package_version,
                    "head": key[1],
                    "brokers": {
                        broker: _coverage_counts(counts)
                        for broker, counts in sorted(per_head[night][key].items())
                    },
                    "all": _coverage_counts(per_head_all[night][key]),
                }
            )
        nights.append(
            {
                "night": night.isoformat(),
                "detections": {
                    "brokers": {
                        broker: _lifecycle_counts(counts)
                        for broker, counts in sorted(lifecycle[night].items())
                    },
                    "all": _lifecycle_counts(lifecycle_all[night]),
                },
                "heads": heads,
            }
        )
    return {
        "definition": COVERAGE_DEFINITION,
        "tai_minus_utc_seconds": TAI_MINUS_UTC.total_seconds(),
        "nights": nights,
    }


def _outcomes_by_head(
    detections: QuerySet,
    found: dict[int, tuple[date, str, datetime | None]],
    include_retired: bool = False,
) -> dict[tuple[int, str], dict[int, str]]:
    """Say how each owed detection stands with each counted deployment head.

    A detection is due a head's outcome when the deployment has a claim
    for it, or when the head's revision in effect when the detection
    became owed is enabled and no worker has claimed it yet. A retired
    deployment is owed only detections that became owed before it was
    retired. A detection whose light curve was released is never claimed,
    so it is not counted as due without a claim.

    Args:
        detections: The detections reported on, as a query.
        found: The delivered ones, as night, state and owed time.
        include_retired: Whether to count retired deployments too; only
            live ones otherwise.

    Returns:
        For each (deployment id, head), each due detection's id to
        ``products``, ``refusals``, ``failures``, or ``due``.
    """
    outcomes: dict[tuple[int, str], dict[int, str]] = defaultdict(dict)
    claims = OutcomeClaim.objects.filter(detection__in=detections)
    revisions = HeadRevision.objects.all()
    if not include_retired:
        claims = claims.filter(deployment__retired_at__isnull=True)
        revisions = revisions.filter(deployment__retired_at__isnull=True)
    claims = claims.values_list("deployment_id", "head", "detection_id", "state")
    for deployment_id, head, detection_id, state in claims:
        if detection_id in found:
            outcomes[(deployment_id, head)][detection_id] = SETTLED.get(state, "due")

    timelines: dict[tuple[int, str], tuple[list[datetime], list[bool]]] = defaultdict(
        lambda: ([], [])
    )
    retired_at: dict[int, datetime | None] = {}
    released = set(
        detections.filter(light_curve_released_at__isnull=False).values_list(
            "pk", flat=True
        )
    )
    for deployment_id, head, effective_at, enabled, retired in revisions.order_by(
        "deployment_id", "head", "effective_at", "pk"
    ).values_list(
        "deployment_id", "head", "effective_at", "enabled", "deployment__retired_at"
    ):
        times, states = timelines[(deployment_id, head)]
        times.append(effective_at)
        states.append(enabled)
        retired_at[deployment_id] = retired
    for key, (times, states) in timelines.items():
        claimed = outcomes[key]
        retired = retired_at[key[0]]
        for detection_id, (_, state, owed_at) in found.items():
            if (
                state != Detection.State.OWED
                or owed_at is None
                or detection_id in claimed
                or detection_id in released
                or (retired is not None and owed_at >= retired)
            ):
                continue
            in_effect = bisect_right(times, owed_at) - 1
            if in_effect >= 0 and states[in_effect]:
                claimed[detection_id] = "due"
    return {key: value for key, value in outcomes.items() if value}


def _lifecycle_counts(counts: Counter) -> dict[str, int]:
    """Count one night's owed and missed detections for a broker or all.

    Args:
        counts: Detections by state.

    Returns:
        The owed and missed counts.
    """
    return {
        "owed": counts[Detection.State.OWED],
        "missed": counts[Detection.State.MISSED],
    }


def _coverage_counts(counts: Counter) -> dict[str, Any]:
    """Summarize one night's due detections for one head and broker or all.

    Args:
        counts: Detections by outcome.

    Returns:
        The total, each outcome's count, and the share that ended in a
        product or a refusal.
    """
    total = sum(counts.values())
    covered = counts["products"] + counts["refusals"]
    return {
        "detections": total,
        "products": counts["products"],
        "refusals": counts["refusals"],
        "failures": counts["failures"],
        "due": counts["due"],
        "share": covered / total if total else None,
    }


class DeliveryTimes(NamedTuple):
    """A delivery as the latency report reads it.

    Attributes:
        broker: The broker that delivered it.
        received_at: When the consumer received it.
        published_at: When the broker published it, or ``None``.
    """

    broker: str
    received_at: datetime
    published_at: datetime | None


def _latency_groups(
    since: datetime | None, until: datetime | None, per_night: bool = False
) -> tuple[list[dict[str, Any]], timedelta]:
    """Measure publish-to-stored latency of products, per deployment head.

    Rows are read as tuples, not model instances, and each detection's
    qualifying event is read as its two keys: a busy night holds tens of
    thousands of products, and building a model instance for each product,
    claim, detection and delivery took longer than an API request's time
    budget (scimma/seldon-service#32).

    Args:
        since: Only products stored at or after this time, or ``None``.
        until: Only products stored before this time, or ``None``.
        per_night: Whether to group by the night each product was stored
            in, as well as by deployment head.

    Returns:
        Per deployment head (and night, when ``per_night``), in package
        name, version and head order: the deployment, the head, the night
        (``None`` unless ``per_night``), the products counted, those left
        out by reason, and the latencies measured in minutes, in all and by
        triggering broker. Also the silence period that marks a replay.
    """
    silence = timedelta(minutes=get_intake_settings().silence_minutes)
    products = Product.objects.all()
    if since is not None:
        products = products.filter(stored_at__gte=since)
    if until is not None:
        products = products.filter(stored_at__lt=until)
    rows = list(
        products.order_by("stored_at", "pk").values_list(
            "stored_at",
            "claim__head",
            "claim__created_at",
            "claim__detection_id",
            "claim__deployment_id",
            "claim__detection__dia_source_id",
            "claim__detection__qualification__qualifying_event__dia_source_id",
            "claim__detection__qualification__qualifying_event__broker",
        )
    )
    detection_ids = products.values("claim__detection_id")

    deliveries: dict[int, list[DeliveryTimes]] = defaultdict(list)
    for detection_id, broker, received_at, published_at in (
        Delivery.objects.filter(detection_id__in=detection_ids)
        .order_by("received_at", "pk")
        .values_list("detection_id", "broker", "received_at", "published_at")
    ):
        deliveries[detection_id].append(
            DeliveryTimes(broker, received_at, published_at)
        )
    first_outcome: dict[tuple[int, int], datetime] = {}
    for model in (Product, HeadRefusal, ProductFailure):
        for detection_id, deployment_id, stored_at in model.objects.filter(
            claim__detection_id__in=detection_ids
        ).values_list("claim__detection_id", "claim__deployment_id", "stored_at"):
            key = (detection_id, deployment_id)
            if key not in first_outcome or stored_at < first_outcome[key]:
                first_outcome[key] = stored_at
    deployments = ModelDeployment.objects.filter(
        pk__in=products.values("claim__deployment_id")
    ).in_bulk()

    groups: dict[tuple[date | None, int, str], dict[str, Any]] = {}
    for (
        stored_at,
        head,
        created_at,
        detection_id,
        deployment_id,
        dia_source_id,
        event_dia_source_id,
        event_broker,
    ) in rows:
        night = night_of(stored_at) if per_night else None
        group = groups.setdefault(
            (night, deployment_id, head),
            {
                "deployment": deployments[deployment_id],
                "head": head,
                "night": night,
                "products": 0,
                "excluded": Counter(
                    {
                        "replayed": 0,
                        "no_published_at": 0,
                        "reforecast": 0,
                        "no_delivery": 0,
                    }
                ),
                "latencies": [],
                "by_broker": defaultdict(list),
            },
        )
        group["products"] += 1
        excluded = group["excluded"]
        first = first_outcome.get((detection_id, deployment_id))
        if first is not None and first < created_at:
            excluded["reforecast"] += 1
            continue
        trigger = _triggering_delivery(
            dia_source_id,
            event_dia_source_id,
            event_broker,
            deliveries[detection_id],
        )
        if trigger is None:
            excluded["no_delivery"] += 1
            continue
        if trigger.published_at is None:
            excluded["no_published_at"] += 1
        elif trigger.received_at - trigger.published_at > silence:
            excluded["replayed"] += 1
        else:
            minutes = (stored_at - trigger.published_at) / timedelta(minutes=1)
            group["latencies"].append(minutes)
            group["by_broker"][trigger.broker].append(minutes)

    ordered = sorted(
        groups.values(),
        key=lambda group: (
            group["deployment"].package_name,
            group["deployment"].package_version,
            group["head"],
        ),
    )
    return ordered, silence


def latency(
    percentile: float,
    threshold_minutes: float,
    since: datetime | None,
    until: datetime | None,
) -> dict[str, Any]:
    """Measure publish-to-stored latency of products outside replays.

    Args:
        percentile: The percentile to report, above 0 and at most 100.
        threshold_minutes: Report the share stored within this many minutes.
        since: Only products stored at or after this time, or ``None``.
        until: Only products stored before this time, or ``None``.

    Returns:
        The report: its definition and options, and per deployment head the
        products counted, those left out by reason, and the latency
        summary in all and by triggering broker.

    Raises:
        ValueError: If the percentile or threshold is out of range.
    """
    if not 0 < percentile <= 100:
        raise ValueError("the percentile must be above 0 and at most 100")
    threshold = timedelta(minutes=threshold_minutes)
    if threshold <= timedelta(0):
        raise ValueError("the threshold must be positive")
    groups, silence = _latency_groups(since, until)
    heads = []
    for group in groups:
        heads.append(
            {
                "package_name": group["deployment"].package_name,
                "package_version": group["deployment"].package_version,
                "head": group["head"],
                "products": group["products"],
                "excluded": dict(group["excluded"]),
                **_latency_summary(group["latencies"], percentile, threshold),
                "by_broker": {
                    broker: _latency_summary(values, percentile, threshold)
                    for broker, values in sorted(group["by_broker"].items())
                },
            }
        )
    return {
        "definition": LATENCY_DEFINITION,
        "percentile": percentile,
        "threshold_minutes": threshold_minutes,
        "silence_minutes": silence / timedelta(minutes=1),
        "since": iso(since),
        "until": iso(until),
        "heads": heads,
    }


def _triggering_delivery(
    dia_source_id: int,
    event_dia_source_id: int | None,
    event_broker: str | None,
    deliveries: list[DeliveryTimes],
) -> DeliveryTimes | None:
    """Find the delivery that triggered a detection's outcomes.

    Args:
        dia_source_id: The detection's ``diaSourceId``.
        event_dia_source_id: The ``diaSourceId`` of the qualifying event
            recorded when it became owed, or ``None``.
        event_broker: That event's broker, or ``None``.
        deliveries: Its deliveries, earliest received first.

    Returns:
        The qualifying broker's delivery when the detection was the
        object's qualifying event when it became owed, otherwise the
        earliest-received delivery; ``None`` if there is none.
    """
    if event_dia_source_id == dia_source_id:
        for delivery in deliveries:
            if delivery.broker == event_broker:
                return delivery
    return deliveries[0] if deliveries else None


def _latency_summary(
    latencies: list[float], percentile: float, threshold: timedelta
) -> dict[str, Any]:
    """Summarize a set of latencies.

    Args:
        latencies: Latencies in minutes.
        percentile: The percentile to take.
        threshold: The latency to count shares within.

    Returns:
        The count measured, the percentile in minutes, the count and
        share at or within the threshold, and the largest latency.
    """
    limit = threshold / timedelta(minutes=1)
    within = sum(1 for value in latencies if value <= limit)
    return {
        "measured": len(latencies),
        "percentile_minutes": percentile_value(latencies, percentile),
        "within_threshold": within,
        "share_within_threshold": within / len(latencies) if latencies else None,
        "max_minutes": max(latencies) if latencies else None,
    }


def gaps(
    since: datetime | None,
    brokers: list[str] | None,
    enabled_brokers: Iterable[str],
    now: datetime | None = None,
) -> dict[str, Any]:
    """List stream gaps and each broker's time since its last delivery.

    Args:
        since: Only gaps ending at or after this time, or ``None``.
        brokers: Only these brokers, or ``None`` (or empty) for every broker
            that delivered, had a gap, or is enabled.
        enabled_brokers: The brokers the consumer is configured to read.
        now: The time to measure silence to; the current time by default.

    Returns:
        The report: the time measured to, ``since``, and per broker its
        last delivery, the seconds since, and its gaps in start order.
    """
    now = timezone.now() if now is None else now
    found = StreamGap.objects.order_by("started_at", "pk")
    if since is not None:
        found = found.filter(ended_at__gte=since)
    last_delivery = {
        broker: received
        for broker, received in Delivery.objects.values("broker")
        .order_by("broker")
        .annotate(last=Max("received_at"))
        .values_list("broker", "last")
    }
    names = (
        set(last_delivery)
        | set(found.values_list("broker", flat=True))
        | set(enabled_brokers)
    )
    if brokers:
        names = set(brokers)

    by_broker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for gap in found.filter(broker__in=names):
        by_broker[gap.broker].append(
            {
                "kind": gap.kind,
                "started_at": iso(gap.started_at),
                "ended_at": iso(gap.ended_at),
                "duration_seconds": (gap.ended_at - gap.started_at).total_seconds(),
            }
        )
    listed = []
    for name in sorted(names):
        received = last_delivery.get(name)
        listed.append(
            {
                "broker": name,
                "last_delivery_received_at": iso(received),
                "seconds_since_last_delivery": (
                    None if received is None else (now - received).total_seconds()
                ),
                "gaps": by_broker[name],
            }
        )
    return {"now": iso(now), "since": iso(since), "brokers": listed}


def histogram_percentile(histogram: Counter, percentile: float) -> int | None:
    """Take a percentile by nearest rank from counts per value.

    Gives the same value as ``percentile_value`` over the values the
    histogram counts, without expanding them.

    Args:
        histogram: Value to how many times it occurs.
        percentile: The percentile, above 0 and at most 100.

    Returns:
        The smallest value with at least ``percentile`` percent of the
        counts at or below it, or ``None`` when nothing is counted.
    """
    total = sum(histogram.values())
    if not total:
        return None
    rank = max(1, math.ceil(percentile / 100 * total))
    seen = 0
    for value in sorted(histogram):
        seen += histogram[value]
        if seen >= rank:
            return value
    return None


def intake_lag(from_night: date | None, to_night: date | None) -> dict[str, Any]:
    """Summarize publication-to-commit lag per publication night and broker.

    Args:
        from_night: The first night, or ``None`` for no lower bound.
        to_night: The last night, inclusive, or ``None`` for no upper bound.

    Returns:
        The report: its definition, the overflow bucket, and per night and
        broker the alerts measured, median, 90th percentile and maximum
        lag, the count and share within 10 minutes, and the alerts without
        a publication time.
    """
    rows = IntakeLagCount.objects.all()
    if from_night is not None:
        rows = rows.filter(night__gte=from_night)
    if to_night is not None:
        rows = rows.filter(night__lte=to_night)

    histograms: dict[tuple[date, str], Counter] = {}
    unknown: Counter = Counter()
    for night, broker, lag, count in rows.values_list(
        "night", "broker", "lag_seconds", "count"
    ):
        histogram = histograms.setdefault((night, broker), Counter())
        if lag is None:
            unknown[(night, broker)] += count
        else:
            histogram[lag] += count

    result_rows = []
    for night, broker in sorted(histograms):
        histogram = histograms[(night, broker)]
        measured = sum(histogram.values())
        within = sum(
            count
            for lag, count in histogram.items()
            if lag <= INTAKE_LAG_TARGET_SECONDS
        )
        result_rows.append(
            {
                "night": night.isoformat(),
                "broker": broker,
                "count": measured,
                "median_seconds": histogram_percentile(histogram, 50),
                "p90_seconds": histogram_percentile(histogram, 90),
                "max_seconds": max(histogram) if histogram else None,
                "over_one_hour": histogram[IntakeLagCount.OVERFLOW_SECONDS],
                "within_10_minutes": within,
                "share_within_10_minutes": within / measured if measured else None,
                "unknown_publication": unknown[(night, broker)],
            }
        )
    return {
        "definition": INTAKE_LAG_DEFINITION,
        "overflow_seconds": IntakeLagCount.OVERFLOW_SECONDS,
        "rows": result_rows,
    }


def live_nightly_summary(from_night: date, to_night: date) -> dict[str, Any]:
    """Summarize intake and forecasting for each night in a range, from raw rows.

    This reads every product, delivery and detection of the range, so its
    cost grows with the nights' volume; the ``summarize_nights`` job runs it
    one night at a time and stores the result, and requests read
    :func:`nightly_summary` instead. Every night in the range is listed,
    oldest first; a night without alerts has zero counts.

    Args:
        from_night: The first night.
        to_night: The last night, inclusive.

    Returns:
        The definition, the range, and per night the alerts taken in per
        broker and in all, the owed and missed detections, each deployment
        head's due detections by outcome (retired deployments included,
        labeled by package name and version), and each deployment
        head's product latency median and 90th percentile.

    Raises:
        ValueError: If the range is reversed.
    """
    if from_night > to_night:
        raise ValueError("the first night is after the last")
    alerts = _alerts(from_night, to_night)
    covered = {
        night["night"]: night
        for night in coverage(from_night, to_night, include_retired=True)["nights"]
    }
    latency_groups, _ = _latency_groups(
        night_start(from_night),
        night_start(to_night + timedelta(days=1)),
        per_night=True,
    )
    groups_of: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for group in latency_groups:
        groups_of[group["night"]].append(group)

    nights = []
    night = from_night
    while night <= to_night:
        found = covered.get(night.isoformat())
        detections = found["detections"]["all"] if found else {"owed": 0, "missed": 0}
        heads = [
            {
                "package_name": head["package_name"],
                "package_version": head["package_version"],
                "head": head["head"],
                **head["all"],
            }
            for head in (found["heads"] if found else [])
        ]
        nights.append(
            {
                "night": night.isoformat(),
                "alerts": _alert_counts(alerts[night]),
                "detections": detections,
                "heads": heads,
                "latency": [
                    {
                        "package_name": group["deployment"].package_name,
                        "package_version": group["deployment"].package_version,
                        "head": group["head"],
                        "products": group["products"],
                        "measured": len(group["latencies"]),
                        "median_minutes": percentile_value(group["latencies"], 50),
                        "p90_minutes": percentile_value(group["latencies"], 90),
                    }
                    for group in groups_of[night]
                ],
            }
        )
        night += timedelta(days=1)
    return {
        "definition": NIGHTLY_SUMMARY_DEFINITION,
        "from_night": from_night.isoformat(),
        "to_night": to_night.isoformat(),
        "nights": nights,
    }


def nightly_summary(from_night: date, to_night: date) -> dict[str, Any]:
    """Summarize intake and forecasting for each night in a range, from stored rows.

    Reads each night's stored summary, the job's state and the alert counts,
    so its cost does not grow with the nights' volume. Every night in the
    range is listed, oldest first. A night is pending when the job has not
    yet stored it under the current rules; a night before the first night
    with data, or after the current night, is quiet with zero counts.

    Args:
        from_night: The first night.
        to_night: The last night, inclusive.

    Returns:
        The definition, the range, when the stored summaries were last
        confirmed up to date, and per night the alerts taken in per broker
        and in all, whether it is pending, and when it is not, the owed and
        missed detections, each deployment head's due detections by outcome,
        each deployment head's product latency median and 90th percentile,
        and when its figures were computed. A caveat names the pending
        nights.

    Raises:
        ValueError: If the range is reversed.
    """
    if from_night > to_night:
        raise ValueError("the first night is after the last")
    alerts = _alerts(from_night, to_night)
    stored = {
        night: (figures, summarized_at)
        for night, figures, summarized_at in NightSummary.objects.filter(
            night__gte=from_night,
            night__lte=to_night,
            rules_version=SUMMARY_RULES_VERSION,
        ).values_list("night", "figures", "summarized_at")
    }
    state = NightSummaryState.objects.first()
    first_night = state.first_night if state is not None else None
    current = night_of(timezone.now())

    nights = []
    night = from_night
    while night <= to_night:
        entry: dict[str, Any] = {
            "night": night.isoformat(),
            "alerts": _alert_counts(alerts[night]),
        }
        if night in stored:
            figures, summarized_at = stored[night]
            entry.update(figures)
            entry["pending"] = False
            entry["summarized_at"] = iso(summarized_at)
        elif night <= current and (first_night is None or night >= first_night):
            entry["pending"] = True
        else:
            entry.update(quiet_figures())
            entry["pending"] = False
            entry["summarized_at"] = None
        nights.append(entry)
        night += timedelta(days=1)
    pending = [entry["night"] for entry in nights if entry["pending"]]
    caveats = [
        service_caveat(
            "nights_pending",
            "Only alert counts are given for these nights, whose other "
            f"figures are not stored yet: {', '.join(pending)}.",
            nights=pending,
        )
    ]
    return {
        "definition": NIGHTLY_SUMMARY_DEFINITION,
        "from_night": from_night.isoformat(),
        "to_night": to_night.isoformat(),
        "checked_at": iso(state.checked_at if state is not None else None),
        "caveats": caveats if pending else [],
        "nights": nights,
    }


def night_figures(night: date) -> dict[str, Any]:
    """Compute one night's stored figures from raw rows.

    Args:
        night: The night.

    Returns:
        The night's entry in :func:`live_nightly_summary`, without its name
        and alert counts: the owed and missed detections, the heads' due
        detections by outcome, and the heads' product latency.
    """
    (entry,) = live_nightly_summary(night, night)["nights"]
    return {
        key: value for key, value in entry.items() if key not in ("night", "alerts")
    }


def quiet_figures() -> dict[str, Any]:
    """Give the stored figures of a night with no data.

    Returns:
        Zero owed and missed detections, and no heads or latency.
    """
    return {"detections": {"owed": 0, "missed": 0}, "heads": [], "latency": []}


def _alerts(from_night: date, to_night: date) -> dict[date, dict[str, int]]:
    """Total the alerts taken in per night and broker, in the database.

    Args:
        from_night: The first night.
        to_night: The last night, inclusive.

    Returns:
        Per night, the alert count per broker.
    """
    alerts: dict[date, dict[str, int]] = defaultdict(dict)
    for night, broker, total in (
        IntakeLagCount.objects.filter(night__gte=from_night, night__lte=to_night)
        .values("night", "broker")
        .annotate(total=Sum("count"))
        .values_list("night", "broker", "total")
    ):
        alerts[night][broker] = total
    return alerts


def _alert_counts(per_broker: dict[str, int]) -> dict[str, Any]:
    """Shape one night's alert counts.

    Args:
        per_broker: The alert count per broker.

    Returns:
        The counts per broker, by broker name, and in all.
    """
    return {
        "brokers": dict(sorted(per_broker.items())),
        "all": sum(per_broker.values()),
    }
