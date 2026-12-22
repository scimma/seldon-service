"""Keep the stored Nights summaries in step with intake and forecasting.

Each run fingerprints every night: how many covered detections were
observed in it by state, how many of their outcome claims stand in each
state per deployment head, and how many products were stored in it per
deployment head, plus the newest head revision and the summary rules
version. Every count only grows, so any change to what a night's figures
are computed from changes its fingerprint, at any age; that covers a
pending detection the sweep moves to missed (which writes no timestamp)
and a late observation of an old night. A night whose fingerprint differs
from the one its stored summary was computed from, a night with no stored
summary, and the current night are recomputed, the current night first and
then newest first. Intake and forecasting write nothing for it.

One run holds a session advisory lock, so runs never overlap, and stops
taking new nights once its time cap is reached; the rest wait for the next
run. ``checked_at`` records the last run that left every night up to date.
"""

import logging
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.db import connection, models, transaction
from django.db.models import Count, F, Max, Q, Value
from django.db.models.functions import Floor, TruncDate

from seldon.models import (
    NIGHT_START,
    Detection,
    HeadRevision,
    NightSummary,
    NightSummaryState,
    OutcomeClaim,
    Product,
    night_of,
)
from seldon.read import MJD_EPOCH, TAI_MINUS_UTC
from seldon.read.nights import (
    COVERED_STATES,
    SUMMARY_RULES_VERSION,
    night_figures,
    quiet_figures,
)

logger = logging.getLogger(__name__)

#: The advisory lock one summarizer holds at a time; distinct from the
#: consumer's and the comparison refresher's locks.
SUMMARY_LOCK_KEY = 0x5E1D0_5A11E

#: Days from MJD 0 to the start of a night, as an offset on MJD TAI: the
#: TAI-UTC difference plus half a day, since nights start at 12:00 UTC.
_NIGHT_OFFSET_DAYS = (TAI_MINUS_UTC + NIGHT_START) / timedelta(days=1)

Fingerprint = dict[str, Any]


@dataclass(frozen=True)
class SummarizeResult:
    """What one run did.

    Attributes:
        skipped: Another run held the lock, so nothing was done.
        summarized: Nights recomputed and stored.
        failed: Nights whose computation raised and were left for later.
        pending: Nights still to compute when the run stopped.
        checked: Whether every night was left up to date.
    """

    skipped: bool = False
    summarized: int = 0
    failed: int = 0
    pending: int = 0
    checked: bool = False


