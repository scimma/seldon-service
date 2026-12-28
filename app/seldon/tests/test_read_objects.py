"""Tests for the object queries of the read module.

They build records by hand with the helpers of the ``alert_report`` tests and
check the plain dictionaries the queries return. These need the compose
``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

import re

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from seldon.models import LightCurvePoint, RubinObject
from seldon.read.objects import (
    forecast_grid,
    object_detail,
    object_light_curve,
    recent_objects,
)
from seldon.tests.test_alert_report import (
    CLASSES,
    FLUX,
    REFERENCE,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)

#: A flux series on a two-point grid in one band, at the nJy zero point.
FLUX_PAYLOAD = {
    "times": [61000.0, 61002.0],
    "bands": [["lsst", "g"], ["lsst", "g"]],
    "flux": [100.0, 200.0],
    "flux_err": [10.0, 20.0],
    "zero_point": 31.4,
}


class ObjectDetailTests(TestCase):
    """One object's light curve and labeled outcomes."""

    @classmethod
    def setUpTestData(cls) -> None:
        """An object with three detections and outcomes from two deployments.

        Deployment 1.0.0's flux head gives the first detection a product,
        refuses the second, and fails on the third; 2.0.0's flux head gives
        the first a product at a zero point of 26.4, five magnitudes below
        nJy, and its classification head gives the first class
        probabilities.
        """
        cls.obj = RubinObject.objects.create(dia_object_id=3003)
        first = make_detection(cls.obj, 31, at("2026-11-10 04:00:00"))
        second = make_detection(cls.obj, 32, at("2026-11-11 04:00:00"))
        third = make_detection(cls.obj, 33, at("2026-11-12 04:00:00"))
        received = at("2026-11-12 05:00:00")
        for detection in (first, second, third):
            make_delivery(detection, "fink", received, received)
        old = make_deployment("1.0.0")
        new = make_deployment("2.0.0")
        make_outcome(
            first, old, FLUX, "product", at("2026-11-10 05:00:00"), payload=FLUX_PAYLOAD
        )
        make_outcome(second, old, FLUX, "refusal", at("2026-11-11 05:00:00"))
        make_outcome(third, old, FLUX, "failure", at("2026-11-12 05:00:00"))
        make_outcome(
            first,
            new,
            FLUX,
            "product",
            at("2026-11-10 06:00:00"),
            payload={**FLUX_PAYLOAD, "zero_point": 26.4},
            caveats=("sparse_light_curve",),
        )
        make_outcome(first, new, CLASSES, "product", at("2026-11-10 06:00:01"))
        for band, mjd, flux in (("r", 61001.0, 50.0), ("g", 61003.0, 30.0)):
            LightCurvePoint.objects.create(
                dia_object_id=3003, observed_mjd=mjd, band=band, flux=flux, flux_err=3
            )
        LightCurvePoint.objects.create(
            dia_object_id=3003,
            dia_source_id=31,
            observed_mjd=61000.5,
            band="g",
            flux=20.0,
            flux_err=2.0,
        )
        LightCurvePoint.objects.create(
            dia_object_id=4004, observed_mjd=61000.0, band="g", flux=1.0, flux_err=1.0
        )

    def outcomes(self) -> list[dict]:
        """Flatten the object's outcome series.

        Returns:
            Every outcome of every series.
        """
        detail = object_detail(3003)
        return [
            outcome for series in detail["series"] for outcome in series["outcomes"]
        ]

    def test_product_refusal_and_failure_are_each_labeled(self) -> None:
        """1.0.0's flux head has a product, a refusal and a failure, each
        naming the package, its version and the head."""
        old = [o for o in self.outcomes() if o["package_version"] == "1.0.0"]

        self.assertEqual(
            [(o["dia_source_id"], o["kind"]) for o in old],
            [(31, "product"), (32, "refusal"), (33, "failure")],
        )
        for outcome in old:
            self.assertEqual(outcome["package_name"], REFERENCE)
            self.assertEqual(outcome["head"], FLUX)
            self.assertEqual(outcome["deployment"], f"{REFERENCE} 1.0.0")
        self.assertEqual(old[2]["reason"], "RuntimeError: boom")

    def test_two_deployments_give_two_labeled_series(self) -> None:
        """The flux head of each deployment is its own series, told apart by
        its deployment label; the classification head is a third."""
        series = object_detail(3003)["series"]

        self.assertEqual(
            [(s["deployment"], s["head"]) for s in series],
            [
                (f"{REFERENCE} 1.0.0", FLUX),
                (f"{REFERENCE} 2.0.0", CLASSES),
                (f"{REFERENCE} 2.0.0", FLUX),
            ],
        )
        flux_labels = {s["deployment"] for s in series if s["head"] == FLUX}
        self.assertEqual(len(flux_labels), 2)

    def test_refusal_has_code_and_message_and_no_flux_series(self) -> None:
        """The refused detection carries the refusal's code and message, and
        no flux series or class probabilities."""
        (refusal,) = [o for o in self.outcomes() if o["kind"] == "refusal"]

        self.assertEqual(refusal["dia_source_id"], 32)
        self.assertEqual(refusal["code"], "no_usable_observations")
        self.assertEqual(refusal["message"], "no usable observations")
        self.assertIsNone(refusal["flux_series"])
        self.assertIsNone(refusal["probabilities"])

    def test_stored_input_light_curves_are_not_loaded(self) -> None:
        """Each product keeps the light curve its package was given, which
        the object page never shows. Loading them for an object with a few
        hundred detections took the web container past its memory limit,
        so the detail must not select that column."""
        with CaptureQueriesContext(connection) as queries:
            object_detail(3003)

        loaded = [
            q["sql"] for q in queries if '"seldon_product"."light_curve"' in q["sql"]
        ]
        self.assertEqual(loaded, [])

    def test_flux_series_is_given_in_the_light_curve_unit(self) -> None:
        """A forecast at the nJy zero point is unchanged; one at 26.4 is five
        magnitudes fainter per unit, so its fluxes are 100 times larger in
        nJy. Each keeps its own zero point for reference."""
        products = {
            o["package_version"]: o
            for o in self.outcomes()
            if o["kind"] == "product" and o["head"] == FLUX
        }

        same = products["1.0.0"]["flux_series"]
        self.assertEqual(same["flux"], [100.0, 200.0])
        self.assertEqual(same["flux_err"], [10.0, 20.0])
        self.assertEqual(same["zero_point"], 31.4)
        self.assertEqual(same["payload_zero_point"], 31.4)
        scaled = products["2.0.0"]["flux_series"]
        self.assertEqual(scaled["times"], [61000.0, 61002.0])
        self.assertEqual(scaled["bands"], [["lsst", "g"], ["lsst", "g"]])
        for got, want in zip(scaled["flux"] + scaled["flux_err"], [1e4, 2e4, 1e3, 2e3]):
            self.assertAlmostEqual(got, want, places=6)
        self.assertEqual(scaled["payload_zero_point"], 26.4)
        (caveat,) = products["2.0.0"]["caveats"]
        self.assertEqual(caveat["code"], "sparse_light_curve")
        self.assertTrue(caveat["message"])

    def test_class_probabilities_are_returned(self) -> None:
        """The classification product carries its probabilities."""
        (classes,) = [o for o in self.outcomes() if o["head"] == CLASSES]

        self.assertEqual(classes["probabilities"], {"SNIa": 0.8, "SNII": 0.2})
        self.assertEqual(classes["predicted_class"], "SNIa")
        self.assertIsNone(classes["flux_series"])

    def test_probabilities_are_marked_uncalibrated_beside_the_map(self) -> None:
        """The mark is a member of the outcome, not a class; an outcome
        without probabilities has none."""
        for outcome in self.outcomes():
            with self.subTest(outcome=outcome["dia_source_id"], head=outcome["head"]):
                if outcome["head"] == CLASSES:
                    self.assertEqual(outcome["calibration"], "uncalibrated")
                    self.assertNotIn("calibration", outcome["probabilities"])
                else:
                    self.assertNotIn("calibration", outcome)

    def test_each_outcome_names_its_model_and_input(self) -> None:
        """Products, refusals and failures alike say which model release
        ran, on which detection's alert, and who delivered it."""
        for outcome in self.outcomes():
            with self.subTest(outcome=outcome["dia_source_id"], head=outcome["head"]):
                self.assertEqual(
                    outcome["model"],
                    {"name": REFERENCE, "version": outcome["package_version"]},
                )
                self.assertEqual(
                    outcome["input"],
                    {
                        "source": "alert_stream",
                        "detection_id": outcome["dia_source_id"],
                        "brokers": ["fink"],
                    },
                )

    def test_broker_scores_are_marked_and_name_their_broker(self) -> None:
        """The qualifying event carries the mark beside its scores; an
        object that has not qualified has no event."""
        self.assertIsNone(object_detail(3003)["qualifying_event"])
        self.obj.qualifying_detection = self.obj.detections.get(dia_source_id=31)
        self.obj.qualifying_broker = "lasair"
        self.obj.qualifying_sn_like_score = 1.0
        self.obj.save()
        self.obj.detections.filter(dia_source_id=31).update(
            qualification={
                "thresholds": {},
                "qualifying_event": {"broker": "lasair", "sn_like_score": 1.0},
            }
        )

        event = object_detail(3003)["qualifying_event"]
        on_outcomes = [
            o["qualifying_event"] for o in self.outcomes() if o["dia_source_id"] == 31
        ]

        self.assertEqual((event["broker"], event["sn_like_score"]), ("lasair", 1.0))
        self.assertEqual(event["calibration"], "uncalibrated")
        self.assertEqual(
            on_outcomes,
            [{"broker": "lasair", "sn_like_score": 1.0, "calibration": "uncalibrated"}]
            * 3,
        )

    def test_grid_of_the_newest_flux_forecast_survives_a_later_failure(
        self,
    ) -> None:
        """1.0.0's flux head failed on its newest detection, so the grid it
        sends is that of its newest flux forecast, the first detection's;
        the refusal and the failure have no flux forecast."""
        old = {
            o["dia_source_id"]: o
            for o in self.outcomes()
            if o["package_version"] == "1.0.0"
        }

        self.assertTrue(old[31]["has_flux_series"])
        self.assertEqual(old[31]["flux_series"]["flux"], [100.0, 200.0])
        for refused_or_failed in (old[32], old[33]):
            self.assertFalse(refused_or_failed["has_flux_series"])
            self.assertIsNone(refused_or_failed["flux_series"])

    def test_class_probabilities_head_has_no_flux_forecast(self) -> None:
        """A class-probabilities product has no flux forecast to send."""
        (classes,) = [o for o in self.outcomes() if o["head"] == CLASSES]

        self.assertFalse(classes["has_flux_series"])

    def test_one_forecast_grid_is_given_in_the_light_curve_unit(self) -> None:
        """2.0.0's forecast at a zero point of 26.4, read on its own, is
        converted to nJy like the object detail's."""
        found = forecast_grid(3003, 31, REFERENCE, "2.0.0", FLUX)

        self.assertEqual(found["deployment"], f"{REFERENCE} 2.0.0")
        (caveat,) = found["caveats"]
        self.assertEqual(caveat["code"], "sparse_light_curve")
        self.assertTrue(caveat["message"])
        for got, want in zip(found["flux_series"]["flux"], [1e4, 2e4]):
            self.assertAlmostEqual(got, want, places=6)
        self.assertEqual(found["flux_series"]["payload_zero_point"], 26.4)

    def test_one_forecast_grid_needs_a_flux_product(self) -> None:
        """A failure, class probabilities, and another object's detection
        have no grid."""
        self.assertIsNone(forecast_grid(3003, 33, REFERENCE, "1.0.0", FLUX))
        self.assertIsNone(forecast_grid(3003, 31, REFERENCE, "2.0.0", CLASSES))
        self.assertIsNone(forecast_grid(4004, 31, REFERENCE, "1.0.0", FLUX))

    def test_detail_includes_the_light_curve(self) -> None:
        """The detail carries the object's own light curve."""
        detail = object_detail(3003)

        self.assertEqual(detail["dia_object_id"], 3003)
        self.assertEqual(len(detail["light_curve"]["points"]), 3)

    def test_unknown_object_gives_none(self) -> None:
        """An object the service never received has no detail."""
        self.assertIsNone(object_detail(9999))


