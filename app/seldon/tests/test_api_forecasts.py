"""Tests for the ``forecasts`` and ``service`` routes.

What the entries hold is tested with the read functions. These need the
compose ``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

from typing import Any
from unittest import mock

from django.test import override_settings

from seldon.api.errors import ApiError
from seldon.config.api import ApiSettings
from seldon.tests.test_api import BIG_ID, ApiTestCase, get


class ForecastsEndpointTests(ApiTestCase):
    """``forecasts``."""

    def lookup(self, identifiers: str) -> Any:
        """Look identifiers up.

        Args:
            identifiers: The parameter as sent.

        Returns:
            The response.
        """
        return get(self.client, "forecasts", dia_object_ids=identifiers)

    def test_each_input_gets_its_own_entry(self) -> None:
        """A known, a malformed and an unknown identifier give 200 and
        three entries; only the malformed one has an error."""
        response = self.lookup(f"{BIG_ID}, 12x,99")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        known, malformed, unknown = body["results"]
        self.assertEqual((known["status"], known["index"]), ("forecast", 0))
        self.assertEqual(known["dia_object_id"], str(BIG_ID))
        self.assertEqual(known["classifications"][0]["input"]["detection_id"], "11")
        self.assertEqual(malformed["status"], "invalid")
        self.assertEqual(malformed["error"]["param"], "dia_object_ids[1]")
        self.assertEqual((unknown["status"], unknown["index"]), ("no_record", 2))
        self.assertNotIn("error", unknown)
        self.assertNotIn("model", body["provenance"])

    @override_settings(API_LIMITS=ApiSettings(api_lookup_max_objects=2))
    def test_too_many_objects_refuse_the_whole_request(self) -> None:
        """Two are answered; three are refused, naming the maximum."""
        self.assertEqual(self.lookup("1,2").status_code, 200)

        response = self.lookup("1,2,3")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["param"], "dia_object_ids")
        self.assertIn("at most 2", response.json()["message"])
        self.assertEqual(response.json()["maximum"], 2)

    def test_identifiers_are_required(self) -> None:
        """A request without any is refused by name."""
        for response in (get(self.client, "forecasts"), self.lookup("")):
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["param"], "dia_object_ids")

    def test_only_a_lookup_of_several_objects_needs_a_slot(self) -> None:
        """With every slot taken, one object is still answered."""
        taken = mock.patch(
            "seldon.api.guard._take_heavy_slot",
            side_effect=ApiError("busy", "Busy.", retry_after=5),
        )
        with taken:
            self.assertEqual(self.lookup("1").status_code, 200)
            self.assertEqual(self.lookup("1,2").status_code, 503)


class ServiceEndpointTests(ApiTestCase):
    """``service``."""

    def test_description_is_served(self) -> None:
        """The description comes with the envelope and the live model."""
        body = get(self.client, "service").json()

        self.assertEqual(body["api_status"], "preview")
        self.assertEqual(body["service"], "SELDON")
        self.assertTrue(body["does_not_answer"])
        self.assertIn("contract_version", body["provenance"])
