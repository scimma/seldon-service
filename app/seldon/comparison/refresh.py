"""Keep the stored forecast comparison in step with forecasts and measurements.

Each refresh compares every object's current fingerprint (how many flux
forecasts and light-curve points it has, and the largest id of each) with
the fingerprint its stored rows were computed from, and recomputes the
objects that differ. Intake and forecasting write nothing for it. One
refresher runs at a time, under a session advisory lock, and a refresh
stops taking new objects once its time cap is reached; the rest wait for
the next refresh.

When the comparison rules change
(``compute.RULES_VERSION``) or the compared deployments change, the stored
comparison is cleared and rebuilt, and it reads as still being built until
a refresh ends with nothing left to compute.
"""

import dataclasses
import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from django.db import DatabaseError, connection, models, transaction
from django.utils import timezone
from seldon_model_contract import OutputKind

from seldon.comparison.compute import (
    RULES_VERSION,
    ComparedPair,
    ComparedRow,
    ForecastRef,
    compare_object,
    pair_rows,
)
from seldon.models import (
    ComparisonCount,
    ComparisonFingerprint,
    ComparisonPair,
    ComparisonRow,
    ComparisonState,
    LightCurvePoint,
    ModelDeployment,
    Product,
)

logger = logging.getLogger(__name__)

#: The advisory lock one comparison refresher holds at a time. It differs
#: from the consumer's housekeeping lock, so a long refresh never makes
#: another consumer skip its sweep or silence check.
REFRESH_LOCK_KEY = 0x5E1D0_C0A9E

#: Objects with more flux forecasts than this are logged when refreshed.
MANY_FORECASTS = 200

#: The time of the last point in a forecast's stored packet, found by the
#: database; null when the packet lists no points. An object followed for a
#: season has a thousand forecasts, each holding a packet of well over a
#: thousand points, so the packets themselves are never fetched here.
PACKET_LAST_TIME = models.Func(
    models.F("light_curve"),
    template=(
        "(SELECT max((point_time #>> '{}')::float8) FROM "
        "jsonb_path_query(%(expressions)s, '$.points[*].time') AS point_time)"
    ),
    output_field=models.FloatField(null=True),
)

Fingerprint = tuple[int, int, int, int]

COMPARED_MAX = 2

#: A per-night count's key: forecast night, deployment, band, histogram bin
#: and whether the rows are in the shared set.
CountKey = tuple[date, int, str, int, bool]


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
    compared = compared_deployments()
    state = _current_state(compared)
    current = _current_fingerprints(compared)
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
                written = _refresh_object(object_id, current[object_id], now, compared)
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


def compared_deployments() -> list[int]:
    """Find the deployments whose flux forecasts are compared.

    Of more than two live flux deployments, the two registered last are
    compared.

    Returns:
        Their ids, earlier-registered first.
    """
    found = [d.pk for d in flux_deployments()]
    if len(found) > COMPARED_MAX:
        logger.warning(
            "Comparison: %d live flux deployments; comparing only the %d "
            "registered last (%s)",
            len(found),
            COMPARED_MAX,
            ", ".join(str(pk) for pk in found[-COMPARED_MAX:]),
        )
    return found[-COMPARED_MAX:]


def flux_deployments() -> list[ModelDeployment]:
    """Find the live deployments that forecast fluxes.

    A live deployment does when it declares a flux-series head, so a newly
    registered release counts before its heads are enabled, or when it has
    stored a flux forecast.

    Returns:
        The deployments, earlier-registered first.
    """
    live = list(
        ModelDeployment.objects.filter(retired_at__isnull=True).order_by(
            "registered_at", "pk"
        )
    )
    undeclared = [d.pk for d in live if not _declares_flux(d.declaration)]
    with_forecasts = (
        set(
            Product.objects.filter(
                output_kind=OutputKind.FLUX_SERIES,
                claim__deployment_id__in=undeclared,
            )
            .values_list("claim__deployment_id", flat=True)
            .distinct()
        )
        if undeclared
        else set()
    )
    return [d for d in live if d.pk in with_forecasts or _declares_flux(d.declaration)]


def _declares_flux(declaration: Any) -> bool:
    """Tell whether a stored declaration names a flux-series head.

    Args:
        declaration: The declaration as the deployment registered it.

    Returns:
        Whether any of its heads returns a flux series.
    """
    heads = declaration.get("heads") if isinstance(declaration, dict) else None
    return any(
        isinstance(head, dict)
        and head.get("output_kind") == OutputKind.FLUX_SERIES.value
        for head in heads or []
    )