def flux_payload(first: float) -> dict:
    """Build a flux series whose first flux value tells forecasts apart.

    Args:
        first: The first flux value.

    Returns:
        A two-point flux series at the nJy zero point.
    """
    return {**FLUX_PAYLOAD, "flux": [first, first + 1.0]}


#: A key lookup on products' payload column.
PAYLOAD_LOOKUP = re.compile(r'"seldon_product"\."payload"\s*->')

#: The same lookup, only taken when the product holds class probabilities.
GUARDED_LOOKUP = re.compile(
    r'CASE WHEN \(?"seldon_product"\."output_kind" = [^)]*?\)? THEN '
    r'\(?"seldon_product"\."payload"\s*->'
)


def whole_payload_queries(queries: CaptureQueriesContext) -> list[str]:
    """Find the queries that select products' whole payload column.

    A key lookup on the payload also names the column, followed by the
    ``->`` operator, so it is not counted.

    Args:
        queries: The captured queries.

    Returns:
        The SQL of each query selecting the whole column.
    """
    return [
        q["sql"]
        for q in queries
        if re.search(r'"seldon_product"\."payload"(?!\s*->)', q["sql"])
    ]


class LeanObjectDetailTests(TestCase):
    """Only each deployment head's newest flux forecast carries its grid."""

    @classmethod
    def setUpTestData(cls) -> None:
        """An object with three detections and two deployments.

        1.0.0's flux head forecasts every detection, in order, and its
        classification head the first. 2.0.0's flux head forecasts the third
        detection first and the first detection a day later, so its newest
        forecast by observation is the third detection's although the first
        detection's was stored last. Object 8008 has only class
        probabilities.
        """
        obj = RubinObject.objects.create(dia_object_id=6006)
        detections = [
            make_detection(obj, 60 + day, at(f"2026-11-{10 + day} 04:00:00"))
            for day in range(3)
        ]
        old = make_deployment("1.0.0")
        new = make_deployment("2.0.0")
        cls.old_flux = [
            make_outcome(
                detection,
                old,
                FLUX,
                "product",
                at(f"2026-11-{10 + day} 05:00:00"),
                payload=flux_payload(100.0 * (day + 1)),
            )
            for day, detection in enumerate(detections)
        ]
        make_outcome(detections[0], old, CLASSES, "product", at("2026-11-10 05:00:01"))
        cls.new_third = make_outcome(
            detections[2],
            new,
            FLUX,
            "product",
            at("2026-11-12 06:00:00"),
            payload=flux_payload(7.0),
        )
        make_outcome(
            detections[0],
            new,
            FLUX,
            "product",
            at("2026-11-13 06:00:00"),
            payload=flux_payload(9.0),
        )
        classes_only = RubinObject.objects.create(dia_object_id=8008)
        make_outcome(
            make_detection(classes_only, 80, at("2026-11-10 04:00:00")),
            old,
            CLASSES,
            "product",
            at("2026-11-10 05:00:00"),
        )

    def series(self) -> dict[tuple[str, str], list[dict]]:
        """Index the object's outcomes by deployment version and head.

        Returns:
            Each series' outcomes, keyed by package version and head.
        """
        return {
            (s["package_version"], s["head"]): s["outcomes"]
            for s in object_detail(6006)["series"]
        }

    def test_only_the_newest_flux_forecast_carries_its_grid(self) -> None:
        """Every outcome is listed and every flux forecast is marked as one,
        but only the newest carries its grid."""
        outcomes = self.series()[("1.0.0", FLUX)]

        self.assertEqual([o["dia_source_id"] for o in outcomes], [60, 61, 62])
        self.assertEqual([o["has_flux_series"] for o in outcomes], [True] * 3)
        self.assertIsNone(outcomes[0]["flux_series"])
        self.assertIsNone(outcomes[1]["flux_series"])
        self.assertEqual(outcomes[2]["flux_series"]["flux"], [300.0, 301.0])

    def test_each_deployment_head_sends_its_own_newest_grid(self) -> None:
        """2.0.0's newest forecast by observation is the third detection's,
        though the first detection's was stored a day later."""
        outcomes = self.series()[("2.0.0", FLUX)]

        self.assertEqual([o["dia_source_id"] for o in outcomes], [60, 62])
        self.assertIsNone(outcomes[0]["flux_series"])
        self.assertEqual(outcomes[1]["flux_series"]["flux"], [7.0, 8.0])

    def test_class_probabilities_are_kept_without_a_grid(self) -> None:
        """The classification product still names its probabilities."""
        (classes,) = self.series()[("1.0.0", CLASSES)]

        self.assertFalse(classes["has_flux_series"])
        self.assertIsNone(classes["flux_series"])
        self.assertEqual(classes["probabilities"], {"SNIa": 0.8, "SNII": 0.2})
        self.assertEqual(classes["predicted_class"], "SNIa")

    def test_only_the_sent_grids_are_loaded(self) -> None:
        """Loading every stored grid made a long-lived object's page cost
        hundreds of MiB, so the whole payload is read once, for the grids
        sent, and probabilities are read only from class-probabilities
        products."""
        with CaptureQueriesContext(connection) as queries:
            object_detail(6006)

        (loaded,) = whole_payload_queries(queries)
        (ids,) = re.findall(r"IN \(([^)]*)\)", loaded)
        sent = {self.old_flux[2].product.pk, self.new_third.product.pk}
        self.assertEqual({int(i) for i in ids.split(",")}, sent)
        lookups = [q["sql"] for q in queries if PAYLOAD_LOOKUP.search(q["sql"])]
        self.assertTrue(lookups)
        for sql in lookups:
            self.assertEqual(
                len(GUARDED_LOOKUP.findall(sql)), len(PAYLOAD_LOOKUP.findall(sql)), sql
            )

    def test_no_grid_is_loaded_for_an_object_without_flux_forecasts(self) -> None:
        """An object with only class probabilities reads no whole payload."""
        with CaptureQueriesContext(connection) as queries:
            detail = object_detail(8008)

        self.assertEqual(whole_payload_queries(queries), [])
        (series,) = detail["series"]
        self.assertEqual(series["outcomes"][0]["predicted_class"], "SNIa")


