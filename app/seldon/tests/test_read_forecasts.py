"""Tests for the lookup of several objects and its forecast summaries.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import datetime, timedelta
from typing import Any

from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from seldon.config.api import ApiSettings
from seldon.models import (
    Detection,
    HeadRevision,
    LightCurvePoint,
    ModelDeployment,
    RubinObject,
)
from seldon.read import MJD_EPOCH, parse_whole
from seldon.read.forecasts import object_forecasts, summarize_band
from seldon.tests.test_alert_report import (
    CLASSES,
    EPOCH,
    FLUX,
    REFERENCE,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)

STORED = at("2026-11-13 05:00:00")


def flux_payload(**bands: list[float]) -> dict[str, Any]:
    """Build a flux product on a daily grid from MJD 61000, in nJy.

    Args:
        **bands: LSST band to its flux on successive days.

    Returns:
        The payload.
    """
    rows = [
        (61000.0 + day, ["lsst", band], flux)
        for band, fluxes in bands.items()
        for day, flux in enumerate(fluxes)
    ]
    return {
        "times": [row[0] for row in rows],
        "bands": [row[1] for row in rows],
        "flux": [row[2] for row in rows],
        "flux_err": [1.0 for _ in rows],
        "zero_point": 31.4,
    }


def lookup(*identifiers: Any) -> list[dict[str, Any]]:
    """Look objects up as the API does.

    Args:
        *identifiers: The inputs.

    Returns:
        Their entries.
    """
    return object_forecasts([str(i) for i in identifiers], "dia_object_ids")


class SummarizeBandTests(SimpleTestCase):
    """Where a band's forecast is brightest."""

    def summary(self, *fluxes: float) -> tuple[Any, Any]:
        """Summarize fluxes on successive days from MJD 61000.

        Args:
            *fluxes: The fluxes in nJy.

        Returns:
            The peak and the edge.
        """
        found = summarize_band([(61000.0 + i, f) for i, f in enumerate(fluxes)])
        return found["peak"], found["edge"]

    def test_peak_inside_the_window(self) -> None:
        """A maximum on the second of three days is a peak; 3631e9 nJy is
        magnitude 0, so 3631 nJy is 22.5."""
        peak, edge = self.summary(100.0, 3631.0, 50.0)

        self.assertIsNone(edge)
        self.assertEqual((peak["mjd"], peak["flux"]), (61001.0, 3631.0))
        self.assertAlmostEqual(peak["ab_magnitude"], 22.5, places=3)
        self.assertEqual(
            datetime.fromisoformat(peak["utc"]),
            MJD_EPOCH + timedelta(days=61001) - timedelta(seconds=37),
        )

    def test_declining_and_rising_bands_have_no_peak(self) -> None:
        """The brightest end is reported as an edge instead."""
        peak, edge = self.summary(30.0, 20.0, 10.0)
        self.assertIsNone(peak)
        self.assertEqual((edge["at"], edge["mjd"], edge["flux"]), ("start", 61000, 30))
        peak, edge = self.summary(10.0, 20.0, 30.0)
        self.assertIsNone(peak)
        self.assertEqual((edge["at"], edge["mjd"], edge["flux"]), ("end", 61002, 30))

    def test_flat_maximum_reaching_an_edge_is_an_edge(self) -> None:
        """A plateau that touches either end has no time of maximum."""
        self.assertEqual(self.summary(30.0, 30.0, 10.0)[1]["at"], "start")
        self.assertEqual(self.summary(10.0, 30.0, 30.0)[1]["at"], "end")

    def test_flux_that_is_not_positive_has_no_magnitude(self) -> None:
        """Forecast fluxes can be negative; a logarithm of them cannot."""
        self.assertIsNone(self.summary(-5.0, -9.0)[1]["ab_magnitude"])


class IdentifierTests(SimpleTestCase):
    """What counts as an identifier."""

    def test_only_decimal_digits_within_64_bits(self) -> None:
        """Signs, spaces, other digits and overlong numbers are refused."""
        self.assertEqual(parse_whole("170019696011640884"), 170019696011640884)
        for text in ("", "-5", " 5", "1e5", "\u0665", str(2**63), "9" * 5000):
            with self.subTest(text=text[:20]):
                self.assertIsNone(parse_whole(text))


