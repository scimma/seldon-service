"""Tests for keeping the stored forecast comparison in step with the data.

They store forecasts and measurements with the comparison tests' helpers,
which write rows directly as intake and forecasting would, then refresh and
read the stored rows back. Times are MJD TAI; MJD 61000 falls on the night
of 20 November 2025. These need the compose ``db`` service; run them with
``run/seldonctl slim_dev test``.
"""

from datetime import UTC, datetime, timedelta
from unittest import mock

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from seldon.comparison import refresh
from seldon.comparison.refresh import (
    REFRESH_LOCK_KEY,
    refresh_all,
    refresh_comparison,
)
from seldon.intake.engine import process_delivery, sweep_pending
from seldon.models import (
    ComparisonCount,
    ComparisonFingerprint,
    ComparisonPair,
    ComparisonRow,
    ComparisonState,
    Detection,
    LightCurvePoint,
    ModelDeployment,
    Product,
)
from seldon.read.comparison import stored_comparison
from seldon.tests.test_alert_report import FLUX, at, make_deployment, make_outcome
from seldon.tests.test_intake_engine import (
    ABOVE,
    OBJECT_ID,
    RECEIVED,
    THRESHOLDS,
    delivery,
    source_id,
)
from seldon.tests.test_read_comparison import (
    forecast_same_detection,
    make_forecast,
    observe,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def residuals(dia_object_id: int) -> list[tuple[int, float]]:
    """The stored rows of one object, as forecast detection and residual.

    Args:
        dia_object_id: The object.

    Returns:
        Each row's forecast ``diaSourceId`` and rounded residual, in
        observation order.
    """
    return [
        (row.forecast_dia_source_id, round(row.residual, 9))
        for row in ComparisonRow.objects.filter(dia_object_id=dia_object_id).order_by(
            "observed_mjd"
        )
    ]


def counted() -> int:
    """How many rows the per-night counts add up to.

    Returns:
        The sum of every stored count.
    """
    return sum(ComparisonCount.objects.values_list("count", flat=True))


class RefreshTests(TestCase):
    """Which objects a refresh recomputes, and what it stores."""

    def setUp(self) -> None:
        """One deployment, and an object with a forecast and one later
        measurement 1 sigma above it."""
        self.deployment = make_deployment("1.0.0")
        make_forecast(
            1, 11, self.deployment, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        observe(1, 61003.0, 110.0)

    def test_newer_forecast_takes_over_the_measurement(self) -> None:
        """After a refresh the measurement is compared with forecast 11; a
        newer forecast ending at 61002 (110 nJy) takes it over on the next
        refresh."""
        refresh_all(NOW)
        self.assertEqual(residuals(1), [(11, 1.0)])

        make_forecast(
            1, 12, self.deployment, 61002.0, [61002.0, 61010.0], [110.0] * 2, [10.0] * 2
        )
        refresh_all(NOW)

        self.assertEqual(residuals(1), [(12, 0.0)])
        self.assertEqual(counted(), 1)

    def test_packet_end_is_its_latest_point_whatever_the_order(self) -> None:
        """Forecast 12's packet lists its last point, 61004, first. The
        measurement at 61003 is not after it, so it stays with forecast 11."""
        make_forecast(
            1, 12, self.deployment, 61002.0, [61002.0, 61010.0], [110.0] * 2, [10.0] * 2
        )
        Product.objects.filter(claim__detection__dia_source_id=12).update(
            light_curve={"points": [{"time": 61004.0}, {"band": "g"}, {"time": 61002}]}
        )

        refresh_all(NOW)

        self.assertEqual(residuals(1), [(11, 1.0)])

    def test_packet_without_points_ends_at_its_detection(self) -> None:
        """Forecast 11's packet lists no points, in each form one can be
        stored in; it then ends at its detection, 61000, and the measurement
        at 61003 is still compared with it."""
        for packet in ({}, {"points": []}, {"points": None}):
            with self.subTest(packet=packet):
                ComparisonFingerprint.objects.all().delete()
                Product.objects.update(light_curve=packet)
                refresh_all(NOW)
                self.assertEqual(residuals(1), [(11, 1.0)])

    def test_refresh_never_fetches_a_stored_packet(self) -> None:
        """An object can have a thousand forecasts with over a thousand
        points each; fetching their packets together ran the consumer out of
        memory. The database reads the packets and returns only a time."""
        with CaptureQueriesContext(connection) as queries:
            refresh_all(NOW)

        column = '"seldon_product"."light_curve"'
        reading = [q["sql"] for q in queries if column in q["sql"]]
        self.assertEqual(len(reading), 1)
        self.assertNotIn(column, reading[0].replace(f"jsonb_path_query({column}", ""))

    def test_deleted_measurement_loses_its_row_and_count(self) -> None:
        """Deleting a compared point and refreshing removes its row and its
        histogram count, because the object's point count changed."""
        refresh_all(NOW)
        LightCurvePoint.objects.filter(dia_object_id=1).delete()

        refresh_all(NOW)

        self.assertEqual(residuals(1), [])
        self.assertEqual(counted(), 0)

    def test_state_is_building_until_a_refresh_drains_everything(self) -> None:
        """Before any refresh the comparison is not complete; after one that
        computes every object it is, with the refresh time as last update."""
        self.assertTrue(stored_comparison(None, None, 10, 0)["building"])

        result = refresh_all(NOW)

        self.assertTrue(result.complete)
        state = ComparisonState.objects.get()
        self.assertTrue(state.complete)
        self.assertEqual(state.updated_at, NOW)

    def test_refresh_without_changes_recomputes_nothing(self) -> None:
        """A second refresh with no new data recomputes no object."""
        refresh_all(NOW)

        self.assertEqual(refresh_all(NOW).refreshed, 0)

    def test_new_point_recomputes_only_its_object(self) -> None:
        """A new measurement of object 1 recomputes object 1 and not object
        2."""
        make_forecast(
            2, 21, self.deployment, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        refresh_all(NOW)
        observe(1, 61004.0, 120.0)

        result = refresh_all(NOW)

        self.assertEqual(result.refreshed, 1)
        self.assertEqual(residuals(1), [(11, 1.0), (11, 2.0)])

    def test_earlier_point_added_as_another_is_deleted_is_noticed(self) -> None:
        """A point observed before the object's newest, added in the same
        interval as another point is deleted, keeps the point count the same
        and the newest observation unchanged, yet is still compared."""
        observe(1, 61005.0, 130.0)
        refresh_all(NOW)
        LightCurvePoint.objects.filter(dia_object_id=1, observed_mjd=61003.0).delete()
        observe(1, 61001.0, 90.0)

        refresh_all(NOW)

        self.assertEqual(residuals(1), [(11, -1.0), (11, 3.0)])

    def test_time_cap_leaves_objects_for_the_next_refresh(self) -> None:
        """With no time to spare a refresh computes nothing and leaves the
        comparison building; the next one finishes it."""
        result = refresh_comparison(NOW, timedelta(0))

        self.assertEqual((result.refreshed, result.pending), (0, 1))
        self.assertFalse(ComparisonState.objects.get().complete)
        self.assertEqual(residuals(1), [])

        refresh_all(NOW)
        self.assertEqual(residuals(1), [(11, 1.0)])

    def test_new_rules_version_rebuilds_the_comparison(self) -> None:
        """When the rules version changes the stored comparison is cleared,
        reads as building, and is rebuilt by the next refresh."""
        refresh_all(NOW)

        newer = refresh.RULES_VERSION + 1
        with mock.patch.object(refresh, "RULES_VERSION", newer):
            result = refresh_comparison(NOW, timedelta(0))
            self.assertEqual(ComparisonState.objects.get().rules_version, newer)
            self.assertFalse(ComparisonState.objects.get().complete)
            self.assertEqual((ComparisonRow.objects.count(), counted()), (0, 0))
            self.assertEqual(result.pending, 1)

            refresh_all(NOW)

        self.assertEqual(residuals(1), [(11, 1.0)])

    def test_object_that_fails_is_skipped_and_others_still_refresh(self) -> None:
        """An object whose payload cannot be read is logged and left; the
        other object is refreshed and the comparison still completes."""
        make_forecast(
            2, 21, self.deployment, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        observe(2, 61003.0, 120.0)
        Product.objects.filter(claim__detection__dia_source_id=11).update(
            payload={"broken": True}
        )

        with self.assertLogs("seldon.comparison.refresh", "ERROR"):
            result = refresh_all(NOW)

        self.assertEqual((result.refreshed, result.failed), (1, 1))
        self.assertTrue(result.complete)
        self.assertEqual(residuals(2), [(21, 2.0)])
        self.assertEqual(residuals(1), [])


def declaring_flux(version: str) -> ModelDeployment:
    """Register a deployment that declares a flux head but has no forecasts.

    Args:
        version: Its package version.

    Returns:
        The deployment.
    """
    return ModelDeployment.objects.create(
        package_name="seldon-modular-model",
        package_version=version,
        contract_version="1.1",
        artifact_digest=f"sha256:modular-{version}",
        declaration={
            "heads": [{"name": "flux_forecast", "output_kind": "flux_series"}]
        },
    )


class ComparedDeploymentTests(TestCase):
    """Which deployments are compared, and their shared measurements."""

    def setUp(self) -> None:
        """An older and a newer deployment forecast detection 11 of object 1
        (100 nJy +/- 4 and 97 nJy +/- 1), with one measurement at 104 nJy."""
        self.older = make_deployment("1.0.0")
        self.newer = make_deployment("2.0.0", name="seldon-modular-model")
        make_forecast(
            1, 11, self.older, 61000.0, [61000.0, 61010.0], [100.0] * 2, [4.0] * 2
        )
        forecast_same_detection(11, self.newer, 97.0, 1.0)
        observe(1, 61003.0, 104.0)

    def test_shared_measurement_is_stored_as_rows_a_pair_and_counts(self) -> None:
        """Both rows are shared, one pair holds both absolute errors, and each
        deployment's count is kept separately as shared."""
        refresh_all(NOW)

        self.assertEqual(
            sorted(
                ComparisonRow.objects.values_list(
                    "deployment_id", "shared", "abs_error"
                )
            ),
            [(self.older.pk, True, 4.0), (self.newer.pk, True, 7.0)],
        )
        (pair,) = ComparisonPair.objects.all()
        self.assertEqual(
            (pair.older_deployment_id, pair.newer_deployment_id),
            (self.older.pk, self.newer.pk),
        )
        self.assertEqual((pair.older_abs_error, pair.newer_abs_error), (4.0, 7.0))
        self.assertEqual(
            sorted(
                ComparisonCount.objects.values_list("deployment_id", "shared", "count")
            ),
            [(self.older.pk, True, 1), (self.newer.pk, True, 1)],
        )
        self.assertEqual(
            ComparisonState.objects.get().compared, [self.older.pk, self.newer.pk]
        )

    def test_retired_deployment_is_not_compared(self) -> None:
        """Retiring the newer deployment rebuilds the comparison without it:
        the older one's row is no longer shared and the pair is gone."""
        refresh_all(NOW)
        ModelDeployment.objects.filter(pk=self.newer.pk).update(
            retired_at=at("2026-11-20 00:00:00")
        )

        result = refresh_comparison(NOW, timedelta(0))
        self.assertFalse(ComparisonState.objects.get().complete)
        self.assertEqual(result.pending, 1)
        refresh_all(NOW)

        self.assertEqual(
            list(ComparisonRow.objects.values_list("deployment_id", "shared")),
            [(self.older.pk, False)],
        )
        self.assertEqual(ComparisonPair.objects.count(), 0)
        self.assertEqual(ComparisonState.objects.get().compared, [self.older.pk])

    def test_unchanged_compared_set_does_not_rebuild(self) -> None:
        """A second refresh with the same deployments recomputes nothing."""
        refresh_all(NOW)

        result = refresh_all(NOW)

        self.assertEqual(result.refreshed, 0)
        self.assertTrue(ComparisonState.objects.get().complete)

    def test_deployment_declaring_a_flux_head_is_compared_from_registration(
        self,
    ) -> None:
        """With only the older deployment live, a newly registered deployment
        that declares a flux head but has no forecasts yet joins the compared
        set and starts a rebuild; it is the newer of the two."""
        ModelDeployment.objects.filter(pk=self.newer.pk).update(
            retired_at=at("2026-11-20 00:00:00")
        )
        refresh_all(NOW)
        modular = declaring_flux("1.1.0")

        refresh_comparison(NOW, timedelta(0))

        self.assertEqual(
            ComparisonState.objects.get().compared, [self.older.pk, modular.pk]
        )
        self.assertFalse(ComparisonState.objects.get().complete)

    def test_recomputing_an_object_replaces_its_pairs(self) -> None:
        """A later measurement makes the object recompute: its pairs are
        replaced, not added to. A newer forecast from the older deployment
        alone then takes over that later measurement, which leaves the
        shared set with its pair and its shared counts."""
        refresh_all(NOW)
        observe(1, 61004.0, 100.0)

        refresh_all(NOW)
        self.assertEqual(ComparisonPair.objects.count(), 2)

        make_forecast(
            1, 12, self.older, 61003.5, [61003.5, 61010.0], [100.0] * 2, [4.0] * 2
        )
        refresh_all(NOW)

        self.assertEqual(ComparisonPair.objects.count(), 1)
        self.assertEqual(
            sorted(
                ComparisonCount.objects.values_list("deployment_id", "shared", "count")
            ),
            [
                (self.older.pk, False, 1),
                (self.older.pk, True, 1),
                (self.newer.pk, False, 1),
                (self.newer.pk, True, 1),
            ],
        )
        self.assertEqual(counted(), ComparisonRow.objects.count())

    def test_with_three_live_the_two_latest_are_compared(self) -> None:
        """A third live flux deployment pushes out the earliest, with a
        warning."""
        latest = declaring_flux("1.1.0")

        with self.assertLogs("seldon.comparison.refresh", "WARNING"):
            refresh_all(NOW)

        self.assertEqual(
            ComparisonState.objects.get().compared, [self.newer.pk, latest.pk]
        )
        self.assertEqual(
            list(ComparisonRow.objects.values_list("deployment_id", "shared")),
            [(self.newer.pk, False)],
        )


class SweepInvariantTests(TestCase):
    """The pending sweep never removes a compared measurement."""

    def test_sweep_of_a_discarded_early_detection_leaves_rows_unchanged(
        self,
    ) -> None:
        """Fink qualifies night 1 and Babamul delivers night 0, which the
        sweep later discards with its point. Night 1's forecast compares the
        measurement Fink delivers on night 2; its stored row is the same after
        the sweep and a refresh."""
        process_delivery(delivery(1, "fink", ABOVE), THRESHOLDS)
        process_delivery(delivery(0, "babamul", previous=()), THRESHOLDS)
        forecast = Detection.objects.get(dia_source_id=source_id(1))
        start = forecast.observed_mjd
        claim = make_outcome(
            forecast,
            make_deployment("1.0.0"),
            FLUX,
            "product",
            NOW,
            payload={
                "times": [start, start + 10],
                "bands": [["lsst", "r"]] * 2,
                "flux": [100.0, 100.0],
                "flux_err": [10.0, 10.0],
                "zero_point": 31.4,
            },
        )
        Product.objects.filter(claim=claim).update(
            light_curve={"points": [{"band": "r", "time": start}]}
        )
        process_delivery(delivery(2, "fink", ABOVE), THRESHOLDS)
        refresh_all(NOW)
        before = residuals(OBJECT_ID)

        swept = sweep_pending(RECEIVED + timedelta(days=7))
        refresh_all(NOW)

        self.assertEqual(swept.discarded, 1)
        self.assertEqual([forecast for forecast, _ in before], [source_id(1)])
        self.assertEqual(residuals(OBJECT_ID), before)


class RefreshLockTests(TransactionTestCase):
    """One refresher at a time."""

    def test_refresh_while_another_holds_the_lock_does_nothing(self) -> None:
        """With the refresh lock held on another connection, a refresh
        reports skipped and stores nothing."""
        deployment = make_deployment("1.0.0")
        make_forecast(
            1, 11, deployment, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        observe(1, 61003.0, 110.0)
        other = connections.create_connection("default")
        try:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(%s)", [REFRESH_LOCK_KEY])

            result = refresh_all(NOW)

            self.assertTrue(result.skipped)
            self.assertFalse(ComparisonRow.objects.exists())
        finally:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [REFRESH_LOCK_KEY])
            other.close()
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [REFRESH_LOCK_KEY])
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute("SELECT pg_advisory_unlock(%s)", [REFRESH_LOCK_KEY])


class RefreshTimeCapTests(TestCase):
    """The time cap counts object work, not the scan for changed objects."""

    def test_slow_scan_still_leaves_time_for_objects(self) -> None:
        """When finding changed objects alone takes longer than the cap, the
        refresh warns and still computes objects within the cap."""
        deployment = make_deployment("1.0.0")
        make_forecast(
            1, 11, deployment, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        observe(1, 61003.0, 110.0)
        ticks = iter([0.0] + [20.0] * 10)

        with self.assertLogs("seldon.comparison.refresh", "WARNING") as logs:
            result = refresh_comparison(
                NOW, timedelta(seconds=10), monotonic=lambda: next(ticks)
            )

        self.assertEqual((result.refreshed, result.pending), (1, 0))
        self.assertTrue(any("over the" in line for line in logs.output))
