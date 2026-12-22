"""Tests for releasing light curves once an object leaves the forecasting window.

Detections are made owed through intake, so their deliveries, point lists
and qualifying detection are stored as in service. Each test then places the
owed time and the release time where the case needs them. These need the
compose ``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

import io
import threading
from datetime import datetime, timedelta
from typing import Any
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import DatabaseError, OperationalError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from prometheus_client import CollectorRegistry

from seldon.forecasting import store
from seldon.forecasting.worker import start
from seldon.intake.engine import process_delivery, sweep_pending
from seldon.intake import retention
from seldon.intake.retention import (
    CLAIMS_LOCK_KEY,
    RETENTION_LOCK_KEY,
    release_light_curves,
)
from seldon.metrics import SeldonCollector
from seldon.models import Delivery as StoredDelivery
from seldon.models import (
    DeliveryCrossPoint,
    Detection,
    LightCurvePoint,
    OutcomeClaim,
    Product,
)
from seldon.models import night_of
from seldon.read import mjd_to_utc
from seldon.read.night_store import summarize_nights
from seldon.read.nights import coverage, live_nightly_summary, nightly_summary
from seldon.schema import wait_for_migrations
from seldon.tests.test_forecast_worker import (
    CLASSES,
    StubPackage,
    enable,
    worker_settings,
)
from seldon.tests.test_intake_engine import (
    ABOVE,
    FIRST_NIGHT,
    OBJECT_ID,
    THRESHOLDS,
    delivery,
    point,
    source_id,
)

#: The qualifying detection's observation time, on the wall clock.
QUALIFIED = mjd_to_utc(FIRST_NIGHT + 1)

#: A time just past the window: 151 days after the qualifying observation.
PAST_WINDOW = QUALIFIED + timedelta(days=151)

#: A time just inside it: 149 days after.
IN_WINDOW = QUALIFIED + timedelta(days=149)

CAP = timedelta(minutes=5)


def owed_detection(
    object_id: int = OBJECT_ID, owed_at: datetime = QUALIFIED + timedelta(days=1)
) -> Detection:
    """Make the object's night 1 detection owed through intake.

    Fink qualifies night 1, carrying night 0, so the delivery's point list
    holds two points. The owed time is then moved to ``owed_at``.

    Args:
        object_id: The object's ``diaObjectId``.
        owed_at: The owed time to give the detection.

    Returns:
        The owed detection.
    """
    process_delivery(
        delivery(
            1,
            "fink",
            ABOVE,
            previous=(point(0, object_id=object_id),),
            object_id=object_id,
        ),
        THRESHOLDS,
    )
    Detection.objects.filter(dia_source_id=source_id(1, object_id)).update(
        owed_at=owed_at
    )
    return Detection.objects.get(dia_source_id=source_id(1, object_id))


def release(now: datetime, **options: Any):
    """Run one release at ``now`` with the default window.

    Args:
        now: The time to judge the release for.
        **options: Passed to ``release_light_curves``.

    Returns:
        What the run did.
    """
    return release_light_curves(now, options.pop("time_cap", CAP), **options)


class ReleaseTests(TestCase):
    """Which detections are released, and what a release changes."""

    def assert_released(self, detection: Detection, at: datetime) -> None:
        """Check that a detection's light curve was released at a time.

        Args:
            detection: The detection.
            at: The release time expected.
        """
        detection.refresh_from_db()
        self.assertEqual(detection.light_curve_released_at, at)
        for stored in StoredDelivery.objects.filter(detection=detection):
            self.assertEqual(stored.point_ids, [])
            self.assertFalse(stored.cross_points.exists())

    def assert_kept(self, detection: Detection) -> None:
        """Check that a detection's light curve is still kept.

        Args:
            detection: The detection.
        """
        detection.refresh_from_db()
        self.assertIsNone(detection.light_curve_released_at)
        self.assertEqual(
            len(StoredDelivery.objects.get(detection=detection).point_ids), 2
        )

    def test_detection_past_the_window_is_released(self) -> None:
        """An owed detection of an object qualified 151 days ago, with no
        claim, is released: its delivery's list is emptied and it is
        marked. The detection, its delivery and the object's points stay."""
        owed = owed_detection()

        result = release(PAST_WINDOW)

        self.assertEqual((result.released, result.objects), (1, 1))
        self.assert_released(owed, PAST_WINDOW)
        self.assertEqual(StoredDelivery.objects.filter(detection=owed).count(), 1)
        self.assertEqual(LightCurvePoint.objects.count(), 2)

    def test_detection_inside_the_window_is_kept(self) -> None:
        """The same detection 149 days after the qualifying observation is
        kept."""
        owed = owed_detection()

        result = release(IN_WINDOW)

        self.assertEqual(result.released, 0)
        self.assert_kept(owed)

    def test_newly_owed_detection_of_an_old_object_is_kept(self) -> None:
        """A detection owed an hour ago is kept, though its object is past
        the window: live deployments get the pending hold to claim it."""
        owed = owed_detection(owed_at=PAST_WINDOW - timedelta(hours=1))

        release(PAST_WINDOW)

        self.assert_kept(owed)

    def test_due_claim_of_a_live_deployment_keeps_the_set_until_it_settles(
        self,
    ) -> None:
        """A live deployment's claim being retried keeps the set; once it
        settles, the next run releases it."""
        owed = owed_detection()
        worker = start(StubPackage(), worker_settings())
        revision = enable(worker.deployment, CLASSES)
        claim = OutcomeClaim.objects.create(
            detection=owed,
            deployment=worker.deployment,
            head=CLASSES,
            revision=revision,
            state=OutcomeClaim.State.DUE,
            attempts=1,
        )

        release(PAST_WINDOW)
        self.assert_kept(owed)

        claim.state = OutcomeClaim.State.FAILURE
        claim.save()
        release(PAST_WINDOW)
        self.assert_released(owed, PAST_WINDOW)

    def test_due_claim_of_a_retired_deployment_does_not_keep_the_set(self) -> None:
        """A retired deployment never settles its due claims, so they do not
        keep a set."""
        owed = owed_detection()
        worker = start(StubPackage(), worker_settings())
        revision = enable(worker.deployment, CLASSES)
        OutcomeClaim.objects.create(
            detection=owed,
            deployment=worker.deployment,
            head=CLASSES,
            revision=revision,
            state=OutcomeClaim.State.DUE,
        )
        worker.deployment.retired_at = QUALIFIED
        worker.deployment.save()

        release(PAST_WINDOW)

        self.assert_released(owed, PAST_WINDOW)

    def test_missed_detection_past_the_window_is_released(self) -> None:
        """A missed detection's set is released by the same rule: nothing
        will ever forecast it."""
        owed = owed_detection()
        Detection.objects.filter(pk=owed.pk).update(state=Detection.State.MISSED)

        release(PAST_WINDOW)

        self.assert_released(owed, PAST_WINDOW)

    def test_replay_clock_before_the_owed_time_releases_nothing(self) -> None:
        """Owed times are on the wall clock, so a release judged on a
        replay's clock, before the detection became owed, keeps it."""
        owed = owed_detection(owed_at=PAST_WINDOW + timedelta(days=30))

        release(PAST_WINDOW)

        self.assert_kept(owed)

    def test_release_deletes_cross_object_rows(self) -> None:
        """A delivery that carried another object's point loses its
        cross-object row when released, and the point itself stays."""
        owed = owed_detection()
        other = LightCurvePoint.objects.create(
            dia_object_id=OBJECT_ID + 1,
            dia_source_id=source_id(5, OBJECT_ID + 1),
            observed_mjd=FIRST_NIGHT,
            band="r",
            flux=1.0,
            flux_err=0.1,
        )
        stored = StoredDelivery.objects.get(detection=owed)
        DeliveryCrossPoint.objects.create(delivery=stored, point=other)

        release(PAST_WINDOW)

        self.assertFalse(DeliveryCrossPoint.objects.exists())
        self.assertTrue(LightCurvePoint.objects.filter(pk=other.pk).exists())

    def test_products_and_their_packets_are_unchanged(self) -> None:
        """A product stored before release keeps its packet."""
        owed = owed_detection()
        worker = start(StubPackage(), worker_settings())
        enable(worker.deployment, CLASSES)
        worker.run(until_idle=True)
        before = list(Product.objects.values_list("pk", "light_curve"))

        release(PAST_WINDOW)

        self.assertTrue(before)
        self.assertEqual(list(Product.objects.values_list("pk", "light_curve")), before)
        self.assert_released(owed, PAST_WINDOW)

    def test_released_point_set_never_deletes_a_point(self) -> None:
        """After release, the sweep discarding the object's remaining pending
        detection keeps every point, since the object still has a
        detection."""
        owed_detection()
        process_delivery(
            delivery(0, "babamul", previous=(), received_at=QUALIFIED), THRESHOLDS
        )
        release(PAST_WINDOW)

        sweep_pending(PAST_WINDOW)

        self.assertEqual(LightCurvePoint.objects.count(), 2)

    def test_time_cap_leaves_objects_for_the_next_run(self) -> None:
        """With the cap passed after the first object, the second is left
        for the next run, which releases it."""
        owed_detection()
        owed_detection(object_id=OBJECT_ID + 1)
        ticks = iter([0.0, 0.0, 1000.0])

        first = release(PAST_WINDOW, monotonic=lambda: next(ticks))
        second = release(PAST_WINDOW)

        self.assertEqual((first.released, first.remaining), (1, 1))
        self.assertEqual((second.released, second.remaining), (1, 0))
        self.assertEqual(
            Detection.objects.filter(light_curve_released_at__isnull=True).count(), 0
        )