class ObjectForecastsTests(TestCase):
    """Entries for objects in each state, with one live deployment."""

    @classmethod
    def setUpTestData(cls) -> None:
        """A live deployment, 2.0.0, and a retired one, 1.0.0."""
        cls.live = make_deployment("2.0.0")
        cls.retired = make_deployment("1.0.0", retired=True)

    def make_object(self, number: int, qualified: bool = True) -> Detection:
        """Store an object with one owed detection from Fink.

        Args:
            number: The ``diaObjectId``; its detection is ten times it.
            qualified: Whether that detection qualified it.

        Returns:
            The detection.
        """
        obj = RubinObject.objects.create(dia_object_id=number)
        detection = make_detection(
            obj,
            number * 10,
            at("2026-11-12 04:00:00"),
            state=Detection.State.OWED if qualified else Detection.State.PENDING,
        )
        make_delivery(detection, "fink", STORED, STORED)
        if qualified:
            obj.qualifying_detection = detection
            obj.qualifying_broker = "fink"
            obj.qualifying_sn_like_score = 0.9
            obj.save()
        else:
            Detection.objects.filter(pk=detection.pk).update(owed_at=None)
        return detection

    def outcome(
        self,
        detection: Detection,
        kind: str,
        head: str = CLASSES,
        deployment: ModelDeployment | None = None,
        **kwargs: Any,
    ) -> None:
        """Store an outcome, by default from the live class head.

        Args:
            detection: The detection.
            kind: ``product``, ``refusal``, ``failure`` or ``due``.
            head: The head.
            deployment: The deployment.
            **kwargs: Passed to ``make_outcome``.
        """
        make_outcome(detection, deployment or self.live, head, kind, STORED, **kwargs)

    def test_five_kinds_of_object_give_five_statuses_in_order(self) -> None:
        """Forecast, waiting, not qualified, refused and unknown objects,
        and an input that is no identifier, each get their own entry."""
        self.outcome(self.make_object(1), "product")
        self.outcome(self.make_object(2), "due")
        self.make_object(3, qualified=False)
        self.outcome(self.make_object(4), "refusal")

        entries = lookup(1, 2, 3, 4, 5, "x")

        self.assertEqual(
            [entry["status"] for entry in entries],
            [
                "forecast",
                "awaiting_forecast",
                "not_qualified",
                "no_forecast",
                "no_record",
                "invalid",
            ],
        )
        self.assertEqual([entry["index"] for entry in entries], list(range(6)))
        self.assertEqual(entries[5]["error"]["param"], "dia_object_ids[5]")
        self.assertIs(entries[5]["error"]["retryable"], False)
        self.assertIn("unless a later detection", entries[2]["message"])
        self.assertIn("7-day hold", entries[4]["message"])
        for entry in entries:
            self.assertIsInstance(entry["caveats"], list)

    def test_same_object_twice_gives_two_entries(self) -> None:
        """Every input is answered, repeats included."""
        self.outcome(self.make_object(1), "product")

        first, second = lookup(1, 1)

        self.assertEqual((first.pop("index"), second.pop("index")), (0, 1))
        self.assertEqual(first, second)

    def test_owed_detection_no_worker_has_claimed_is_awaited(self) -> None:
        """Before a worker claims it, a detection owed under an enabled head
        counts as waiting; once its light curve is released it never will
        be claimed, so no forecast is coming."""
        detection = self.make_object(1)
        HeadRevision.objects.create(
            deployment=self.live, head=CLASSES, enabled=True, effective_at=EPOCH
        )
        self.assertEqual(lookup(1)[0]["status"], "awaiting_forecast")

        Detection.objects.filter(pk=detection.pk).update(light_curve_released_at=STORED)
        (entry,) = lookup(1)
        self.assertEqual(entry["status"], "no_forecast")
        self.assertIn("No model was run for it", entry["message"])

    def test_head_disabled_when_owed_is_not_awaited(self) -> None:
        """A head enabled only after the detection became owed does not
        cover it."""
        self.make_object(1)
        HeadRevision.objects.create(
            deployment=self.live,
            head=CLASSES,
            enabled=True,
            effective_at=at("2026-11-20 00:00:00"),
        )

        self.assertEqual(lookup(1)[0]["status"], "no_forecast")

    def test_class_probabilities_name_their_model_and_input(self) -> None:
        """The part says which release ran on which detection, and marks the
        probabilities."""
        self.outcome(self.make_object(1), "product", caveats=("sparse_light_curve",))

        (entry,) = lookup(1)

        (part,) = entry["classifications"]
        self.assertEqual(part["model"], {"name": REFERENCE, "version": "2.0.0"})
        self.assertEqual(
            part["input"],
            {"source": "alert_stream", "detection_id": 10, "brokers": ["fink"]},
        )
        self.assertEqual(part["probabilities"], {"SNIa": 0.8, "SNII": 0.2})
        self.assertEqual(part["predicted_class"], "SNIa")
        self.assertEqual(part["calibration"], "uncalibrated")
        self.assertTrue(part["caveats"][0]["message"])
        self.assertIs(part["retired"], False)
        self.assertEqual(entry["qualifying_event"]["calibration"], "uncalibrated")

    @override_settings(
        API_LIMITS=ApiSettings(public_base_url="https://seldon.example.org")
    )
    def test_flux_forecast_is_summarized_per_band(self) -> None:
        """r peaks inside the window and has been observed; g only declines
        and has not. The whole curve is linked."""
        self.outcome(
            self.make_object(1),
            "product",
            FLUX,
            payload=flux_payload(r=[10.0, 50.0, 20.0], g=[30.0, 20.0, 10.0]),
        )
        LightCurvePoint.objects.create(
            dia_object_id=1, observed_mjd=61000.0, band="r", flux=9.0, flux_err=1.0
        )

        (entry,) = lookup(1)

        (part,) = entry["flux_forecasts"]
        r, g = part["bands"]
        self.assertEqual((r["band"], r["observed"], r["edge"]), ("r", True, None))
        self.assertEqual((r["peak"]["mjd"], r["peak"]["flux"]), (61001.0, 50.0))
        self.assertEqual((g["band"], g["observed"], g["peak"]), ("g", False, None))
        self.assertEqual((g["edge"]["at"], g["edge"]["flux"]), ("start", 30.0))
        self.assertLess(g["window_start_utc"], g["window_end_utc"])
        self.assertEqual(
            part["full_curve"],
            "https://seldon.example.org/api/v0/objects/1/forecasts/10"
            f"?package_name={REFERENCE}&package_version=2.0.0&head={FLUX}",
        )
        self.assertEqual(entry["links"]["page"], "https://seldon.example.org/objects/1")

    def test_newer_refusal_appears_beside_an_older_product(self) -> None:
        """The older product stays; a refusal older than a product does
        not appear."""
        first = self.make_object(1)
        second = make_detection(first.rubin_object, 11, at("2026-11-13 04:00:00"))
        self.outcome(first, "product")
        self.outcome(second, "refusal")
        self.outcome(first, "failure", FLUX)
        self.outcome(second, "product", FLUX, payload=flux_payload(r=[1.0, 2.0]))

        (entry,) = lookup(1)

        self.assertEqual(entry["status"], "forecast")
        self.assertEqual(entry["classifications"][0]["input"]["detection_id"], 10)
        (refusal,) = entry["unsuccessful"]
        self.assertEqual((refusal["kind"], refusal["head"]), ("refusal", CLASSES))
        self.assertEqual(refusal["input"]["detection_id"], 11)
        self.assertEqual(refusal["code"], "no_usable_observations")

    def test_latest_detection_wins_over_latest_stored(self) -> None:
        """An earlier detection forecast again later does not replace the
        later detection's scores."""
        first = self.make_object(1)
        second = make_detection(first.rubin_object, 11, at("2026-11-13 04:00:00"))
        self.outcome(second, "product")
        self.outcome(first, "product")

        (entry,) = lookup(1)

        self.assertEqual(entry["classifications"][0]["input"]["detection_id"], 11)

    def test_retired_release_answers_only_when_no_live_one_has(self) -> None:
        """Object 1 has only a retired product, which is shown and marked.
        Object 2 also has a live refusal, so the retired product is not
        shown and there is no forecast."""
        for number in (1, 2):
            detection = self.make_object(number)
            self.outcome(detection, "product", deployment=self.retired)
            if number == 2:
                self.outcome(detection, "refusal")

        only_retired, live_refusal = lookup(1, 2)

        self.assertEqual(only_retired["status"], "forecast")
        self.assertIs(only_retired["classifications"][0]["retired"], True)
        self.assertEqual(only_retired["caveats"][0]["code"], "retired_models_only")
        self.assertEqual(live_refusal["status"], "no_forecast")
        self.assertEqual(live_refusal["classifications"], [])
        self.assertEqual(live_refusal["unsuccessful"][0]["model"]["version"], "2.0.0")

    def test_query_count_does_not_grow_with_the_objects(self) -> None:
        """Two objects and twenty take the same number of queries."""
        for number in range(1, 21):
            detection = self.make_object(number)
            self.outcome(detection, "product")
            self.outcome(
                detection, "product", FLUX, payload=flux_payload(r=[1.0, 3.0, 2.0])
            )
        with CaptureQueriesContext(
            connection,
        ) as few:
            lookup(1, 2)
        with CaptureQueriesContext(connection) as many:
            lookup(*range(1, 21))

        self.assertEqual(len(few), len(many))
        self.assertFalse(
            [q for q in many if '"seldon_product"."light_curve"' in q["sql"]]
        )
