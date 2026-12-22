"""Keep the stored forecast comparison in step with forecasts and measurements.

Each refresh compares every object's current fingerprint (how many flux
forecasts and light-curve points it has, and the largest id of each) with
the fingerprint its stored rows were computed from, and recomputes the
objects that differ. Intake and forecasting write nothing for it. One
refresher runs at a time, under a session advisory lock, and a refresh
stops taking new objects once its time cap is reached; the rest wait for
the next refresh.

When the comparison rules change (``compute.RULES_VERSION``), the stored
comparison is cleared and rebuilt, and it reads as still being built until
a refresh ends with nothing left to compute.
"""

import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from django.db import DatabaseError, connection, models, transaction
from django.utils import timezone
from seldon_model_contract import OutputKind

from seldon.comparison.compute import (
    RULES_VERSION,
    ComparedRow,
    ForecastRef,
    compare_object,
    packet_end,
)
from seldon.models import (
    ComparisonCount,
    ComparisonFingerprint,
    ComparisonRow,
    ComparisonState,
    LightCurvePoint,
    Product,
)

logger = logging.getLogger(__name__)

#: The advisory lock one comparison refresher holds at a time. It differs
#: from the consumer's housekeeping lock, so a long refresh never makes
#: another consumer skip its sweep or silence check.
REFRESH_LOCK_KEY = 0x5E1D0_C0A9E

#: Objects with more flux forecasts than this are logged when refreshed.
MANY_FORECASTS = 200

Fingerprint = tuple[int, int, int, int]

#: A per-night count's key: forecast night, band and histogram bin.
CountKey = tuple[date, str, int]


@dataclass(frozen=True)
class RefreshResult:
    """What one refresh did.

    Attributes:
        skipped: Another refresher held the lock, so nothing was done.
        refreshed: Objects recomputed.
        failed: Objects whose computation raised and were left for later.
        rows: Comparison rows written.
        pending: Objects still to compute when the refresh stopped.
        complete: Whether the stored comparison is complete afterwards.
    """

    skipped: bool = False
    refreshed: int = 0
    failed: int = 0
    rows: int = 0
    pending: int = 0
    complete: bool = False