class ObjectLightCurveTests(TestCase):
    """An object's stored measurements."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Three points of one object in two bands, and one of another."""
        for band, mjd, flux in (("r", 61001.0, 50.0), ("g", 61003.0, 30.0)):
            LightCurvePoint.objects.create(
                dia_object_id=5005, observed_mjd=mjd, band=band, flux=flux, flux_err=3
            )
        LightCurvePoint.objects.create(
            dia_object_id=5005,
            dia_source_id=51,
            observed_mjd=61000.5,
            band="g",
            flux=20.0,
            flux_err=2.0,
        )
        LightCurvePoint.objects.create(
            dia_object_id=6006, observed_mjd=61000.0, band="g", flux=1.0, flux_err=1.0
        )

    def test_points_by_band_then_time_in_njy(self) -> None:
        """Only the object's points, by band then observation time, with the
        flux unit and zero point stated."""
        curve = object_light_curve(5005)

        self.assertEqual(curve["dia_object_id"], 5005)
        self.assertEqual(curve["flux_unit"], "nJy")
        self.assertEqual(curve["zero_point"], 31.4)
        self.assertEqual(
            [(p["band"], p["observed_mjd"], p["flux"]) for p in curve["points"]],
            [("g", 61000.5, 20.0), ("g", 61003.0, 30.0), ("r", 61001.0, 50.0)],
        )
        first = curve["points"][0]
        self.assertEqual(first["dia_source_id"], 51)
        self.assertEqual(first["flux_err"], 2.0)
        self.assertTrue(first["observed_utc"].startswith("2025-11-21T"))

    def test_object_without_points_has_an_empty_curve(self) -> None:
        """An object with no stored measurement has no points."""
        self.assertEqual(object_light_curve(7007)["points"], [])


