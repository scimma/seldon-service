"""Keep each object's latest class scores ready to rank.

Each run reads the class products stored since the last one, in id order,
and keeps per object, deployment and head the one whose detection is latest
in ``(observed_mjd, dia_source_id)``. A row is replaced only by a later
detection's scores, or when the same product's caveats have changed, so
reading a product again, or out of order, changes nothing else.

Before that, a run marks the products whose light curve has only negative flux
and that do not say so yet: those stored before the forecast workers did this.
When ``RULES_VERSION`` is raised, the next run starts over from the first
product. Until it catches up, searches are answered from the scores as they
stand.

Product ids are handed out before their transactions commit, so a product
with a low id can appear after a higher one has been read. The watermark
therefore passes only products stored well before the oldest transaction
still open in the database began: anything a transaction open now will
commit was stored after it began, and has a higher id than those. Later
products are read again on the next run.

The oldest open transaction is only visible to the role that opened it, so
the job must connect with the forecast workers' database role.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import connection, transaction
from seldon_model_contract import OutputKind
from seldon_model_contract.vocabulary import CaveatCode

from seldon.domain.contract.negative_flux import NEGATIVE_FLUX_ONLY
from seldon.models import (
    ClassScore,
    ClassScoreState,
    Detection,
    OutcomeClaim,
    Product,
)

logger = logging.getLogger(__name__)

#: The advisory lock one refresh holds at a time; distinct from the
#: consumer's, the summarizer's and the comparison refresher's locks.
CLASS_SCORE_LOCK_KEY = 0x5E1D0_C1A55

#: Raise it to have every stored product read again. Version 2 marks light
#: curves with only negative flux.
RULES_VERSION = 2

#: How many products one batch reads.
BATCH_PRODUCTS = 2000

#: How long before the oldest open transaction began a product must have been
#: stored for the watermark to pass it. It covers the difference between the
#: workers' clocks, which set the stored time, and the database's.
SETTLED_AFTER = timedelta(minutes=10)


@dataclass(frozen=True)
class RefreshResult:
    """What one run did.

    Attributes:
        skipped: Another run held the lock, so nothing was done.
        read: Products read, of any kind.
        caught_up: Whether every stored product was read.
    """

    skipped: bool = False
    read: int = 0
    caught_up: bool = False


def refresh_class_scores(
    now: datetime,
    time_cap: timedelta,
    monotonic: Callable[[], float] = time.monotonic,
) -> RefreshResult:
    """Read the products stored since the last run into the class scores.

    Call it outside any transaction: each batch is stored in its own.

    Args:
        now: The current time, recorded when the run catches up.
        time_cap: Start no new batch once this much time has passed; at
            least one batch is always read.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [CLASS_SCORE_LOCK_KEY])
        (locked,) = cursor.fetchone()
    if not locked:
        return RefreshResult(skipped=True)
    try:
        return _refresh(now, time_cap, monotonic)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [CLASS_SCORE_LOCK_KEY])


def _refresh(
    now: datetime, time_cap: timedelta, monotonic: Callable[[], float]
) -> RefreshResult:
    """Do a run, holding the lock.

    Args:
        now: The current time.
        time_cap: When to start no new batch.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.
    """
    started = monotonic()
    # Taken before any product is read: a transaction that commits between
    # the two is then either read or still holds the watermark back.
    settled_before = _oldest_open_transaction() - SETTLED_AFTER
    state = ClassScoreState.objects.first() or ClassScoreState()
    if state.rules_version != RULES_VERSION:
        state.rules_version = RULES_VERSION
        state.watermark = 0
    position = state.watermark
    settled = True
    read = 0
    caught_up = False
    while not caught_up:
        if read and monotonic() - started >= time_cap.total_seconds():
            break
        batch = list(
            Product.objects.filter(pk__gt=position)
            .order_by("pk")
            .values_list("pk", "stored_at")[:BATCH_PRODUCTS]
        )
        with transaction.atomic():
            if batch:
                _mark_negative_flux(batch[0][0], batch[-1][0])
                _store_latest(batch[0][0], batch[-1][0])
                position = batch[-1][0]
                read += len(batch)
            for pk, stored_at in batch:
                settled = settled and stored_at < settled_before
                if not settled:
                    break
                state.watermark = pk
            caught_up = len(batch) < BATCH_PRODUCTS
            if caught_up:
                state.complete = True
                state.refreshed_at = now
            state.save()
    logger.info(
        "Class scores refreshed: %d products read, caught up %s, in %.1f s",
        read,
        caught_up,
        monotonic() - started,
    )
    return RefreshResult(read=read, caught_up=caught_up)