class ReleasedDetectionClaimTests(TestCase):
    """A released detection is never claimed and never counted as due."""

    def test_backdated_head_does_not_claim_a_released_detection(self) -> None:
        """A deployment enabled from the epoch, after one detection was
        released, claims only the other one; the released detection's
        products are untouched."""
        released = owed_detection()
        kept = owed_detection(object_id=OBJECT_ID + 1, owed_at=PAST_WINDOW)
        release(PAST_WINDOW)
        worker = start(StubPackage(), worker_settings())
        enable(worker.deployment, CLASSES)

        store.ensure_claims(worker.deployment)

        claimed = set(OutcomeClaim.objects.values_list("detection_id", flat=True))
        self.assertEqual(claimed, {kept.pk})
        released.refresh_from_db()
        self.assertIsNotNone(released.light_curve_released_at)

    def test_coverage_does_not_count_a_released_detection_as_due(self) -> None:
        """An enabled head with no claim makes an owed detection due in the
        coverage report, unless its light curve was released."""
        owed = owed_detection()
        worker = start(StubPackage(), worker_settings())
        enable(worker.deployment, CLASSES)

        def due() -> int:
            return sum(
                head["all"]["due"]
                for night in coverage(None, None)["nights"]
                for head in night["heads"]
            )

        self.assertEqual(due(), 1)
        Detection.objects.filter(pk=owed.pk).update(light_curve_released_at=PAST_WINDOW)
        self.assertEqual(due(), 0)

    def test_released_detection_is_not_unclaimed(self) -> None:
        """The oldest-unclaimed gauge ignores a released detection."""
        now = QUALIFIED + timedelta(days=1, hours=1)
        owed = owed_detection()
        Detection.objects.filter(pk=owed.pk).update(light_curve_released_at=now)
        registry = CollectorRegistry()
        registry.register(SeldonCollector(clock=lambda: now))

        value = registry.get_sample_value("seldon_oldest_unclaimed_owed_age_seconds")

        self.assertEqual(value, 0.0)


