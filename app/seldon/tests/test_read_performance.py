"""Tests for the report on how the models are doing.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import date, timedelta
from typing import Any

from django.test import TestCase

from seldon.comparison.refresh import refresh_all
from seldon.models import IntakeLagCount, RubinObject
from seldon.read.night_store import summarize_nights
from seldon.read.performance import model_performance
from seldon.tests.test_alert_report import (
    CLASSES,
    REFERENCE,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)
from seldon.tests.test_read_comparison import (
    forecast_same_detection,
    make_forecast,
    observe,
)

#: MJD 61000, when the forecasts here start, falls on this night.
FORECAST_NIGHT = date(2025, 11, 20)


class ModelPerformanceTests(TestCase):
    """Figures over the nights around the forecasts."""

    def report(self, **kwargs: Any) -> dict[str, Any]:
        """Report on 14 nights around the forecasts.

        Args:
            **kwargs: Replacements for the period.

        Returns:
            The report.
        """
        period = {
            "from_night": FORECAST_NIGHT - timedelta(days=7),
            "to_night": FORECAST_NIGHT + timedelta(days=6),
        }
        return model_performance(**{**period, **kwargs})

    def forecast(self, *versions: str) -> None:
        """Store flat forecasts of one detection and a later measurement.

        Args:
            *versions: The reference model's versions, earliest-registered
                first; each forecasts 10 nJy more than the one before.
        """
        for position, version in enumerate(versions):
            deployment = make_deployment(version)
            flux = 100.0 + 10 * position
            if position == 0:
                make_forecast(
                    1,
                    10,
                    deployment,
                    61000.0,
                    [61000.0, 61010.0],
                    [flux] * 2,
                    [10.0] * 2,
                )
            else:
                forecast_same_detection(10, deployment, flux, 10.0)
        observe(1, 61005.0, 118.0)

    def test_third_flux_model_is_named_as_left_out(self) -> None:
        """Of three live flux models the two registered last are compared,
        and the first is named."""
        self.forecast("1.0.0", "2.0.0", "3.0.0")
        refresh_all()

        found = self.report()["comparison"]

        self.assertEqual(
            [m["model"]["version"] for m in found["models"]], ["2.0.0", "3.0.0"]
        )
        self.assertEqual(
            found["live_models_left_out"], [{"name": REFERENCE, "version": "1.0.0"}]
        )

    def test_figures_without_rows_or_bins(self) -> None:
        """Both models' figures per band and the head-to-head ones are
        given; single measurements and histogram bins are not."""
        self.forecast("1.0.0", "2.0.0")
        refresh_all()

        found = self.report()["comparison"]

        self.assertEqual((found["building"], found["measurements"]), (False, 2))
        self.assertEqual(found["live_models_left_out"], [])
        older, newer = found["models"]
        self.assertEqual(older["bands"][0]["within_one_sigma"], 0.0)
        self.assertEqual(newer["bands"][0]["within_one_sigma"], 1.0)
        self.assertNotIn("bins", older["bands"][0])
        self.assertNotIn("rows", found)
        self.assertEqual(found["head_to_head"]["newer"]["version"], "2.0.0")
        self.assertEqual(found["head_to_head"]["bands"][0]["newer_closer"], 1)

    def test_comparison_being_built_says_so(self) -> None:
        """Before the first build there are no figures, a caveat, and only
        the model the build will not compare is named as left out."""
        self.forecast("1.0.0", "2.0.0", "3.0.0")

        found = self.report()

        self.assertIs(found["comparison"]["building"], True)
        self.assertIsNone(found["comparison"]["head_to_head"])
        self.assertIn("comparison_building", [c["code"] for c in found["caveats"]])
        self.assertEqual(
            found["comparison"]["live_models_left_out"],
            [{"name": REFERENCE, "version": "1.0.0"}],
        )

    def test_nights_are_labeled_and_added_up(self) -> None:
        """Two nights' outcomes add up per model; alerts of a night that is
        not stored yet count too, and a caveat names it."""
        deployment = make_deployment("1.0.0")
        obj = RubinObject.objects.create(dia_object_id=5)
        for source, day, kind in (
            (51, 20, "product"),
            (52, 21, "product"),
            (53, 21, "refusal"),
        ):
            observed = at(f"2026-11-{day} 04:00:00")
            detection = make_detection(obj, source, observed)
            make_delivery(detection, "fink", observed, observed)
            make_outcome(
                detection,
                deployment,
                CLASSES,
                kind,
                observed + timedelta(minutes=5),
            )
        for night in (19, 20, 22):
            IntakeLagCount.objects.create(
                night=date(2026, 11, night), broker="fink", lag_seconds=1, count=100
            )
        summarize_nights(at("2026-11-21 13:00:00"), timedelta(seconds=60))

        found = self.report(from_night=date(2026, 11, 19), to_night=date(2026, 11, 22))

        model = {"name": REFERENCE, "version": "1.0.0"}
        self.assertEqual(found["totals"]["alerts"], 300)
        (head,) = found["totals"]["heads"]
        self.assertEqual((head["model"], head["head"]), (model, CLASSES))
        self.assertEqual(
            (head["detections"], head["products"], head["refusals"]), (3, 2, 1)
        )
        self.assertEqual(found["nights"][0]["heads"][0]["model"], model)
        self.assertNotIn("package_name", found["nights"][0]["heads"][0])
        self.assertEqual(found["totals"]["nights_stored"], 3)
        self.assertEqual(found["caveats"][-1]["detail"], {"nights": ["2026-11-22"]})
