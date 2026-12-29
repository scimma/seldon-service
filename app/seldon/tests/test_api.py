"""Tests for the read-only JSON API under ``/api/v0/``.

They build records with the helpers of the ``alert_report`` and comparison
tests and call the API through Django's test client. These need the compose
``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest import mock

from django.db import DatabaseError, OperationalError, connection, connections
from django.http import HttpResponse
from django.test import TestCase, override_settings

from seldon.api.guard import run_guarded
from seldon.comparison.refresh import refresh_all
from seldon.config.api import ApiSettings
from seldon.models import (
    IntakeLagCount,
    LightCurvePoint,
    ModelDeployment,
    RubinObject,
)
from seldon.read.night_store import summarize_nights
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
from seldon.tests.test_read_comparison import (
    forecast_same_detection,
    make_forecast,
    observe,
)
from seldon.tests.test_read_objects import FLUX_PAYLOAD

#: A real-sized ``diaObjectId``, above what a JavaScript number holds exactly.
BIG_ID = 170019696011640884

#: The members every response carries, whatever its route.
ENVELOPE = ("api_status", "provenance", "caveats")

#: The night the fixtures' outcomes were stored on.
N13 = date(2026, 11, 13)


def get(client: Any, path: str, **params: str) -> HttpResponse:
    """Request an API path.

    Args:
        client: The test client.
        path: The path below ``/api/v0/``.
        **params: Query parameters.

    Returns:
        The response.
    """
    return client.get(f"/api/v0/{path}", params)


class ApiTestCase(TestCase):
    """Records the API reads, shared by its tests."""

    @classmethod
    def setUpTestData(cls) -> None:
        """An object forecast by two deployments, and one night's intake.

        Object ``BIG_ID`` has two detections on the night of 13 November:
        1.0.0's flux head gives the first a product and refuses the second,
        and 2.0.0's classification head gives the first class
        probabilities. It has two light-curve points in g. Object 2002 has
        only a refusal, stored on 1 November. Intake took in four Fink
        alerts and one Lasair alert on the night of 13 November.
        """
        obj = RubinObject.objects.create(dia_object_id=BIG_ID)
        first = make_detection(obj, 11, at("2026-11-13 13:00:00"))
        second = make_detection(obj, 12, at("2026-11-13 14:00:00"))
        received = at("2026-11-13 15:00:00")
        for detection in (first, second):
            make_delivery(detection, "fink", received, received)
        old = make_deployment("1.0.0")
        new = make_deployment("2.0.0")
        make_outcome(first, old, FLUX, "product", received, payload=FLUX_PAYLOAD)
        make_outcome(second, old, FLUX, "refusal", received)
        make_outcome(first, new, CLASSES, "product", received)
        for mjd, flux in ((61000.0, 10.0), (61001.0, 12.0)):
            LightCurvePoint.objects.create(
                dia_object_id=BIG_ID,
                observed_mjd=mjd,
                band="g",
                flux=flux,
                flux_err=1.0,
            )
        older = RubinObject.objects.create(dia_object_id=2002)
        refused = make_detection(older, 21, at("2026-11-01 13:00:00"))
        make_outcome(refused, old, FLUX, "refusal", at("2026-11-01 14:00:00"))
        for broker, count in (("fink", 4), ("lasair", 1)):
            IntakeLagCount.objects.create(
                broker=broker, night=N13, lag_seconds=5, count=count
            )


class ObjectEndpointTests(ApiTestCase):
    """``objects`` and ``objects/<dia_object_id>``."""

    def test_known_object_gives_light_curve_and_labeled_outcomes(self) -> None:
        """The detail carries the light curve, one series per deployment
        head labeled with its release, and the preview label; identifiers
        come as decimal strings."""
        response = get(self.client, f"objects/{BIG_ID}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        body = response.json()
        self.assertEqual(body["api_status"], "preview")
        self.assertEqual(body["dia_object_id"], str(BIG_ID))
        self.assertEqual(
            [(p["observed_mjd"], p["flux"]) for p in body["light_curve"]["points"]],
            [(61000.0, 10.0), (61001.0, 12.0)],
        )
        self.assertEqual(
            [(s["deployment"], s["head"]) for s in body["series"]],
            [(f"{REFERENCE} 1.0.0", FLUX), (f"{REFERENCE} 2.0.0", CLASSES)],
        )
        flux_outcomes = body["series"][0]["outcomes"]
        self.assertEqual(
            [(o["dia_source_id"], o["kind"]) for o in flux_outcomes],
            [("11", "product"), ("12", "refusal")],
        )
        self.assertEqual(flux_outcomes[0]["flux_series"]["flux"], [100.0, 200.0])
        self.assertEqual(flux_outcomes[0]["input"]["detection_id"], "11")
        self.assertNotIn("model", body["provenance"])
        self.assertNotIn("input", body["provenance"])

    def test_unknown_object_is_not_found(self) -> None:
        """An object never received gives 404 ``not_found``."""
        response = get(self.client, "objects/999")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")
        self.assertEqual(response.json()["api_status"], "preview")

    def test_object_id_that_is_not_a_number_is_a_bad_parameter(self) -> None:
        """A path id that is not a decimal integer gives 400."""
        response = get(self.client, "objects/abc")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "invalid_parameter")

    def test_recent_list_pages_with_a_total(self) -> None:
        """The list over the night of 13 November finds the one object
        forecast then, not the one refused on 1 November."""
        body = get(
            self.client,
            "objects",
            from_night="2026-11-13",
            to_night="2026-11-13",
            limit="1",
        ).json()

        self.assertEqual(body["api_status"], "preview")
        self.assertEqual((body["limit"], body["offset"], body["total"]), (1, 0, 1))
        self.assertEqual(
            [o["dia_object_id"] for o in body["objects"]],
            [str(BIG_ID)],
        )

    def test_limit_over_the_maximum_is_refused_by_name(self) -> None:
        """``limit=201`` is refused, naming the parameter and the largest
        page, rather than lowered; 200 is served."""
        nights = {"from_night": "2026-11-13", "to_night": "2026-11-13"}

        refused = get(self.client, "objects", limit="201", **nights)
        served = get(self.client, "objects", limit="200", **nights)

        self.assertEqual(refused.status_code, 400)
        body = refused.json()
        self.assertEqual((body["code"], body["param"]), ("invalid_parameter", "limit"))
        self.assertIn("200", body["message"])
        self.assertEqual(served.json()["limit"], 200)

    @override_settings(API_LIMITS=ApiSettings(api_page_max=120))
    def test_largest_page_follows_the_setting(self) -> None:
        """With the maximum set to 120, 120 is served and 121 refused."""
        nights = {"from_night": "2026-11-13", "to_night": "2026-11-13"}

        self.assertEqual(
            get(self.client, "objects", limit="120", **nights).status_code, 200
        )
        refused = get(self.client, "objects", limit="121", **nights)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("120", refused.json()["message"])

    def test_default_list_covers_the_last_three_nights(self) -> None:
        """At 08:00 UTC on 16 November the current night is 15 November,
        so the default list runs from 13 to 15 November, 50 per page."""
        with mock.patch(
            "seldon.api.parameters.timezone.now",
            return_value=datetime(2026, 11, 16, 8, tzinfo=UTC),
        ):
            body = get(self.client, "objects").json()

        self.assertEqual(
            (body["from_night"], body["to_night"]), ("2026-11-13", "2026-11-15")
        )
        self.assertEqual((body["limit"], body["total"]), (50, 1))

    def test_search_covers_all_history(self) -> None:
        """Searching for the object refused on 1 November finds it with its
        counts, outside the default nights."""
        body = get(self.client, "objects", dia_object_id="2002").json()

        self.assertEqual(body["total"], 1)
        (found,) = body["objects"]
        self.assertEqual(found["dia_object_id"], "2002")
        self.assertEqual((found["products"], found["refusals"]), (0, 1))
        self.assertEqual(found["latest_outcome_night"], "2026-11-01")

    def test_search_for_an_unknown_object_finds_nothing(self) -> None:
        """An id never received gives an empty result, not an error."""
        body = get(self.client, "objects", dia_object_id="999").json()

        self.assertEqual((body["total"], body["objects"]), (0, []))

    def test_received_object_without_outcomes_is_found(self) -> None:
        """An object with no settled outcome yet is found, with zero counts
        and no newest outcome."""
        RubinObject.objects.create(dia_object_id=3003)

        (found,) = get(self.client, "objects", dia_object_id="3003").json()["objects"]

        self.assertIsNone(found["latest_outcome_at"])
        self.assertEqual(found["products"], 0)


class ForecastEndpointTests(ApiTestCase):
    """``objects/<dia_object_id>/forecasts/<dia_source_id>``."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Add an object with two flux forecasts from one deployment and one
        from a retired deployment.

        Object 3030's first detection is forecast by 1.0.0 and by the
        retired 0.9.0, its second by 1.0.0 only.
        """
        super().setUpTestData()
        obj = RubinObject.objects.create(dia_object_id=3030)
        first = make_detection(obj, 301, at("2026-11-13 13:00:00"))
        second = make_detection(obj, 302, at("2026-11-14 13:00:00"))
        current = ModelDeployment.objects.get(package_version="1.0.0")
        retired = make_deployment("0.9.0", retired=True)
        for detection, deployment, first_flux in (
            (first, current, 1.0),
            (second, current, 2.0),
            (first, retired, 9.0),
        ):
            make_outcome(
                detection,
                deployment,
                FLUX,
                "product",
                at("2026-11-14 15:00:00"),
                payload={**FLUX_PAYLOAD, "flux": [first_flux, first_flux]},
            )

    def forecast(
        self,
        dia_object_id: Any,
        dia_source_id: Any,
        version: str = "1.0.0",
        head: str = FLUX,
        **params: str,
    ) -> HttpResponse:
        """Request one forecast's grid.

        Args:
            dia_object_id: The object's id in the path.
            dia_source_id: The detection's id in the path.
            version: The package version.
            head: The head's name.
            **params: Query parameters replacing the defaults.

        Returns:
            The response.
        """
        query = {
            "package_name": REFERENCE,
            "package_version": version,
            "head": head,
            **params,
        }
        return get(
            self.client, f"objects/{dia_object_id}/forecasts/{dia_source_id}", **query
        )

    def assert_not_found(self, response: HttpResponse) -> None:
        """Check a response is 404 ``not_found``.

        Args:
            response: The response.
        """
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")

    def test_grid_matches_the_one_the_object_response_sends(self) -> None:
        """The newest forecast's grid on its own equals the grid the object
        response carries for it, with the forecast's identifiers."""
        detail = get(self.client, f"objects/{BIG_ID}").json()
        sent = detail["series"][0]["outcomes"][0]["flux_series"]

        response = self.forecast(BIG_ID, 11)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["api_status"], "preview")
        self.assertEqual(body["flux_series"], sent)
        self.assertEqual(
            (body["dia_object_id"], body["dia_source_id"], body["head"]),
            (str(BIG_ID), "11", FLUX),
        )
        self.assertEqual(
            (body["package_name"], body["package_version"], body["deployment"]),
            (REFERENCE, "1.0.0", f"{REFERENCE} 1.0.0"),
        )
        self.assertEqual(
            body["provenance"]["model"], {"name": REFERENCE, "version": "1.0.0"}
        )
        self.assertEqual(
            body["provenance"]["input"],
            {"source": "alert_stream", "detection_id": "11", "brokers": ["fink"]},
        )
        self.assertNotIn("model", body)

    def test_older_forecast_gives_its_own_grid(self) -> None:
        """The first detection's forecast, which the object response does
        not carry, is served on its own."""
        detail = get(self.client, "objects/3030").json()
        (current,) = [s for s in detail["series"] if s["package_version"] == "1.0.0"]
        self.assertIsNone(current["outcomes"][0]["flux_series"])

        body = self.forecast(3030, 301).json()

        self.assertEqual(body["flux_series"]["flux"], [1.0, 1.0])

    def test_retired_deployment_forecast_is_served(self) -> None:
        """A retired deployment's forecast is still served."""
        body = self.forecast(3030, 301, version="0.9.0").json()

        self.assertEqual(body["flux_series"]["flux"], [9.0, 9.0])

    def test_outcome_without_a_flux_forecast_is_not_found(self) -> None:
        """Class probabilities and a refusal have no grid to give."""
        self.assert_not_found(self.forecast(BIG_ID, 11, version="2.0.0", head=CLASSES))
        self.assert_not_found(self.forecast(BIG_ID, 12))

    def test_forecast_that_does_not_exist_is_not_found(self) -> None:
        """An unknown version, an unknown object, and a detection of another
        object each give 404."""
        self.assert_not_found(self.forecast(BIG_ID, 11, version="3.0.0"))
        self.assert_not_found(self.forecast(999, 11))
        self.assert_not_found(self.forecast(BIG_ID, 301))

    def test_missing_or_empty_parameter_is_a_bad_parameter(self) -> None:
        """Each of the three names must be given and not empty."""
        for name in ("package_name", "package_version", "head"):
            for value in (None, ""):
                with self.subTest(name=name, value=value):
                    path = f"objects/{BIG_ID}/forecasts/11"
                    query = {
                        "package_name": REFERENCE,
                        "package_version": "1.0.0",
                        "head": FLUX,
                    }
                    if value is None:
                        del query[name]
                    else:
                        query[name] = value

                    response = get(self.client, path, **query)

                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json()["code"], "invalid_parameter")
                    self.assertEqual(response.json()["param"], name)

    def test_identifier_that_is_not_a_number_is_a_bad_parameter(self) -> None:
        """Both path ids must be decimal integers."""
        for object_id, source_id in (("abc", "11"), (str(BIG_ID), "x")):
            with self.subTest(object_id=object_id, source_id=source_id):
                response = self.forecast(object_id, source_id)

                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "invalid_parameter")