class StoredNightTests(TransactionTestCase):
    """A stored night summary follows a release like the live figures do."""

    def test_released_detection_stops_being_due_in_the_stored_night(self) -> None:
        """An owed detection under an enabled head, never claimed, is due in
        the stored night. After its light curve is released, the next
        summary run recomputes that night, and the stored figures match the
        live ones: it is no longer due."""
        owed = owed_detection()
        worker = start(StubPackage(), worker_settings())
        enable(worker.deployment, CLASSES)
        night = night_of(mjd_to_utc(owed.observed_mjd))
        summarize_nights(PAST_WINDOW, timedelta(minutes=5))
        stored_before = nightly_summary(night, night)["nights"][0]
        self.assertEqual(sum(head["due"] for head in stored_before["heads"]), 1)

        Detection.objects.filter(pk=owed.pk).update(light_curve_released_at=PAST_WINDOW)
        summarize_nights(PAST_WINDOW, timedelta(minutes=5))

        stored = nightly_summary(night, night)["nights"][0]
        live = live_nightly_summary(night, night)["nights"][0]
        self.assertEqual(stored["heads"], live["heads"])
        self.assertEqual(sum(head["due"] for head in stored["heads"]), 0)


class ClaimsLockTests(TransactionTestCase):
    """Claim creation waits while a release holds the claims lock."""

    def test_claim_creation_waits_for_a_release_in_progress(self) -> None:
        """While another connection holds the claims lock exclusively, claim
        creation cannot proceed."""
        owed_detection(owed_at=PAST_WINDOW)
        worker = start(StubPackage(), worker_settings())
        enable(worker.deployment, CLASSES)
        held = threading.Event()
        done = threading.Event()

        def hold() -> None:
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(%s)", [CLAIMS_LOCK_KEY]
                    )
                    held.set()
                    done.wait(10)
            finally:
                connection.close()

        holder = threading.Thread(target=hold)
        holder.start()
        try:
            held.wait(10)
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '300ms'")
                with self.assertRaises(OperationalError):
                    store.ensure_claims(worker.deployment)
        finally:
            done.set()
            holder.join()
        self.assertFalse(OutcomeClaim.objects.exists())