class RecentObjectsTests(TestCase):
    """Objects with a settled outcome in a range of nights."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Four objects with outcomes stored at different times.

        Object 11 has a product on the night of 12 November and a refusal on
        10 November; object 12 a failure on 11 November; object 13 a
        product on 5 November only; object 14 a product stored at 11:59 UTC
        on 10 November, which is still the night of 9 November.
        """
        deployment = make_deployment("1.0.0")
        stored = {
            11: [
                ("product", "2026-11-12 03:00:00"),
                ("refusal", "2026-11-10 13:00:00"),
            ],
            12: [("failure", "2026-11-11 20:00:00")],
            13: [("product", "2026-11-05 03:00:00")],
            14: [("product", "2026-11-10 11:59:00")],
        }
        source = 100
        for dia_object_id, outcomes in stored.items():
            obj = RubinObject.objects.create(dia_object_id=dia_object_id)
            for kind, when in outcomes:
                source += 1
                detection = make_detection(obj, source, at("2026-11-04 04:00:00"))
                make_outcome(detection, deployment, CLASSES, kind, at(when))
        due = make_detection(
            RubinObject.objects.create(dia_object_id=15), 999, at("2026-11-11 04:00:00")
        )
        make_outcome(due, deployment, CLASSES, "due")

    def recent(self, **kwargs: int) -> dict:
        """Ask for objects with an outcome on the nights of 10 to 12 November.

        Args:
            **kwargs: Paging options.

        Returns:
            The query's result.
        """
        return recent_objects(
            from_night=at("2026-11-10 00:00:00").date(),
            to_night=at("2026-11-12 00:00:00").date(),
            **kwargs,
        )

    def test_newest_outcome_first_and_older_objects_left_out(self) -> None:
        """Objects 11 and 12 are listed, newest outcome first; 13's only
        outcome is older, 14's falls on the night of 9 November, and 15 has
        no settled outcome."""
        result = self.recent()

        self.assertEqual(result["total"], 2)
        self.assertEqual([o["dia_object_id"] for o in result["objects"]], [11, 12])
        first = result["objects"][0]
        self.assertEqual(first["latest_outcome_at"], "2026-11-12T03:00:00+00:00")
        self.assertEqual(first["latest_outcome_night"], "2026-11-11")
        self.assertEqual(first["products"], 1)
        self.assertEqual(first["refusals"], 1)
        self.assertEqual(first["failures"], 0)
        self.assertEqual(result["objects"][1]["failures"], 1)

    def test_limit_and_offset_page_through_the_total(self) -> None:
        """One per page: the second page holds object 12, and the total
        still counts both."""
        result = self.recent(limit=1, offset=1)

        self.assertEqual(result["total"], 2)
        self.assertEqual(result["limit"], 1)
        self.assertEqual(result["offset"], 1)
        self.assertEqual([o["dia_object_id"] for o in result["objects"]], [12])

    def test_night_before_includes_the_late_morning_outcome(self) -> None:
        """The night of 9 November holds object 14's product stored at 11:59
        UTC on 10 November."""
        night = at("2026-11-09 00:00:00").date()
        result = recent_objects(from_night=night, to_night=night)

        self.assertEqual([o["dia_object_id"] for o in result["objects"]], [14])