class NightEndpointTests(ApiTestCase):
    """``nights`` and ``nights/<date>``."""

    def test_summary_figure_equals_the_single_night_figure(self) -> None:
        """After a summary run, every figure the summary gives for 13
        November, alerts per broker among them, is what ``nights/2026-11-13``
        returns."""
        now = datetime(2026, 11, 16, 8, tzinfo=UTC)
        summarize_nights(now, timedelta.max)
        with mock.patch("seldon.read.nights.timezone.now", return_value=now):
            summary = get(
                self.client, "nights", from_night="2026-11-12", to_night="2026-11-14"
            ).json()
            single = get(self.client, "nights/2026-11-13").json()

        (listed,) = [n for n in summary["nights"] if n["night"] == "2026-11-13"]
        self.assertEqual(
            listed["alerts"], {"brokers": {"fink": 4, "lasair": 1}, "all": 5}
        )
        self.assertEqual(single["alerts"], listed["alerts"])
        self.assertEqual(single["checked_at"], summary["checked_at"])
        self.assertEqual(
            {
                k: v
                for k, v in single.items()
                if k not in ENVELOPE + ("definition", "checked_at")
            },
            listed,
        )
        self.assertFalse(listed["pending"])
        self.assertEqual(listed["detections"], {"owed": 2, "missed": 0})

    def test_single_night_is_pending_until_stored_then_has_figures(self) -> None:
        """Before the summary job runs, 13 November is pending with its
        alerts; after a run it carries its figures and both times."""
        now = datetime(2026, 11, 16, 8, tzinfo=UTC)
        with mock.patch("seldon.read.nights.timezone.now", return_value=now):
            before = get(self.client, "nights/2026-11-13").json()
            summarize_nights(now, timedelta.max)
            after = get(self.client, "nights/2026-11-13").json()

        self.assertTrue(before["pending"])
        (caveat,) = before["caveats"]
        self.assertEqual(caveat["code"], "nights_pending")
        self.assertEqual(caveat["detail"], {"nights": ["2026-11-13"]})
        self.assertIsNone(before["checked_at"])
        self.assertNotIn("heads", before)
        self.assertEqual(before["alerts"]["all"], 5)
        self.assertFalse(after["pending"])
        self.assertEqual(after["caveats"], [])
        self.assertEqual(after["checked_at"], now.isoformat())
        self.assertEqual(after["summarized_at"], now.isoformat())
        self.assertEqual(after["detections"], {"owed": 2, "missed": 0})

    def test_sixty_night_range_is_too_large(self) -> None:
        """1 September to 30 October is 60 nights, over the 31 allowed."""
        response = get(
            self.client, "nights", from_night="2026-09-01", to_night="2026-10-30"
        )

        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(
            (body["code"], body["param"]), ("invalid_parameter", "from_night")
        )
        self.assertIn("31", body["message"])

    def test_thirty_one_nights_are_allowed(self) -> None:
        """1 to 31 October is exactly the largest range."""
        response = get(
            self.client, "nights", from_night="2026-10-01", to_night="2026-10-31"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["nights"]), 31)

    def test_default_summary_covers_the_last_fourteen_nights(self) -> None:
        """At 08:00 UTC on 16 November the summary runs 2 to 15 November."""
        with mock.patch(
            "seldon.api.parameters.timezone.now",
            return_value=datetime(2026, 11, 16, 8, tzinfo=UTC),
        ):
            body = get(self.client, "nights").json()

        self.assertEqual(
            (body["from_night"], body["to_night"]), ("2026-11-02", "2026-11-15")
        )

    def test_bad_dates_are_bad_parameters(self) -> None:
        """An unreadable date, an impossible one, and a reversed range each
        give 400 ``invalid_parameter``."""
        for path, params in (
            ("nights", {"from_night": "13/11/2026"}),
            ("nights/2026-02-30", {}),
            ("nights", {"from_night": "2026-11-14", "to_night": "2026-11-13"}),
        ):
            with self.subTest(path=path, params=params):
                response = get(self.client, path, **params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "invalid_parameter")


