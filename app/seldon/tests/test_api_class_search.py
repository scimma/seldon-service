"""Tests for the ``class-search`` route.

How objects are ranked is tested with the read function. These need the
compose ``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

from datetime import timedelta
from typing import Any
from unittest import mock

from django.test import TestCase, override_settings

from seldon.api.errors import ApiError
from seldon.config.api import ApiSettings
from seldon.models import RubinObject
from seldon.read.class_store import refresh_class_scores
from seldon.tests.test_alert_report import (
    CLASSES,
    at,
    make_deployment,
    make_detection,
    make_outcome,
)
from seldon.tests.test_api import get

NOW = at("2026-11-22 18:00:00")


class ClassSearchEndpointTests(TestCase):
    """``class-search``, with three objects scored by two models."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Objects 1 to 4 score 0.9, 0.8, 0.7 and 0.6 for SNIb/c in both
        models; object 3's light curve is sparse, and object 4's has only
        negative flux."""
        deployments = make_deployment("1.0.0"), make_deployment("2.0.0")
        observed = at("2026-11-20 04:00:00")
        for number, score in ((1, 0.9), (2, 0.8), (3, 0.7), (4, 0.6)):
            detection = make_detection(
                RubinObject.objects.create(dia_object_id=number), number * 10, observed
            )
            for deployment in deployments:
                make_outcome(
                    detection,
                    deployment,
                    CLASSES,
                    "product",
                    observed,
                    payload={"probabilities": {"SNIb/c": score, "SNIa": 1 - score}},
                    caveats={
                        3: ("sparse_light_curve",),
                        4: ("negative_flux_only",),
                    }.get(number, ()),
                )
        refresh_class_scores(NOW, timedelta(seconds=60))

    def setUp(self) -> None:
        """Set the clock two nights after the detections."""
        for module in ("api.parameters", "read.class_search"):
            clock = mock.patch(f"seldon.{module}.timezone.now", return_value=NOW)
            clock.start()
            self.addCleanup(clock.stop)

    def search(self, status: int = 200, **params: str) -> dict[str, Any]:
        """Search for SNIb/c.

        Args:
            status: The HTTP status expected.
            **params: Query parameters, replacing the class if given.

        Returns:
            The body.
        """
        response = get(self.client, "class-search", **{"class": "SNIb/c", **params})
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def ranked(self, body: dict[str, Any]) -> list[list[str]]:
        """Name the objects on each list.

        Args:
            body: The answer.

        Returns:
            Their identifiers.
        """
        return [
            [o["dia_object_id"] for o in found["objects"]] for found in body["lists"]
        ]

    def test_default_period_and_paging(self) -> None:
        """Without a period the last 14 nights are searched, and a slash in
        the class name works percent-encoded."""
        body = self.client.get("/api/v0/class-search?class=SNIb%2Fc").json()

        self.assertEqual(self.ranked(body), [["1", "2"], ["1", "2"]])
        self.assertEqual(
            (body["from_night"], body["to_night"]), ("2026-11-09", "2026-11-22")
        )
        self.assertEqual((body["limit"], body["offset"]), (10, 0))
        self.assertEqual(body["lists"][0]["sparse_left_out"], 1)
        self.assertEqual(body["lists"][0]["negative_flux_left_out"], 1)

    def test_empty_model_name_is_refused(self) -> None:
        """A name left blank does not widen the search to every model."""
        for name in ("package_name", "package_version"):
            with self.subTest(name):
                self.assertEqual(self.search(400, **{name: ""})["param"], name)

    def test_offset_gives_the_next_of_each_list(self) -> None:
        """One object per page: the second page has the second object."""
        body = self.search(limit="1", offset="1")

        self.assertEqual(self.ranked(body), [["2"], ["2"]])
        self.assertEqual([f["dia_object_id"] for f in body["forecasts"]], ["2"])

    def test_sparse_scores_and_one_model_on_request(self) -> None:
        """The options reach the search."""
        body = self.search(include_sparse="true", package_version="2.0.0")

        self.assertEqual(self.ranked(body), [["1", "2", "3"]])
        body = self.search(include_negative_flux="true", package_version="2.0.0")
        self.assertEqual(self.ranked(body), [["1", "2", "4"]])

    def test_unusable_values_are_refused_by_name(self) -> None:
        """A missing class, a page over the maximum, a value that is not
        true or false, and an unknown class."""
        for params, name in (
            ({"class": ""}, "class"),
            ({"limit": "51"}, "limit"),
            ({"include_sparse": "yes"}, "include_sparse"),
            ({"include_negative_flux": "yes"}, "include_negative_flux"),
            ({"class": "nonesuch"}, "class"),
            ({"from_night": "2026-01-01"}, "from_night"),
        ):
            with self.subTest(params=params):
                body = self.search(400, **params)
                self.assertEqual(
                    (body["code"], body["param"]), ("invalid_parameter", name)
                )

        missing = get(self.client, "class-search")
        self.assertEqual(missing.json()["param"], "class")

    @override_settings(
        API_LIMITS=ApiSettings(api_class_search_default=1, api_class_search_max=1)
    )
    def test_page_sizes_are_settings(self) -> None:
        """The default and the maximum follow the settings."""
        self.assertEqual(self.ranked(self.search()), [["1"], ["1"]])
        self.assertIn("at most 1", self.search(400, limit="2")["message"])

    def test_search_needs_a_heavy_slot(self) -> None:
        """With every slot taken the search is refused as busy."""
        with mock.patch(
            "seldon.api.guard._take_heavy_slot",
            side_effect=ApiError("busy", "Busy.", retry_after=5),
        ):
            self.assertEqual(self.search(503)["code"], "busy")