def refresh_comparison(
    now: datetime,
    time_cap: timedelta,
    monotonic: Callable[[], float] = time.monotonic,
) -> RefreshResult:
    """Recompute the objects whose forecasts or measurements changed.

    Call it outside any transaction: each object is computed in its own.

    Args:
        now: The time to record as the last update.
        time_cap: Stop taking new objects once this much time has passed.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.

    Raises:
        DatabaseError: A database error, after the lock is released.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [REFRESH_LOCK_KEY])
        (locked,) = cursor.fetchone()
    if not locked:
        return RefreshResult(skipped=True)
    try:
        return _refresh(now, time_cap, monotonic)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [REFRESH_LOCK_KEY])


def refresh_all(now: datetime | None = None) -> RefreshResult:
    """Refresh until nothing is left, with no time cap.

    Args:
        now: The time to record as the last update; now by default.

    Returns:
        What was done.
    """
    return refresh_comparison(now or timezone.now(), timedelta.max)


def _refresh(
    now: datetime, time_cap: timedelta, monotonic: Callable[[], float]
) -> RefreshResult:
    """Do a refresh, holding the lock.

    Args:
        now: The time to record as the last update.
        time_cap: Stop taking new objects once this much time has passed
            computing objects; the scan for changed objects comes first and
            is not counted, so every refresh can make progress.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.
    """
    scan_started = monotonic()
    state = _current_state()
    current = _current_fingerprints()
    stored = {
        row[0]: tuple(row[1:])
        for row in ComparisonFingerprint.objects.values_list(
            "dia_object_id",
            "product_count",
            "product_max_id",
            "point_count",
            "point_max_id",
        )
    }
    left = deque(
        sorted(
            object_id
            for object_id, fingerprint in current.items()
            if stored.get(object_id) != fingerprint
        )
    )
    gone = sorted(set(stored) - set(current))
    started = monotonic()
    if started - scan_started >= time_cap.total_seconds():
        logger.warning(
            "Comparison refresh: finding changed objects took %.1f s, over the "
            "%.1f s time cap",
            started - scan_started,
            time_cap.total_seconds(),
        )
    refreshed = failed = rows = 0
    for object_id in gone:
        with transaction.atomic():
            _replace_rows(object_id, [])
            ComparisonFingerprint.objects.filter(dia_object_id=object_id).delete()
    while left:
        if monotonic() - started >= time_cap.total_seconds():
            break
        object_id = left.popleft()
        try:
            with transaction.atomic():
                written = _refresh_object(object_id, current[object_id], now)
        except DatabaseError:
            raise
        except Exception:
            logger.exception("Comparison refresh failed for object %d", object_id)
            failed += 1
            continue
        refreshed += 1
        rows += written
    complete = not left
    if complete:
        state.complete = True
        state.updated_at = now
        with transaction.atomic():
            state.save(update_fields=["complete", "updated_at"])
    logger.info(
        "Comparison refresh: %d refreshed, %d failed, %d rows, %d pending, %.1f s",
        refreshed,
        failed,
        rows,
        len(left),
        monotonic() - started,
    )
    return RefreshResult(
        refreshed=refreshed,
        failed=failed,
        rows=rows,
        pending=len(left),
        complete=state.complete,
    )


def _current_state() -> ComparisonState:
    """Read the stored comparison's state, clearing it if its rules are old.

    Returns:
        The state, under the current rules version.
    """
    state = ComparisonState.objects.first()
    if state is not None and state.rules_version == RULES_VERSION:
        return state
    with transaction.atomic():
        ComparisonRow.objects.all().delete()
        ComparisonCount.objects.all().delete()
        ComparisonFingerprint.objects.all().delete()
        ComparisonState.objects.all().delete()
        state = ComparisonState.objects.create(
            rules_version=RULES_VERSION, complete=False
        )
    logger.info("Comparison rebuild started under rules version %d", RULES_VERSION)
    return state


def _current_fingerprints() -> dict[int, Fingerprint]:
    """Fingerprint every object that has a flux forecast.

    Returns:
        Per ``diaObjectId``: flux forecast count and largest id, then point
        count and largest id.
    """
    products = (
        Product.objects.filter(output_kind=OutputKind.FLUX_SERIES)
        .values(object_id=models.F("claim__detection__rubin_object__dia_object_id"))
        .annotate(count=models.Count("id"), max_id=models.Max("id"))
    )
    found = {row["object_id"]: (row["count"], row["max_id"]) for row in products}
    points = (
        LightCurvePoint.objects.filter(
            dia_object_id__in=Product.objects.filter(
                output_kind=OutputKind.FLUX_SERIES
            ).values("claim__detection__rubin_object__dia_object_id")
        )
        .values("dia_object_id")
        .annotate(count=models.Count("id"), max_id=models.Max("id"))
    )
    by_object = {row["dia_object_id"]: (row["count"], row["max_id"]) for row in points}
    return {
        object_id: (*product, *by_object.get(object_id, (0, 0)))
        for object_id, product in found.items()
    }


def _refresh_object(object_id: int, fingerprint: Fingerprint, now: datetime) -> int:
    """Recompute one object's rows; call it inside a transaction.

    The fingerprint stored is the one read before the object's data was
    loaded, so anything committed after that read leaves the object pending
    for the next refresh rather than marked done.

    Args:
        object_id: The object's ``diaObjectId``.
        fingerprint: Its fingerprint as read for this refresh.
        now: When it was recomputed.

    Returns:
        How many rows it now has.
    """
    forecasts = [
        ForecastRef(
            product_id=product["id"],
            deployment_id=product["claim__deployment_id"],
            head=product["claim__head"],
            dia_source_id=product["claim__detection__dia_source_id"],
            observed_mjd=product["claim__detection__observed_mjd"],
            packet_end_mjd=packet_end(
                product["light_curve"], product["claim__detection__observed_mjd"]
            ),
        )
        for product in Product.objects.filter(
            output_kind=OutputKind.FLUX_SERIES,
            claim__detection__rubin_object__dia_object_id=object_id,
        )
        .order_by("stored_at", "pk")
        .values(
            "id",
            "light_curve",
            "claim__deployment_id",
            "claim__head",
            "claim__detection__dia_source_id",
            "claim__detection__observed_mjd",
        )
    ]
    if len(forecasts) > MANY_FORECASTS:
        logger.info(
            "Comparison refresh: object %d has %d flux forecasts",
            object_id,
            len(forecasts),
        )
    points = LightCurvePoint.objects.filter(dia_object_id=object_id).order_by(
        "observed_mjd", "band"
    )
    rows = compare_object(forecasts, points, _load_payload)
    _replace_rows(object_id, rows)
    product_count, product_max_id, point_count, point_max_id = fingerprint
    ComparisonFingerprint.objects.update_or_create(
        dia_object_id=object_id,
        defaults={
            "product_count": product_count,
            "product_max_id": product_max_id,
            "point_count": point_count,
            "point_max_id": point_max_id,
            "refreshed_at": now,
        },
    )
    return len(rows)


def _load_payload(product_id: int) -> dict[str, Any]:
    """Fetch one product's payload.

    Args:
        product_id: The product's id.

    Returns:
        Its flux series.
    """
    return Product.objects.values_list("payload", flat=True).get(pk=product_id)


def _replace_rows(object_id: int, rows: list[ComparedRow]) -> None:
    """Swap an object's stored rows for new ones, keeping the counts in step.

    Args:
        object_id: The object's ``diaObjectId``.
        rows: Its new rows.
    """
    old = ComparisonRow.objects.filter(dia_object_id=object_id)
    deltas: defaultdict[CountKey, int] = defaultdict(int)
    for row in old.values("forecast_night", "band", "bin").annotate(
        count=models.Count("id")
    ):
        deltas[(row["forecast_night"], row["band"], row["bin"])] -= row["count"]
    old.delete()
    ComparisonRow.objects.bulk_create(
        ComparisonRow(
            dia_object_id=object_id,
            band=row.band,
            observed_mjd=row.observed_mjd,
            observed_flux=row.observed_flux,
            observed_flux_err=row.observed_flux_err,
            deployment_id=row.deployment_id,
            head=row.head,
            forecast_dia_source_id=row.forecast_dia_source_id,
            forecast_night=row.forecast_night,
            forecast_flux=row.forecast_flux,
            forecast_flux_err=row.forecast_flux_err,
            residual=row.residual,
            abs_residual=abs(row.residual),
            bin=row.bin,
        )
        for row in rows
    )
    for row in rows:
        deltas[(row.forecast_night, row.band, row.bin)] += 1
    _add_counts(deltas)


def _add_counts(deltas: dict[CountKey, int]) -> None:
    """Apply count changes, dropping counts that reach zero.

    Args:
        deltas: Per night, band and bin, how much the count changes.
    """
    table = ComparisonCount._meta.db_table
    changed = sorted((key, delta) for key, delta in deltas.items() if delta)
    if not changed:
        return
    with connection.cursor() as cursor:
        cursor.executemany(
            f"INSERT INTO {table} (forecast_night, band, bin, count) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (forecast_night, band, bin) "
            f"DO UPDATE SET count = {table}.count + EXCLUDED.count",
            [[night, band, bin_, delta] for (night, band, bin_), delta in changed],
        )
    ComparisonCount.objects.filter(count__lte=0).delete()