class ComparisonEndpointTests(TestCase):
    """``comparison``."""

    @classmethod
    def setUpTestData(cls) -> None:
        """A flux forecast from a packet ending at MJD 61000 (the night of
        20 November 2025) and two later measurements inside its grid."""
        deployment = make_deployment("1.0.0")
        make_forecast(
            9009,
            91,
            deployment,
            61000.0,
            [61001.0, 61003.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(9009, 61001.5, 130.0)
        observe(9009, 61002.0, 110.0)
        refresh_all(datetime(2026, 11, 16, 7, 55, tzinfo=UTC))

    def test_rows_are_paged_and_histograms_are_whole(self) -> None:
        """With ``limit=1`` the largest residual is the one row given, the
        total is 2, and the g histogram counts both."""
        body = get(
            self.client,
            "comparison",
            from_night="2025-11-15",
            to_night="2025-11-25",
            limit="1",
        ).json()

        self.assertEqual(body["api_status"], "preview")
        self.assertEqual(body["total"], 2)
        (row,) = body["rows"]
        self.assertEqual(row["dia_object_id"], "9009")
        self.assertAlmostEqual(row["residual"], 3.0)
        self.assertEqual(row["model"], {"name": REFERENCE, "version": "1.0.0"})
        self.assertEqual(row["input"], {"source": "alert_stream", "detection_id": "91"})
        (caveat,) = body["caveats"]
        self.assertEqual(caveat["code"], "later_detections_only")
        (model,) = body["models"]
        self.assertEqual(model["model"], {"name": REFERENCE, "version": "1.0.0"})
        self.assertEqual(model["input"], {"source": "alert_stream"})
        (histogram,) = model["histograms"]
        self.assertEqual(histogram["band"], "g")
        self.assertEqual(histogram["count"], 2)
        self.assertIsNone(body["head_to_head"])

    def test_default_comparison_covers_the_last_thirty_nights(self) -> None:
        """At 08:00 UTC on 16 November the comparison runs from 17 October."""
        with mock.patch(
            "seldon.api.parameters.timezone.now",
            return_value=datetime(2026, 11, 16, 8, tzinfo=UTC),
        ):
            body = get(self.client, "comparison").json()

        self.assertEqual(
            (body["from_night"], body["to_night"]), ("2026-10-17", "2026-11-15")
        )

    @override_settings(API_LIMITS=ApiSettings(api_max_nights=10))
    def test_default_period_never_exceeds_the_longest_allowed(self) -> None:
        """With periods limited to 10 nights, the 30-night default becomes
        10 nights, 6 to 15 November, instead of being refused."""
        with mock.patch(
            "seldon.api.parameters.timezone.now",
            return_value=datetime(2026, 11, 16, 8, tzinfo=UTC),
        ):
            body = get(self.client, "comparison").json()

        self.assertEqual(
            (body["from_night"], body["to_night"]), ("2026-11-06", "2026-11-15")
        )

    def test_response_says_when_it_was_last_updated(self) -> None:
        """A complete comparison gives the time its last refresh finished
        and is not being built."""
        body = get(
            self.client, "comparison", from_night="2025-11-15", to_night="2025-11-25"
        ).json()

        self.assertEqual(body["updated_at"], "2026-11-16T07:55:00+00:00")
        self.assertFalse(body["building"])
        self.assertEqual((body["limit"], body["offset"]), (50, 0))

    def test_offset_skips_rows_in_order(self) -> None:
        """Offset 1 gives the second-largest residual, +1."""
        body = get(
            self.client,
            "comparison",
            from_night="2025-11-15",
            to_night="2025-11-25",
            offset="1",
        ).json()

        (row,) = body["rows"]
        self.assertAlmostEqual(row["residual"], 1.0)
        self.assertEqual(body["total"], 2)


class ComparisonTwoModelEndpointTests(TestCase):
    """``comparison`` with two compared deployments."""

    def test_response_carries_each_model_and_the_head_to_head_figures(
        self,
    ) -> None:
        """An older deployment forecasts 100 nJy and a newer one 104 nJy for
        the same detection; a 110 nJy measurement makes the newer one closer
        by 4 nJy, and both models report one shared measurement."""
        older = make_deployment("1.0.0")
        newer = make_deployment("1.1.0", name="seldon-modular-model")
        make_forecast(
            9020, 920, older, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        forecast_same_detection(920, newer, 104.0, 10.0)
        observe(9020, 61001.0, 110.0)
        refresh_all(datetime(2026, 11, 16, 7, 55, tzinfo=UTC))

        body = get(
            self.client, "comparison", from_night="2025-11-15", to_night="2025-11-25"
        ).json()

        self.assertEqual(
            [(m["deployment"], m["shared"]) for m in body["models"]],
            [(f"{REFERENCE} 1.0.0", 1), ("seldon-modular-model 1.1.0", 1)],
        )
        head = body["head_to_head"]
        self.assertEqual(head["newer"]["deployment"], "seldon-modular-model 1.1.0")
        (band,) = head["bands"]
        self.assertEqual(
            (band["band"], band["shared"], band["newer_closer"]), ("g", 1, 1)
        )
        self.assertAlmostEqual(band["median_difference"], -4.0)


class ComparisonBuildingTests(TestCase):
    """``comparison`` before the stored comparison is first built."""

    def test_comparison_not_yet_built_says_so_and_gives_no_rows(self) -> None:
        """With a forecast stored but no refresh run, the response says it is
        being built and gives no rows, total or histograms."""
        make_forecast(
            9010,
            92,
            make_deployment("1.0.0"),
            61000.0,
            [61001.0, 61003.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(9010, 61001.5, 130.0)

        body = get(
            self.client, "comparison", from_night="2025-11-15", to_night="2025-11-25"
        ).json()

        self.assertTrue(body["building"])
        self.assertIn(
            "comparison_building", [caveat["code"] for caveat in body["caveats"]]
        )
        self.assertIsNone(body["updated_at"])
        self.assertEqual((body["rows"], body["total"], body["models"]), ([], 0, []))
        self.assertIsNone(body["head_to_head"])


class GuardTests(ApiTestCase):
    """Read-only transactions, the time budget, and the error shape."""

    def test_post_is_not_allowed(self) -> None:
        """A POST to an API route gives 405 in the error shape."""
        response = self.client.post("/api/v0/objects")

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response["Allow"], "GET, HEAD")
        body = response.json()
        self.assertEqual(body["api_status"], "preview")
        self.assertEqual(body["code"], "method_not_allowed")

    def test_write_inside_the_guard_fails(self) -> None:
        """The guard's transaction is read-only, so Postgres refuses an
        insert and nothing is stored."""
        with self.assertRaises(DatabaseError):
            run_guarded(lambda: RubinObject.objects.create(dia_object_id=4242))

        self.assertFalse(RubinObject.objects.filter(dia_object_id=4242).exists())

    @override_settings(API_REQUEST_BUDGET_SECONDS=0.2)
    def test_statement_cancelled_by_the_timeout_is_too_expensive(self) -> None:
        """A query that outruns a 0.2-second budget is cancelled by Postgres
        and gives 400 ``query_too_expensive``."""

        def slow(*args: Any) -> None:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(2)")

        with mock.patch("seldon.api.views.nightly_summary", side_effect=slow):
            response = get(self.client, "nights")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "query_too_expensive")

    def test_unreachable_database_gives_503(self) -> None:
        """When the database cannot be reached the API gives 503
        ``service_unavailable`` with ``Retry-After``."""
        with mock.patch.object(
            connections["default"],
            "ensure_connection",
            side_effect=OperationalError("connection refused"),
        ):
            response = get(self.client, f"objects/{BIG_ID}")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Retry-After"], "30")
        body = response.json()
        self.assertEqual(body["retry_after_seconds"], 30)
        self.assertIs(body["retryable"], True)
        self.assertEqual(body["code"], "service_unavailable")
        self.assertNotIn("connection refused", body["message"])

    def test_unknown_path_is_not_found_in_the_error_shape(self) -> None:
        """A path under the API that names no endpoint gives a JSON 404."""
        response = get(self.client, "nonesuch")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")

    def test_unknown_parameter_is_refused_before_any_query(self) -> None:
        """``objects?limt=5`` is refused by name, and nothing is read."""
        with self.assertNumQueries(0):
            response = get(self.client, "objects", limt="5")

        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(
            (body["code"], body["param"]), ("unsupported_parameter", "limt")
        )
        self.assertIs(body["retryable"], False)

    def test_search_refuses_a_range_or_paging_beside_it(self) -> None:
        """A search covers all history, so a range or page size given with
        it is refused by name rather than ignored."""
        response = get(
            self.client, "objects", dia_object_id="2002", limit="5", from_night="x"
        )

        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(body["code"], "unsupported_parameter")
        self.assertEqual(body["params"], ["from_night", "limit"])

    def test_dates_at_the_ends_of_the_calendar_are_refused(self) -> None:
        """Dates whose range arithmetic would overflow are the caller's
        error, not the service's."""
        for path in ("objects", "nights", "comparison"):
            for value in ("0001-01-01", "9999-12-31"):
                with self.subTest(path=path, value=value):
                    response = get(self.client, path, to_night=value)
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json()["param"], "to_night")

    def test_several_unknown_parameters_are_all_named(self) -> None:
        """Two unknown parameters are listed under ``params``, not
        ``param``."""
        body = get(self.client, "nights", b="1", a="2").json()

        self.assertEqual(body["params"], ["a", "b"])
        self.assertNotIn("param", body)

    def test_each_route_refuses_an_unknown_parameter(self) -> None:
        """No route ignores a parameter it does not have."""
        for path in (
            "objects",
            f"objects/{BIG_ID}",
            f"objects/{BIG_ID}/forecasts/11",
            "comparison",
            "nights",
            "nights/2026-11-13",
        ):
            with self.subTest(path=path):
                body = get(self.client, path, nonesuch="1").json()
                self.assertEqual(body["code"], "unsupported_parameter")

    def test_unexpected_failure_hides_its_cause(self) -> None:
        """An exception in a view gives 500 ``internal_error`` with a fixed
        message; the exception's text goes only to the log."""
        with (
            mock.patch(
                "seldon.api.views.nightly_summary",
                side_effect=RuntimeError("secret-host"),
            ),
            self.assertLogs("seldon.api", "ERROR"),
        ):
            response = get(self.client, "nights")

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["code"], "internal_error")
        self.assertIs(response.json()["retryable"], False)
        self.assertNotIn("secret-host", response.content.decode())

    @override_settings(APP_VERSION="9.9.9")
    def test_every_success_response_has_provenance_and_caveats(self) -> None:
        """Each route names the service's release and the version of the
        SCiMMA response contract it follows, and lists caveats."""
        for path, params in (
            ("objects", {}),
            ("objects", {"dia_object_id": str(BIG_ID)}),
            (f"objects/{BIG_ID}", {}),
            (
                f"objects/{BIG_ID}/forecasts/11",
                {
                    "package_name": REFERENCE,
                    "package_version": "1.0.0",
                    "head": FLUX,
                },
            ),
            ("comparison", {}),
            ("nights", {}),
            ("nights/2026-11-13", {}),
        ):
            with self.subTest(path=path, params=params):
                response = get(self.client, path, **params)
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["provenance"]["service_version"], "9.9.9")
                self.assertEqual(body["provenance"]["contract_version"], "1.1")
                self.assertIsInstance(body["caveats"], list)