def summarize_nights(
    now: datetime,
    time_cap: timedelta,
    monotonic: Callable[[], float] = time.monotonic,
) -> SummarizeResult:
    """Recompute the nights whose stored summaries are out of date.

    Call it outside any transaction: each night is stored in its own.

    Args:
        now: The current time; it names the current night and is recorded as
            the check time.
        time_cap: Stop taking new nights once this much time has passed;
            at least one night is always computed.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [SUMMARY_LOCK_KEY])
        (locked,) = cursor.fetchone()
    if not locked:
        return SummarizeResult(skipped=True)
    try:
        return _summarize(now, time_cap, monotonic)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [SUMMARY_LOCK_KEY])


def _summarize(
    now: datetime, time_cap: timedelta, monotonic: Callable[[], float]
) -> SummarizeResult:
    """Do a run, holding the lock.

    Args:
        now: The current time.
        time_cap: When to stop taking new nights.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.
    """
    started = monotonic()
    current = night_of(now)
    empty = empty_fingerprint()
    prints = current_fingerprints(empty)
    first = min([*prints, current])
    state = NightSummaryState.objects.first() or NightSummaryState()
    if state.first_night != first:
        state.first_night = first
        state.save()

    stored = dict(
        NightSummary.objects.filter(rules_version=SUMMARY_RULES_VERSION).values_list(
            "night", "fingerprint"
        )
    )
    left = [current]
    night = current - timedelta(days=1)
    while night >= first:
        if stored.get(night) != prints.get(night, empty):
            left.append(night)
        night -= timedelta(days=1)

    summarized = failed = 0
    while left:
        if summarized + failed and monotonic() - started >= time_cap.total_seconds():
            break
        night = left.pop(0)
        try:
            with transaction.atomic():
                NightSummary.objects.update_or_create(
                    night=night,
                    defaults={
                        "figures": (
                            night_figures(night) if night in prints else quiet_figures()
                        ),
                        "fingerprint": prints.get(night, empty),
                        "rules_version": SUMMARY_RULES_VERSION,
                        "summarized_at": now,
                    },
                )
            summarized += 1
        except Exception:
            logger.exception(
                "Summarizing night %s failed; left for the next run", night
            )
            failed += 1

    pending = len(left) + failed
    checked = pending == 0
    if checked:
        state.checked_at = now
        state.save()
    logger.info(
        "Nights summarized: %d, failed %d, still stale %d, in %.1f s",
        summarized,
        failed,
        pending,
        monotonic() - started,
    )
    return SummarizeResult(
        summarized=summarized,
        failed=failed,
        pending=pending,
        checked=checked,
    )


def current_fingerprints(empty: Fingerprint) -> dict[date, Fingerprint]:
    """Fingerprint every night that has data.

    Args:
        empty: The fingerprint of a night with no data, from
            :func:`empty_fingerprint`.

    Returns:
        Per night with a covered detection or a stored product, the counts
        its figures are computed from, with the newest head revision and
        the summary rules version.
    """
    # Whether a detection's light curve was released changes whether it can
    # still be due, so released detections are counted apart.
    detections: dict[date, list[list[Any]]] = defaultdict(list)
    for day, state, released, count in (
        Detection.objects.filter(state__in=COVERED_STATES)
        .annotate(
            day=_observation_day("observed_mjd"),
            released=models.ExpressionWrapper(
                Q(light_curve_released_at__isnull=False),
                output_field=models.BooleanField(),
            ),
        )
        .values("day", "state", "released")
        .annotate(count=Count("id"))
        .order_by("day", "state", "released")
        .values_list("day", "state", "released", "count")
    ):
        detections[_night_of_day(day)].append([state, released, count])

    claims: dict[date, list[list[Any]]] = defaultdict(list)
    for day, deployment_id, head, state, count in (
        OutcomeClaim.objects.filter(detection__state__in=COVERED_STATES)
        .annotate(day=_observation_day("detection__observed_mjd"))
        .values("day", "deployment_id", "head", "state")
        .annotate(count=Count("id"))
        .order_by("day", "deployment_id", "head", "state")
        .values_list("day", "deployment_id", "head", "state", "count")
    ):
        claims[_night_of_day(day)].append([deployment_id, head, state, count])

    products: dict[date, list[list[Any]]] = defaultdict(list)
    for night, deployment_id, head, count in (
        Product.objects.annotate(
            stored_night=TruncDate(
                models.ExpressionWrapper(
                    F("stored_at") - Value(NIGHT_START),
                    output_field=models.DateTimeField(),
                ),
                tzinfo=UTC,
            )
        )
        .values("stored_night", "claim__deployment_id", "claim__head")
        .annotate(count=Count("id"))
        .order_by("stored_night", "claim__deployment_id", "claim__head")
        .values_list("stored_night", "claim__deployment_id", "claim__head", "count")
    ):
        products[night].append([deployment_id, head, count])

    return {
        night: {
            **empty,
            "detections": detections.get(night, []),
            "claims": claims.get(night, []),
            "products": products.get(night, []),
        }
        for night in sorted({*detections, *claims, *products})
    }


def empty_fingerprint() -> Fingerprint:
    """Fingerprint a night with no data.

    Returns:
        Empty counts, with the newest head revision and the rules version,
        which every night's figures depend on.
    """
    return {
        "rules_version": SUMMARY_RULES_VERSION,
        "revision": HeadRevision.objects.aggregate(newest=Max("pk"))["newest"],
        "detections": [],
        "claims": [],
        "products": [],
    }


def _observation_day(field: str) -> Floor:
    """Number the night of an observation time held as MJD TAI.

    Args:
        field: The MJD TAI field.

    Returns:
        An expression for the whole days from MJD 0 to the night's start.
    """
    return Floor(F(field) - Value(_NIGHT_OFFSET_DAYS))


def _night_of_day(day: float) -> date:
    """Name the night a day number from :func:`_observation_day` stands for.

    Args:
        day: The whole days from MJD 0.

    Returns:
        The night.
    """
    return MJD_EPOCH.date() + timedelta(days=int(day))