def _current_state(compared: list[int]) -> ComparisonState:
    """Read the stored comparison's state, clearing it if it is out of date.

    Args:
        compared: The deployments compared now, earlier-registered first.

    Returns:
        The state, under the current rules version and compared deployments.
    """
    state = ComparisonState.objects.first()
    if (
        state is not None
        and state.rules_version == RULES_VERSION
        and state.compared == compared
    ):
        return state
    with transaction.atomic():
        ComparisonRow.objects.all().delete()
        ComparisonCount.objects.all().delete()
        ComparisonPair.objects.all().delete()
        ComparisonFingerprint.objects.all().delete()
        ComparisonState.objects.all().delete()
        state = ComparisonState.objects.create(
            rules_version=RULES_VERSION, compared=compared, complete=False
        )
    logger.info(
        "Comparison rebuild started under rules version %d, comparing %s",
        RULES_VERSION,
        compared,
    )
    return state


def _current_fingerprints(compared: list[int]) -> dict[int, Fingerprint]:
    """Fingerprint every object that has a flux forecast from a compared deployment.

    Args:
        compared: The compared deployments.

    Returns:
        Per ``diaObjectId``: those flux forecasts' count and largest id, then
        point count and largest id.
    """
    compared_forecasts = Product.objects.filter(
        output_kind=OutputKind.FLUX_SERIES, claim__deployment_id__in=compared
    )
    products = compared_forecasts.values(
        object_id=models.F("claim__detection__rubin_object__dia_object_id")
    ).annotate(count=models.Count("id"), max_id=models.Max("id"))
    found = {row["object_id"]: (row["count"], row["max_id"]) for row in products}
    points = (
        LightCurvePoint.objects.filter(
            dia_object_id__in=compared_forecasts.values(
                "claim__detection__rubin_object__dia_object_id"
            )
        )
        .values("dia_object_id")
        .annotate(count=models.Count("id"), max_id=models.Max("id"))
    )
    by_object = {row["dia_object_id"]: (row["count"], row["max_id"]) for row in points}
    return {
        object_id: (*product, *by_object.get(object_id, (0, 0)))
        for object_id, product in found.items()
    }


def _refresh_object(
    object_id: int, fingerprint: Fingerprint, now: datetime, compared: list[int]
) -> int:
    """Recompute one object's rows; call it inside a transaction.

    The fingerprint stored is the one read before the object's data was
    loaded, so anything committed after that read leaves the object pending
    for the next refresh rather than marked done.

    Args:
        object_id: The object's ``diaObjectId``.
        fingerprint: Its fingerprint as read for this refresh.
        now: When it was recomputed.
        compared: The compared deployments, earlier-registered first.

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
            packet_end_mjd=(
                product["claim__detection__observed_mjd"]
                if product["packet_last_time"] is None
                else product["packet_last_time"]
            ),
        )
        for product in Product.objects.filter(
            output_kind=OutputKind.FLUX_SERIES,
            claim__detection__rubin_object__dia_object_id=object_id,
            claim__deployment_id__in=compared,
        )
        .annotate(packet_last_time=PACKET_LAST_TIME)
        .order_by("stored_at", "pk")
        .values(
            "id",
            "packet_last_time",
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
    rows, pairs = pair_rows(compare_object(forecasts, points, _load_payload), compared)
    _replace_rows(object_id, rows, pairs)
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


def _replace_rows(
    object_id: int, rows: list[ComparedRow], pairs: Sequence[ComparedPair] = ()
) -> None:
    """Swap an object's stored rows and pairs for new ones, keeping counts in step.

    Args:
        object_id: The object's ``diaObjectId``.
        rows: Its new rows.
        pairs: Its new shared-measurement pairs.
    """
    old = ComparisonRow.objects.filter(dia_object_id=object_id)
    deltas: defaultdict[CountKey, int] = defaultdict(int)
    for row in old.values(
        "forecast_night", "deployment_id", "band", "bin", "shared"
    ).annotate(count=models.Count("id")):
        key = (
            row["forecast_night"],
            row["deployment_id"],
            row["band"],
            row["bin"],
            row["shared"],
        )
        deltas[key] -= row["count"]
    old.delete()
    ComparisonPair.objects.filter(dia_object_id=object_id).delete()
    ComparisonPair.objects.bulk_create(
        ComparisonPair(dia_object_id=object_id, **dataclasses.asdict(pair))
        for pair in pairs
    )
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
            abs_error=row.abs_error,
            shared=row.shared,
        )
        for row in rows
    )
    for row in rows:
        deltas[
            (row.forecast_night, row.deployment_id, row.band, row.bin, row.shared)
        ] += 1
    _add_counts(deltas)


def _add_counts(deltas: dict[CountKey, int]) -> None:
    """Apply count changes, dropping counts that reach zero.

    Args:
        deltas: Per count key, how much the count changes.
    """
    table = ComparisonCount._meta.db_table
    changed = sorted((key, delta) for key, delta in deltas.items() if delta)
    if not changed:
        return
    with connection.cursor() as cursor:
        cursor.executemany(
            f"INSERT INTO {table} "
            "(forecast_night, deployment_id, band, bin, shared, count) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (forecast_night, deployment_id, band, bin, shared) "
            f"DO UPDATE SET count = {table}.count + EXCLUDED.count",
            [[*key, delta] for key, delta in changed],
        )
    ComparisonCount.objects.filter(count__lte=0).delete()
