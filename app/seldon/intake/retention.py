"""Release the light curves of detections whose object left the forecasting window.

A delivery keeps the list of points its alert carried so the detection's
packet can be rebuilt exactly. That is needed only while the detection can
still be forecast: the service forecasts an object from its first few
detections until about 100 days after its peak. It does not observe the
peak, so the window's end is judged by a stand-in: the object's qualifying
detection was observed at least ``release_after`` before now. A detection
is released only when three more things hold: it became owed (or was
missed) at least the pending hold before now, so live deployments have had
time to claim it; no live deployment has a claim for it still due; and it
was not released already.

Releasing empties the point lists of the detection's deliveries, deletes
their cross-object rows, and stamps the detection's release time. The
detection, its deliveries and their times, its outcomes, its products'
stored packets, and the object's points all stay. A released detection is
never claimed again, so a model enabled later with a past effective time
does not forecast it from a partial light curve.

Claim creation takes the claims lock shared for its statement; each
release transaction takes it exclusively, so a claim is never created for
a detection a concurrent release is emptying.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import DatabaseError, connection, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet

from seldon.intake.engine import PENDING_HOLD, is_concurrency_conflict
from seldon.models import (
    Delivery,
    DeliveryCrossPoint,
    Detection,
    OutcomeClaim,
    RubinObject,
)
from seldon.read import utc_to_mjd

logger = logging.getLogger("seldon.intake")

#: Session lock held by the one retention run allowed at a time.
RETENTION_LOCK_KEY = 0x5E1D0_4E1EA

#: Transaction lock between claim creation (shared) and release (exclusive).
CLAIMS_LOCK_KEY = 0x5E1D0_C1A1E

#: How long after an object's qualifying observation its light curves are
#: released, by default: generous against "about 100 days after peak".
DEFAULT_RELEASE_AFTER = timedelta(days=150)


@dataclass(frozen=True)
class ReleaseResult:
    """What one retention run did.

    Attributes:
        released: How many detections were released.
        objects: How many objects they belonged to.
        remaining: How many eligible objects were left for the next run,
            because the time cap passed or another process held them.
        failed: How many objects could not be released because of a
            database error other than another process's concurrent work;
            each is logged and tried again by the next run.
        skipped: Whether another run held the retention lock, so nothing
            was done.
    """

    released: int = 0
    objects: int = 0
    remaining: int = 0
    failed: int = 0
    skipped: bool = False


def hold_claims_lock_shared() -> None:
    """Take the claims lock shared until the current transaction ends.

    Claim creation calls this inside its transaction, so a release in
    progress finishes before claims are created and a claim is never
    created for a detection being released.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock_shared(%s)", [CLAIMS_LOCK_KEY])


def _hold_claims_lock_exclusive() -> None:
    """Take the claims lock exclusively until the current transaction ends.

    Each release transaction calls this, so claim creation, which holds the
    lock shared, never runs while a release is emptying point lists.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CLAIMS_LOCK_KEY])


def releasable(now: datetime, release_after: timedelta) -> QuerySet[Detection]:
    """Select the detections whose light curves may be released at ``now``.

    Args:
        now: The time the release is judged for, on the caller's clock.
        release_after: How long after the object's qualifying observation
            its light curves are kept.

    Returns:
        The owed or missed, not yet released detections of objects past
        the window, owed long enough ago to have been claimed, with no
        claim of a live deployment still due.
    """
    due_live_claim = OutcomeClaim.objects.filter(
        detection=OuterRef("pk"),
        state=OutcomeClaim.State.DUE,
        deployment__retired_at__isnull=True,
    )
    return (
        Detection.objects.filter(
            light_curve_released_at__isnull=True,
            rubin_object__qualifying_detection__observed_mjd__lte=utc_to_mjd(
                now - release_after
            ),
        )
        .filter(
            Q(state=Detection.State.MISSED)
            | Q(state=Detection.State.OWED, owed_at__lte=now - PENDING_HOLD)
        )
        .exclude(Exists(due_live_claim))
    )


def release_light_curves(
    now: datetime,
    time_cap: timedelta,
    release_after: timedelta = DEFAULT_RELEASE_AFTER,
    monotonic: Callable[[], float] = time.monotonic,
) -> ReleaseResult:
    """Release every releasable detection, one object per transaction.

    Only one run works at a time: a run that finds another holding the
    retention lock does nothing. The time cap is measured from the end of
    the scan, so every run makes progress; objects left when it passes, or
    held by another process, are counted as remaining for the next run. An
    object whose release fails is logged and counted, and the run goes on to
    the next one, so one failing object never holds up the rest.

    Args:
        now: The time the release is judged for, on the caller's clock.
        time_cap: How long after the scan no new object is started.
        release_after: How long after the object's qualifying observation
            its light curves are kept.
        monotonic: The clock the time cap is measured on.

    Returns:
        What was done.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [RETENTION_LOCK_KEY])
        (locked,) = cursor.fetchone()
    if not locked:
        return ReleaseResult(skipped=True)
    try:
        object_ids = list(
            releasable(now, release_after)
            .values_list("rubin_object_id", flat=True)
            .order_by("rubin_object_id")
            .distinct()
        )
        deadline = monotonic() + time_cap.total_seconds()
        released = objects = remaining = failed = 0
        for position, object_id in enumerate(object_ids):
            if monotonic() >= deadline:
                remaining += len(object_ids) - position
                break
            try:
                count = _release_object(object_id, now, release_after)
            except DatabaseError as exc:
                if not is_concurrency_conflict(exc):
                    logger.exception(
                        "Light-curve release failed for object %s", object_id
                    )
                    failed += 1
                    continue
                count = None
            if count is None:
                remaining += 1
            elif count:
                released += count
                objects += 1
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [RETENTION_LOCK_KEY])
    logger.info(
        "Light-curve release: %d detections of %d objects released, "
        "%d objects left, %d failed",
        released,
        objects,
        remaining,
        failed,
    )
    return ReleaseResult(
        released=released, objects=objects, remaining=remaining, failed=failed
    )


def _release_object(
    object_id: int, now: datetime, release_after: timedelta
) -> int | None:
    """Release one object's releasable detections in one transaction.

    The claims lock is taken first, then the object's row lock, which is
    the one intake and the pending sweep take, without waiting for it: an
    object another process holds is left for the next run, so intake never
    waits behind a release that is itself waiting for claim creation. Every
    condition is checked again under the locks.

    Args:
        object_id: The object's key.
        now: The time the release is judged for.
        release_after: How long after the qualifying observation to keep.

    Returns:
        How many detections were released, or ``None`` when another
        process held the object.
    """
    with transaction.atomic():
        _hold_claims_lock_exclusive()
        locked = list(
            RubinObject.objects.select_for_update(skip_locked=True)
            .filter(pk=object_id)
            .values_list("pk", flat=True)
        )
        if not locked:
            return None
        detection_ids = list(
            releasable(now, release_after)
            .filter(rubin_object_id=object_id)
            .values_list("pk", flat=True)
        )
        if not detection_ids:
            return 0
        Delivery.objects.filter(detection_id__in=detection_ids).update(point_ids=[])
        DeliveryCrossPoint.objects.filter(
            delivery__detection_id__in=detection_ids
        ).delete()
        Detection.objects.filter(pk__in=detection_ids).update(
            light_curve_released_at=now
        )
    return len(detection_ids)