def _oldest_open_transaction() -> datetime:
    """Find when the oldest transaction still open in the database began.

    Returns:
        Its start, or the database's current time when no other is open.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT coalesce(min(xact_start), clock_timestamp()) "
            "FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )
        (oldest,) = cursor.fetchone()
    return oldest


def _mark_negative_flux(first: int, last: int) -> None:
    """Add the negative-flux caveat to the products that lack it.

    The rule is that of ``negative_flux_caveat``.

    Args:
        first: The lowest product id.
        last: The highest product id.
    """
    table = connection.ops.quote_name(Product._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            UPDATE {table}
            SET caveats = caveats || jsonb_build_array(jsonb_build_object(
                'code', %s::text,
                'detail', jsonb_build_object(
                    'n_points', jsonb_array_length(light_curve -> 'points')
                )
            ))
            WHERE id BETWEEN %s AND %s
              AND NOT caveats @> jsonb_build_array(
                  jsonb_build_object('code', %s::text)
              )
              AND jsonb_path_exists(light_curve, '$.points[*].flux ? (@ < 0)')
              AND NOT jsonb_path_exists(light_curve, '$.points[*].flux ? (@ >= 0)')
            """,
            [NEGATIVE_FLUX_ONLY, first, last, NEGATIVE_FLUX_ONLY],
        )


def _store_latest(first: int, last: int) -> None:
    """Keep the latest scores among a range of products.

    The most probable class is the first with the highest probability in the
    stored order, as ``seldon.read.objects.predicted_class`` picks it. The
    latest products are chosen first, so that only their light curves, which
    are large, are unpacked to be counted.

    Args:
        first: The lowest product id.
        last: The highest product id.
    """
    quote = connection.ops.quote_name
    score, product, claim, detection = (
        quote(model._meta.db_table)
        for model in (ClassScore, Product, OutcomeClaim, Detection)
    )
    columns = (
        "rubin_object_id, deployment_id, head, product_id, dia_source_id, "
        "observed_mjd, probabilities, predicted_class, n_points, caveats, sparse"
    )
    replaced = ", ".join(
        f"{column} = EXCLUDED.{column}" for column in columns.split(", ")[3:]
    )
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            INSERT INTO {score} ({columns})
            SELECT latest.rubin_object_id, latest.deployment_id, latest.head, p.id,
                latest.dia_source_id, latest.observed_mjd,
                p.payload -> 'probabilities',
                (SELECT key
                 FROM jsonb_each_text(p.payload -> 'probabilities')
                      WITH ORDINALITY AS entry (key, value, position)
                 ORDER BY value::double precision DESC, position LIMIT 1),
                coalesce(jsonb_array_length(p.light_curve -> 'points'), 0),
                p.caveats,
                p.caveats @> jsonb_build_array(jsonb_build_object('code', %s::text))
            FROM (
                SELECT DISTINCT ON (d.rubin_object_id, c.deployment_id, c.head)
                    d.rubin_object_id, c.deployment_id, c.head, p.id AS product_id,
                    d.dia_source_id, d.observed_mjd
                FROM {product} p
                JOIN {claim} c ON c.id = p.claim_id
                JOIN {detection} d ON d.id = c.detection_id
                WHERE p.id BETWEEN %s AND %s
                  AND p.output_kind = %s
                  AND p.payload -> 'probabilities' <> '{{}}'::jsonb
                ORDER BY d.rubin_object_id, c.deployment_id, c.head,
                    d.observed_mjd DESC, d.dia_source_id DESC
            ) latest
            JOIN {product} p ON p.id = latest.product_id
            ON CONFLICT (rubin_object_id, deployment_id, head)
            DO UPDATE SET {replaced}
            WHERE (EXCLUDED.observed_mjd, EXCLUDED.dia_source_id)
                > ({score}.observed_mjd, {score}.dia_source_id)
                OR (EXCLUDED.product_id = {score}.product_id
                    AND EXCLUDED.caveats <> {score}.caveats)
            """,
            [
                CaveatCode.SPARSE_LIGHT_CURVE.value,
                first,
                last,
                OutputKind.CLASS_PROBABILITIES.value,
            ],
        )
