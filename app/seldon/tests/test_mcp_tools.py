"""Tests for what the MCP tools answer.

How the answers are read is tested with the read functions; here, that the
tools give the same facts as REST, check their arguments, and say what they
leave out. These need the compose ``db`` service; run them with
``run/seldonctl slim_dev test``.
"""

import json
from datetime import date, timedelta
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.db import OperationalError
from django.test import TestCase, override_settings

from seldon.config.api import ApiSettings
from seldon.mcp.projection import to_text
from seldon.models import IntakeLagCount, RubinObject
from seldon.read.class_store import refresh_class_scores
from seldon.tests.test_alert_report import (
    CLASSES,
    FLUX,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)
from seldon.tests.test_api import BIG_ID, get
from seldon.tests.test_mcp_protocol import modern, rpc
from seldon.tests.test_read_forecasts import flux_payload

NOW = at("2026-11-22 18:00:00")
OBSERVED = at("2026-11-20 04:00:00")
BASE = "https://seldon.example.org"


class ToolTestCase(TestCase):
    """Two live models, at a fixed time, with a public address."""

    def setUp(self) -> None:
        """Set the clock two nights after the detections."""
        self.models = [
            make_deployment("2.0.0"),
            make_deployment("1.0.0", name="seldon-modular-model"),
        ]
        clock = mock.patch("django.utils.timezone.now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.limit()

    def limit(self, **limits: Any) -> None:
        """Set the limits in force.

        Args:
            **limits: The settings that differ from the defaults.
        """
        changed = override_settings(
            API_LIMITS=ApiSettings(public_base_url=BASE, **limits)
        )
        changed.enable()
        self.addCleanup(changed.disable)

    def store(
        self,
        number: int,
        scores: list[float],
        bands: str = "gr",
        days: int = 3,
        sparse: bool = False,
        negative: bool = False,
    ) -> None:
        """Store an object with both models' scores and flux forecasts.

        Args:
            number: The ``diaObjectId``.
            scores: Each model's probability for SNIIn; ``None`` for no
                outcome from it.
            bands: The bands forecast.
            days: How many days the forecasts span; they peak on the second.
            sparse: Whether the products have the sparse caveat.
            negative: Whether they have the negative-flux caveat.
        """
        obj = RubinObject.objects.create(dia_object_id=number)
        detection = make_detection(obj, number % 10**9, OBSERVED)
        make_delivery(detection, "fink", OBSERVED, OBSERVED)
        for deployment, score in zip(self.models, scores):
            if score is None:
                continue
            for head, payload in (
                (CLASSES, {"probabilities": {"SNIIn": score, "SNIa": 1 - score}}),
                (
                    FLUX,
                    flux_payload(**{b: [1.0, 3.0, *[2.0] * (days - 2)] for b in bands}),
                ),
            ):
                make_outcome(
                    detection,
                    deployment,
                    head,
                    "product",
                    OBSERVED + timedelta(minutes=5),
                    payload=payload,
                    caveats=("sparse_light_curve",) * sparse
                    + ("negative_flux_only",) * negative,
                )

    def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        """Call a tool.

        Args:
            name: The tool.
            **arguments: Its arguments.

        Returns:
            The tool result, after checking that its text and its object
            are the same.
        """
        response = rpc(
            self.client, "tools/call", {"name": name, "arguments": arguments}
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertEqual(
            json.loads(result["content"][0]["text"]), result["structuredContent"]
        )
        return result

    def answer(self, name: str, **arguments: Any) -> dict[str, Any]:
        """Call a tool that must succeed.

        Args:
            name: The tool.
            **arguments: Its arguments.

        Returns:
            Its answer.
        """
        result = self.call(name, **arguments)
        self.assertIs(result["isError"], False, result)
        return result["structuredContent"]

    def refusal(self, name: str, **arguments: Any) -> dict[str, Any]:
        """Call a tool that must refuse.

        Args:
            name: The tool.
            **arguments: Its arguments.

        Returns:
            The error body.
        """
        result = self.call(name, **arguments)
        self.assertIs(result["isError"], True, result)
        return result["structuredContent"]


class LookupTests(ToolTestCase):
    """``get_object_forecasts``."""

    def test_same_facts_as_rest(self) -> None:
        """Probabilities, calibration, provenance, input and caveats equal
        the REST answer's, for an identifier too large for a JSON number."""
        self.store(BIG_ID, [0.7, 0.4])
        chat = self.answer("get_object_forecasts", dia_object_ids=[str(BIG_ID)])
        rest = get(self.client, "forecasts", dia_object_ids=str(BIG_ID)).json()

        for member in ("provenance", "caveats", "api_status"):
            self.assertEqual(chat[member], rest[member])
        (ours,), (theirs,) = chat["results"], rest["results"]
        self.assertEqual(ours["dia_object_id"], str(BIG_ID))
        self.assertEqual(ours["classifications"], theirs["classifications"])
        self.assertEqual(ours["classifications"][0]["calibration"], "uncalibrated")
        for short, full in zip(ours["flux_forecasts"], theirs["flux_forecasts"]):
            for member in ("model", "input", "caveats", "full_curve", "flux_unit"):
                self.assertEqual(short[member], full[member])
            band, whole = short["bands"][0], full["bands"][0]
            self.assertEqual(short["window_end_utc"], whole["window_end_utc"])
            self.assertEqual(band["observed"], whole["observed"])
            for fact in ("utc", "flux", "ab_magnitude"):
                self.assertEqual(band["peak"][fact], whole["peak"][fact])
        self.assertEqual(chat["shortened"], [])

    def test_more_than_the_maximum_answers_the_first(self) -> None:
        """Of 25 objects 20 are answered; the note gives the full count and
        a REST request for the other five."""
        asked = [str(n) for n in range(1, 26)]
        found = self.answer("get_object_forecasts", dia_object_ids=asked)

        self.assertEqual([r["dia_object_id"] for r in found["results"]], asked[:20])
        (note,) = found["shortened"]
        self.assertEqual((note["given"], note["total"]), (20, 25))
        rest = urlsplit(note["rest"])
        self.assertTrue(note["rest"].startswith(f"{BASE}/api/v0/forecasts?"))
        self.assertEqual(parse_qs(rest.query)["dia_object_ids"], ["21,22,23,24,25"])
        reply = self.client.get(f"{rest.path}?{rest.query}")
        self.assertEqual(len(reply.json()["results"]), 5)

    def test_link_that_covers_only_part_says_so(self) -> None:
        """Past one REST request's maximum, the note says how many of the
        others the link covers."""
        self.limit(mcp_lookup_max_objects=2, api_lookup_max_objects=3)
        for asked, covers in ((5, False), (6, True)):
            with self.subTest(asked):
                found = self.answer(
                    "get_object_forecasts",
                    dia_object_ids=[str(n) for n in range(1, asked + 1)],
                )
                message = found["shortened"][0]["message"]
                self.assertEqual("covers the next 3 of them" in message, covers)

    def test_numbers_are_refused(self) -> None:
        """A JSON number may have been rounded, so a string is asked for."""
        body = self.refusal("get_object_forecasts", dia_object_ids=[BIG_ID])

        self.assertEqual(
            (body["code"], body["param"]), ("invalid_parameter", "dia_object_ids")
        )
        self.assertIn("quotes", body["message"])

    def test_other_unusable_lists_are_refused(self) -> None:
        """Nothing, an empty list, a text and an endless item are refused
        as a whole; a malformed item fails only its own entry."""
        for value in (None, [], "123", ["1" * 1000]):
            with self.subTest(str(value)[:20]):
                body = self.refusal("get_object_forecasts", dia_object_ids=value)
                self.assertEqual(body["param"], "dia_object_ids")
        found = self.answer("get_object_forecasts", dia_object_ids=["x", "9"])
        self.assertEqual(
            [r["status"] for r in found["results"]], ["invalid", "no_record"]
        )

    def test_long_answer_is_shortened(self) -> None:
        """Over the character limit, the last objects go, and the REST
        request names them."""
        for number in range(1, 9):
            self.store(number, [0.5, 0.5], bands="ugrizy")
        self.limit(mcp_result_max_characters=20_000)
        asked = [str(n) for n in range(1, 9)]
        found = self.answer("get_object_forecasts", dia_object_ids=asked)

        self.assertLess(len(to_text(found)), 20_000)
        given = [r["dia_object_id"] for r in found["results"]]
        (note,) = found["shortened"]
        self.assertTrue(0 < len(given) < 8)
        self.assertEqual((note["given"], note["total"]), (len(given), 8))
        left = parse_qs(urlsplit(note["rest"]).query)["dia_object_ids"][0]
        self.assertEqual(given + left.split(","), asked)


class ClassSearchTests(ToolTestCase):
    """``find_top_objects_for_class``."""

    def search(self, **arguments: Any) -> dict[str, Any]:
        """Refresh the scores and search.

        Args:
            **arguments: The arguments beside the class.

        Returns:
            The answer.
        """
        refresh_class_scores(NOW, timedelta(seconds=60))
        return self.answer(
            "find_top_objects_for_class", **{"class": "SNIIn", **arguments}
        )

    def test_two_lists_with_forecasts_in_one_call(self) -> None:
        """Each model has its list, labeled; objects on both are named; and
        each listed object has its forecast summary once."""
        self.store(1, [0.9, 0.2])
        self.store(2, [0.8, None])
        found = self.search()

        ranked = {
            r["model"]["name"]: [o["dia_object_id"] for o in r["objects"]]
            for r in found["lists"]
        }
        self.assertEqual(len(found["lists"]), 2)
        self.assertEqual(sorted(ranked.values()), [["1"], ["1", "2"]])
        self.assertEqual(found["on_several_lists"], [{"dia_object_id": "1"}])
        self.assertEqual([f["dia_object_id"] for f in found["forecasts"]], ["1", "2"])
        self.assertEqual(
            found["forecasts"][0]["flux_forecasts"][0]["bands"][0]["peak"]["flux"], 3.0
        )
        self.assertEqual(found["shortened"], [])

    def test_more_objects_than_listed_are_counted_and_linked(self) -> None:
        """With one asked for of three, the note gives the count and a REST
        request that starts at the second."""
        for number in (1, 2, 3):
            self.store(number, [0.1 * number, None])
        found = self.search(limit=1)

        (note,) = found["shortened"]
        self.assertEqual((note["given"], note["total"]), (1, 3))
        rest = urlsplit(note["rest"])
        reply = self.client.get(f"{rest.path}?{rest.query}").json()
        self.assertEqual(
            [o["dia_object_id"] for o in reply["lists"][0]["objects"]], ["2", "1"]
        )

    def test_model_and_sparse_filters_are_passed_on(self) -> None:
        """One model's list can be asked for, sparse light curves included,
        and the REST request for the rest asks the same."""
        for number, score in ((1, 0.9), (2, 0.8)):
            self.store(number, [score, 0.5], sparse=True)
        model = {
            "package_name": self.models[0].package_name,
            "package_version": "2.0.0",
        }
        without = self.search(**model)
        found = self.search(**model, include_sparse=True, limit=1)

        self.assertEqual([r["objects"] for r in without["lists"]], [[]])
        (ranked,) = found["lists"]
        self.assertEqual(ranked["model"]["name"], model["package_name"])
        self.assertEqual([o["dia_object_id"] for o in ranked["objects"]], ["1"])
        rest = urlsplit(found["shortened"][0]["rest"])
        (theirs,) = self.client.get(f"{rest.path}?{rest.query}").json()["lists"]
        self.assertEqual(theirs["model"], ranked["model"])
        self.assertEqual([o["dia_object_id"] for o in theirs["objects"]], ["2"])

    def test_negative_flux_filter_is_passed_on(self) -> None:
        """Objects with only negative flux are counted, ranked when asked
        for with the caveat on each result, and the REST request for the
        rest asks the same."""
        for number, score in ((1, 0.9), (2, 0.8)):
            self.store(number, [score, 0.5], negative=True)
        without = self.search()
        found = self.search(include_negative_flux=True, limit=1)

        self.assertEqual([r["objects"] for r in without["lists"]], [[], []])
        self.assertEqual(
            [r["negative_flux_left_out"] for r in without["lists"]], [2, 2]
        )
        for part in ("classifications", "flux_forecasts"):
            for result in found["forecasts"][0][part]:
                self.assertEqual(
                    [c["code"] for c in result["caveats"]], ["negative_flux_only"]
                )
        rest = urlsplit(found["shortened"][0]["rest"])
        theirs = self.client.get(f"{rest.path}?{rest.query}").json()["lists"]
        self.assertEqual([o["dia_object_id"] for o in theirs[0]["objects"]], ["2"])

    def test_chat_has_its_own_night_limit(self) -> None:
        """The chat's longest period is its own setting, not REST's."""
        self.limit(mcp_max_nights=5, api_max_nights=31)
        body = self.refusal(
            "summarize_model_performance",
            from_night="2026-11-10",
            to_night="2026-11-16",
        )

        self.assertEqual(body["param"], "from_night")

    def test_arguments_are_checked(self) -> None:
        """Each unusable argument is named; a null counts as not given."""
        self.store(1, [0.9, 0.2])
        self.search(limit=None, package_name=None, from_night=None)
        for arguments, code, param in (
            ({"limit": 21}, "invalid_parameter", "limit"),
            ({"limit": 0}, "invalid_parameter", "limit"),
            ({"limit": True}, "invalid_parameter", "limit"),
            ({"limit": "5"}, "invalid_parameter", "limit"),
            ({"include_sparse": "yes"}, "invalid_parameter", "include_sparse"),
            (
                {"include_negative_flux": 1},
                "invalid_parameter",
                "include_negative_flux",
            ),
            ({"from_night": "yesterday"}, "invalid_parameter", "from_night"),
            ({"from_night": "2026-01-01"}, "invalid_parameter", "from_night"),
            ({"package_name": ""}, "invalid_parameter", "package_name"),
            ({"class": None}, "invalid_parameter", "class"),
            ({"class": "kilonova"}, "invalid_parameter", "class"),
            ({"top": 5}, "unsupported_parameter", "top"),
        ):
            with self.subTest(arguments):
                body = self.refusal(
                    "find_top_objects_for_class", **{"class": "SNIIn", **arguments}
                )
                self.assertEqual((body["code"], body["param"]), (code, param))
                self.assertIs(body["retryable"], False)
        self.assertEqual(body["api_status"], "preview")

    def test_largest_answer_stays_within_the_limit(self) -> None:
        """Two disjoint lists of 20, each object with two models' six-band
        forecasts, fit in Claude's 150,000 characters; if summaries must
        go, the lowest-ranked objects lose theirs."""
        for number in range(1, 41):
            first = 0.99 - number / 100
            self.store(10**17 + number, [first, 1 - first], bands="ugrizy")
        found = self.search(limit=20)

        self.assertEqual([len(r["objects"]) for r in found["lists"]], [20, 20])
        self.assertLess(len(to_text(found)), 150_000)

        self.limit(mcp_result_max_characters=60_000)
        less = self.search(limit=20)
        self.assertLess(len(to_text(less)), 60_000)
        self.assertEqual([len(r["objects"]) for r in less["lists"]], [20, 20])
        note = less["shortened"][-1]
        self.assertEqual((note["part"], note["total"]), ("forecasts", 40))
        kept = {f["dia_object_id"] for f in less["forecasts"]}
        ranks = [
            (o["rank"], o["dia_object_id"] in kept)
            for r in less["lists"]
            for o in r["objects"]
        ]
        self.assertLessEqual(
            max(rank for rank, has in ranks if has),
            min(rank for rank, has in ranks if not has),
        )


class OtherToolTests(ToolTestCase):
    """``summarize_model_performance`` and ``describe_seldon``."""

    def test_performance_over_the_default_period(self) -> None:
        """The last 30 nights are reported, with links to the REST routes
        that give all of it."""
        found = self.answer("summarize_model_performance")

        self.assertEqual(
            (found["from_night"], found["to_night"]), ("2026-10-24", "2026-11-22")
        )
        self.assertEqual(len(found["nights"]), 30)
        self.assertIs(found["comparison"]["building"], True)
        for link in found["links"].values():
            parts = urlsplit(link)
            reply = self.client.get(f"{parts.path}?{parts.query}")
            self.assertEqual(reply.status_code, 200, link)

    def test_long_performance_answer_keeps_the_newest_nights(self) -> None:
        """The oldest nights go first, and the link covers them."""
        for day in range(1, 23):
            for broker in range(40):
                IntakeLagCount.objects.create(
                    night=date(2026, 11, day),
                    broker=f"broker-with-a-long-name-{broker}",
                    lag_seconds=1,
                    count=1,
                )
        self.limit(mcp_result_max_characters=20_000)
        found = self.answer("summarize_model_performance", from_night="2026-11-01")

        self.assertEqual(found["nights"][-1]["night"], "2026-11-22")
        (note,) = found["shortened"]
        self.assertEqual(note["total"], 22)
        self.assertIn("from_night=2026-11-01", note["rest"])
        self.assertLess(len(to_text(found)), 20_000)

    def test_description_is_the_rest_one(self) -> None:
        """Both give the same members and values."""
        chat = self.answer("describe_seldon")

        self.assertEqual(chat, get(self.client, "service").json())

    def test_per_request_client_gets_a_complete_result(self) -> None:
        """Under 2026-07-28 the result is marked complete."""
        response = modern(self.client, "tools/call", {"name": "describe_seldon"})

        result = response.json()["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual(result["structuredContent"]["service"], "SELDON")

    def test_database_failure_is_retryable(self) -> None:
        """A lost database is the contract's retryable error."""
        with mock.patch(
            "seldon.mcp.tools.service_description", side_effect=OperationalError("gone")
        ):
            body = self.refusal("describe_seldon")

        self.assertEqual(
            (body["code"], body["retryable"]), ("service_unavailable", True)
        )
        self.assertGreater(body["retry_after_seconds"], 0)