class RetentionConcurrencyTests(TransactionTestCase):
    """Release never waits on another process: it skips and leaves work."""

    def hold_in_another_connection(self, sql: str, params: list[Any]):
        """Run a statement in another connection, inside an open transaction.

        Args:
            sql: The locking statement.
            params: Its parameters.

        Returns:
            A function that ends the transaction and closes the connection.
        """
        held = threading.Event()
        done = threading.Event()

        def hold() -> None:
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(sql, params)
                    held.set()
                    done.wait(10)
            finally:
                connection.close()

        holder = threading.Thread(target=hold)
        holder.start()
        held.wait(10)

        def release() -> None:
            done.set()
            holder.join()

        return release

    def test_run_while_another_holds_the_retention_lock_does_nothing(self) -> None:
        """A run that finds the retention lock held by another session
        releases nothing and says it skipped."""
        owed = owed_detection()
        end = self.hold_in_another_connection(
            "SELECT pg_advisory_xact_lock(%s)", [RETENTION_LOCK_KEY]
        )
        try:
            result = release(PAST_WINDOW)
        finally:
            end()

        self.assertTrue(result.skipped)
        owed.refresh_from_db()
        self.assertIsNone(owed.light_curve_released_at)

    def test_object_held_by_another_process_is_left_for_the_next_run(self) -> None:
        """With one object's row locked elsewhere, as intake or the sweep would
        hold it, the run releases the other object at once and counts the
        held one as remaining instead of waiting for it."""
        held = owed_detection()
        free = owed_detection(object_id=OBJECT_ID + 1)
        end = self.hold_in_another_connection(
            "SELECT id FROM seldon_rubinobject WHERE id = %s FOR UPDATE",
            [held.rubin_object_id],
        )
        try:
            result = release(PAST_WINDOW)
        finally:
            end()

        self.assertEqual((result.released, result.remaining), (1, 1))
        held.refresh_from_db()
        free.refresh_from_db()
        self.assertIsNone(held.light_curve_released_at)
        self.assertIsNotNone(free.light_curve_released_at)

    def test_release_waits_for_claim_creation_in_progress(self) -> None:
        """While claim creation holds the claims lock shared, a release
        cannot empty a point list: under a lock timeout the object counts as
        failed and stays unreleased."""
        owed = owed_detection()
        end = self.hold_in_another_connection(
            "SELECT pg_advisory_xact_lock_shared(%s)", [CLAIMS_LOCK_KEY]
        )
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '300ms'")
                with self.assertLogs("seldon.intake", "ERROR"):
                    result = release(PAST_WINDOW)
        finally:
            end()

        self.assertEqual((result.released, result.failed), (0, 1))
        owed.refresh_from_db()
        self.assertIsNone(owed.light_curve_released_at)


class CommandTests(TestCase):
    """The scheduled command's guards."""

    def test_unapplied_migrations_skip_the_run_cleanly(self) -> None:
        """A run on an image the consumer has not migrated to yet changes
        nothing, says it is skipped, and exits without an error, so its Job
        does not count as failed."""
        owed = owed_detection()
        out = io.StringIO()
        with mock.patch(
            "seldon.management.commands.release_light_curves.unapplied_migrations",
            return_value=2,
        ):
            call_command("release_light_curves", stdout=out)
        self.assertIn("2 migrations are not applied yet", out.getvalue())
        owed.refresh_from_db()
        self.assertIsNone(owed.light_curve_released_at)

    def test_command_releases_past_the_window_and_keeps_inside_it(self) -> None:
        """The command judges the window on the wall clock: a detection
        whose object qualified long ago is released, and a window longer
        than that keeps it."""
        kept = owed_detection()
        days = (timezone.now() - QUALIFIED).days + 30
        out = io.StringIO()
        call_command("release_light_curves", f"--release-after-days={days}", stdout=out)
        kept.refresh_from_db()
        self.assertIsNone(kept.light_curve_released_at)

        call_command("release_light_curves", stdout=out)

        kept.refresh_from_db()
        self.assertIsNotNone(kept.light_curve_released_at)
        self.assertIn("Released 1 detections of 1 objects", out.getvalue())

    def test_failing_object_is_reported_and_the_rest_released(self) -> None:
        """A database error on one object is logged and counted; the run
        releases the next object and the command reports the failure."""
        owed_detection()
        later = owed_detection(object_id=OBJECT_ID + 1)
        real = retention._release_object
        first = Detection.objects.get(dia_source_id=source_id(1)).rubin_object_id

        def flaky(object_id: int, *args: Any) -> int | None:
            if object_id == first:
                raise DatabaseError("boom")
            return real(object_id, *args)

        with mock.patch.object(retention, "_release_object", side_effect=flaky):
            with self.assertLogs("seldon.intake", "ERROR"):
                with self.assertRaisesRegex(CommandError, "1 objects could not"):
                    call_command("release_light_curves", stdout=io.StringIO())

        later.refresh_from_db()
        self.assertIsNotNone(later.light_curve_released_at)


class MigrationWaitTests(TestCase):
    """Processes on a new image wait for the consumer's migrations."""

    def test_forecast_worker_waits_before_registering(self) -> None:
        """The worker command waits for migrations before it registers its
        release, so it never claims against an unmigrated schema."""
        order: list[str] = []

        class Registered(Exception):
            """Stops the command once it registers."""

        def register(*args: Any, **kwargs: Any) -> None:
            order.append("start")
            raise Registered

        command = "seldon.management.commands.forecast_worker"
        with (
            mock.patch(
                f"{command}.get_worker_settings", return_value=worker_settings()
            ),
            mock.patch(f"{command}.load_package", return_value=StubPackage()),
            mock.patch(
                f"{command}.wait_for_migrations",
                side_effect=lambda: order.append("wait"),
            ),
            mock.patch(f"{command}.start", side_effect=register),
        ):
            with self.assertRaises(Registered):
                call_command("forecast_worker")

        self.assertEqual(order, ["wait", "start"])

    def test_waits_until_every_migration_is_applied(self) -> None:
        """With one migration unapplied, the wait sleeps until none is."""
        sleeps: list[float] = []
        with mock.patch("seldon.schema.unapplied_migrations", side_effect=[1, 1, 0]):
            wait_for_migrations(sleep=sleeps.append, interval=2.0)
        self.assertEqual(sleeps, [2.0, 2.0])

    def test_returns_at_once_when_migrated(self) -> None:
        """With every migration applied, the wait does not sleep."""
        sleeps: list[float] = []
        wait_for_migrations(sleep=sleeps.append)
        self.assertEqual(sleeps, [])
