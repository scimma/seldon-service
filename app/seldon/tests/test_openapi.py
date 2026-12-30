"""Tests that the OpenAPI document is complete, in both directions.

Real responses are checked against the published schemas, so a member that is
undocumented, missing or of another type fails here. These need the compose
``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

import re
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import get_resolver
from seldon_model_contract import OutputKind
from seldon_model_contract.vocabulary import CaveatCode, RefusalCode

from seldon.api.errors import ERROR_CODES
from seldon.comparison.refresh import refresh_all
from seldon.config.api import ApiSettings
from seldon.models import Detection, LightCurvePoint, ModelDeployment, RubinObject
from seldon.read.caveats import SERVICE_CAVEATS
from seldon.read.class_store import refresh_class_scores
from seldon.read.forecasts import STATUSES
from seldon.read.night_store import summarize_nights
from seldon.tests.test_alert_report import (
    CLASSES,
    FLUX,
    REFERENCE,
    at,
    make_deployment,
    make_detection,
    make_outcome,
)
from seldon.tests.test_api import BIG_ID, ApiTestCase, get
from seldon.tests.test_read_comparison import (
    forecast_same_detection,
    make_forecast,
    observe,
)
from seldon.tests.test_read_forecasts import flux_payload

JSON_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "null": type(None),
}


def is_type(value: Any, name: str) -> bool:
    """Say whether a value has a JSON type.

    Args:
        value: The value.
        name: The JSON Schema type name.

    Returns:
        Whether it does; ``true`` and ``false`` are not numbers.
    """
    if isinstance(value, bool):
        return name == "boolean"
    return isinstance(value, JSON_TYPES[name])


def problems(
    schema: dict[str, Any], value: Any, shared: dict[str, Any], where: str = "$"
) -> list[str]:
    """Check a value against the part of JSON Schema the document uses.

    Args:
        schema: The schema.
        value: The value.
        shared: The document's shared schemas.
        where: The value's place, for the messages.

    Returns:
        What is wrong; a member the schema does not name counts.
    """
    if "$ref" in schema:
        return problems(shared[schema["$ref"].rsplit("/", 1)[1]], value, shared, where)
    if "anyOf" in schema:
        tried = [problems(s, value, shared, where) for s in schema["anyOf"]]
        return min(tried, key=len)
    kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if not any(is_type(value, kind) for kind in kinds):
        return [f"{where}: {value!r} is not {kinds}"]
    if value is None:
        return []
    if value not in schema.get("enum", [value]):
        return [f"{where}: {value!r} is not in {schema['enum']}"]
    if value != schema.get("const", value):
        return [f"{where}: {value!r} is not {schema['const']!r}"]
    found = []
    if isinstance(value, list):
        for index, item in enumerate(value):
            found += problems(schema["items"], item, shared, f"{where}[{index}]")
    if isinstance(value, dict):
        members = schema.get("properties", {})
        others = schema.get("additionalProperties")
        found += [
            f"{where}.{n} is missing"
            for n in schema.get("required", ())
            if n not in value
        ]
        for name, item in value.items():
            if name in members:
                found += problems(members[name], item, shared, f"{where}.{name}")
            elif others is None:
                found.append(f"{where}.{name} is not documented")
            elif others is not True:
                found += problems(others, item, shared, f"{where}.{name}")
    return found


def walk(node: Any) -> Iterator[dict[str, Any]]:
    """Visit every JSON object in the document.

    Args:
        node: Where to start.

    Yields:
        Each object.
    """
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


class DocumentTests(TestCase):
    """The document itself."""

    def document(self) -> dict[str, Any]:
        """Fetch the document.

        Returns:
            It, parsed.
        """
        response = get(self.client, "openapi.json")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_every_route_and_parameter_is_described(self) -> None:
        """Each URL pattern is a path of the document with exactly the
        parameters it accepts, all with descriptions and examples."""
        paths = self.document()["paths"]
        patterns = {
            "/" + re.sub(r"<str:(\w+)>", r"{\1}", str(p.pattern)): p.callback
            for p in get_resolver("seldon.api.urls").url_patterns
            if p.name != "not_found"
        }

        self.assertEqual(set(paths), set(patterns))
        self.assertEqual(len(paths), 10)
        for path, callback in patterns.items():
            with self.subTest(path=path):
                operation = paths[path]["get"]
                self.assertTrue(operation["summary"])
                self.assertTrue(operation["description"])
                given = {
                    where: [
                        p["name"] for p in operation["parameters"] if p["in"] == where
                    ]
                    for where in ("query", "path")
                }
                self.assertEqual(given["query"], list(callback.parameters))
                self.assertEqual(given["path"], re.findall(r"{(\w+)}", path))
                for parameter in operation["parameters"]:
                    self.assertTrue(parameter["description"])
                    self.assertIn("example", parameter)

    def test_every_code_is_listed(self) -> None:
        """Every status, error code, caveat code, refusal code and output
        kind the service knows is in the document."""
        document = self.document()
        shared = document["components"]["schemas"]
        error_code = shared["Error"]["properties"]["code"]
        caveat_code = shared["Caveat"]["properties"]["code"]["description"]
        status = shared["ObjectForecasts"]["properties"]["status"]
        refusal = shared["Unsuccessful"]["properties"]["code"]["description"]

        self.assertEqual(set(error_code["enum"]), set(ERROR_CODES))
        self.assertEqual(set(status["enum"]), set(STATUSES))
        for codes, text in (
            (ERROR_CODES, error_code["description"]),
            (STATUSES, status["description"]),
            ([*SERVICE_CAVEATS, *(c.value for c in CaveatCode)], caveat_code),
            ([c.value for c in RefusalCode], refusal),
        ):
            for code in codes:
                self.assertIn(f"`{code}`", text)
        enums = [node["enum"] for node in walk(document) if "enum" in node]
        self.assertIn([kind.value for kind in OutputKind], enums)

    def test_every_member_has_a_description(self) -> None:
        """No schema leaves a member unexplained."""
        for node in walk(self.document()):
            for name, member in (node.get("properties") or {}).items():
                if "$ref" not in member and "anyOf" not in member:
                    with self.subTest(member=name):
                        self.assertTrue(member.get("description"))

    def test_examples_fit_their_schemas(self) -> None:
        """Each route's example is a valid response."""
        document = self.document()
        for path, item in document["paths"].items():
            if path == "/openapi.json":
                continue
            content = item["get"]["responses"]["200"]["content"]["application/json"]
            with self.subTest(path=path):
                self.assertEqual(
                    problems(
                        content["schema"],
                        content["example"],
                        document["components"]["schemas"],
                    ),
                    [],
                )

    def test_examples_give_a_caveat_only_where_it_belongs(self) -> None:
        """A result's caveat is not repeated on its entry, its list or the
        answer, as in real answers."""
        paths = self.document()["paths"]
        lookup, search = (
            paths[path]["get"]["responses"]["200"]["content"]["application/json"][
                "example"
            ]
            for path in ("/forecasts", "/class-search")
        )
        entry = lookup["results"][0]
        for outer in (lookup, entry, search["lists"][0]):
            self.assertEqual(outer["caveats"], [])
        self.assertEqual(
            [c["code"] for c in search["caveats"]], ["uncalibrated_ranking"]
        )
        for part in (entry["classifications"][0], search["lists"][0]["objects"][0]):
            self.assertEqual(part["caveats"][0]["code"], "sparse_light_curve")

    def test_limits_follow_the_settings(self) -> None:
        """Changing a cap changes the number in the document."""
        settings = ApiSettings(
            api_lookup_max_objects=37,
            api_class_search_max=43,
            api_max_nights=29,
            api_page_max=211,
            heavy_request_limit=7,
            public_base_url="https://seldon.example.org",
        )
        with override_settings(API_LIMITS=settings):
            document = self.document()

        paths = document["paths"]

        def parameter(path: str, name: str) -> dict[str, Any]:
            (found,) = [
                p for p in paths[path]["get"]["parameters"] if p["name"] == name
            ]
            return found

        self.assertIn(
            "at most 37", parameter("/forecasts", "dia_object_ids")["description"]
        )
        self.assertEqual(parameter("/class-search", "limit")["schema"]["maximum"], 43)
        self.assertEqual(parameter("/objects", "limit")["schema"]["maximum"], 211)
        self.assertIn(
            "at most 29 nights", parameter("/nights", "from_night")["description"]
        )
        self.assertIn("while 7 such", paths["/class-search"]["get"]["description"])
        self.assertEqual(
            document["servers"], [{"url": "https://seldon.example.org/api/v0"}]
        )

    def test_status_is_a_preview(self) -> None:
        """The document says that the API is a preview."""
        self.assertIn("preview", self.document()["info"]["description"])


class ResponseTests(ApiTestCase):
    """Every route's real answers fit the published schemas."""

    def assert_documented(
        self, route: str, path: str, status: int = 200, **params: str
    ) -> dict[str, Any]:
        """Check one answer against the document.

        Args:
            route: The route's path in the document.
            path: The path to request.
            status: The HTTP status expected.
            **params: Query parameters.

        Returns:
            The answer.
        """
        document = get(self.client, "openapi.json").json()
        response: HttpResponse = get(self.client, path, **params)
        self.assertEqual(response.status_code, status, response.content)
        described = document["paths"][route]["get"]["responses"][str(status)]
        body = response.json()
        self.assertEqual(
            problems(
                described["content"]["application/json"]["schema"],
                body,
                document["components"]["schemas"],
            ),
            [],
        )
        return body

    def test_objects(self) -> None:
        """A page, a search, and an object with a product of each kind, a
        refusal, a failure and a detection without an outcome."""
        obj = RubinObject.objects.get(dia_object_id=BIG_ID)
        obj.qualifying_detection = obj.detections.first()
        obj.qualifying_broker = "fink"
        obj.save()
        late = make_detection(obj, 13, at("2026-11-13 15:00:00"))
        make_detection(obj, 14, at("2026-11-13 16:00:00"), state=Detection.State.MISSED)
        make_outcome(
            late,
            ModelDeployment.objects.get(package_version="1.0.0"),
            FLUX,
            "failure",
            at("2026-11-13 17:00:00"),
        )

        self.assert_documented(
            "/objects", "objects", from_night="2026-11-10", to_night="2026-11-14"
        )
        self.assert_documented("/objects", "objects", dia_object_id=str(BIG_ID))
        body = self.assert_documented("/objects/{dia_object_id}", f"objects/{BIG_ID}")
        kinds = {o["kind"] for s in body["series"] for o in s["outcomes"]}
        self.assertEqual(kinds, {"product", "refusal", "failure"})
        self.assertTrue(body["unresolved_detections"])

    def test_one_forecast(self) -> None:
        """A flux forecast's whole curve."""
        self.assert_documented(
            "/objects/{dia_object_id}/forecasts/{dia_source_id}",
            f"objects/{BIG_ID}/forecasts/11",
            package_name=REFERENCE,
            package_version="1.0.0",
            head=FLUX,
        )

    def test_nights(self) -> None:
        """Nights before and after their figures are stored."""
        period = {"from_night": "2026-11-12", "to_night": "2026-11-14"}
        self.assert_documented("/nights", "nights", **period)
        summarize_nights(at("2026-11-16 08:00:00"), timedelta.max)
        body = self.assert_documented("/nights", "nights", **period)
        self.assertTrue(body["nights"][1]["heads"])
        self.assertTrue(body["nights"][1]["latency"])
        self.assert_documented("/nights/{night_name}", "nights/2026-11-13")

    def test_comparison(self) -> None:
        """Before it is built, and with two compared models."""
        period = {"from_night": "2025-11-15", "to_night": "2025-11-25"}
        self.assert_documented("/comparison", "comparison", **period)
        ModelDeployment.objects.update(retired_at=at("2026-11-14 00:00:00"))
        older = make_deployment("3.0.0")
        newer = make_deployment("3.1.0")
        make_forecast(
            9020, 920, older, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        forecast_same_detection(920, newer, 104.0, 10.0)
        observe(9020, 61001.0, 110.0)
        refresh_all(at("2026-11-16 08:00:00"))
        body = self.assert_documented("/comparison", "comparison", **period)
        self.assertTrue(body["rows"])
        self.assertTrue(body["head_to_head"]["bands"])

    def test_forecasts_and_class_search(self) -> None:
        """Entries of every status, with peaks, edges and refusals, and a
        search with a model that lacks the class and one without scores."""
        live = ModelDeployment.objects.get(package_version="2.0.0")
        first = RubinObject.objects.get(dia_object_id=BIG_ID).detections.get(
            dia_source_id=11
        )
        make_outcome(
            first,
            live,
            FLUX,
            "product",
            at("2026-11-13 16:00:00"),
            payload=flux_payload(r=[1.0, 3.0, 2.0], g=[-3.0, -2.0, -1.0]),
        )
        LightCurvePoint.objects.create(
            dia_object_id=BIG_ID, observed_mjd=61000.0, band="r", flux=9.0, flux_err=1.0
        )
        waiting = RubinObject.objects.create(dia_object_id=3)
        due = make_detection(waiting, 31, at("2026-11-13 13:00:00"))
        make_outcome(due, live, CLASSES, "due", at("2026-11-13 16:00:00"))
        waiting.qualifying_detection = due
        waiting.qualifying_broker = "fink"
        waiting.save()
        RubinObject.objects.create(dia_object_id=4)
        refused = RubinObject.objects.get(dia_object_id=2002)
        refused.qualifying_detection = refused.detections.get()
        refused.qualifying_broker = "fink"
        refused.save()
        refused.detections.update(light_curve_released_at=at("2026-11-02 00:00:00"))
        other = make_deployment("5.0.0")
        make_outcome(
            first,
            other,
            CLASSES,
            "product",
            at("2026-11-13 16:00:00"),
            payload={"probabilities": {"TDE": 1.0}},
        )
        ModelDeployment.objects.filter(pk=make_deployment("6.0.0").pk).update(
            declaration={
                "heads": [{"name": CLASSES, "output_kind": "class_probabilities"}]
            }
        )

        looked_up = self.assert_documented(
            "/forecasts", "forecasts", dia_object_ids=f"{BIG_ID},2002,3,4,5,x"
        )
        self.assertEqual(
            {entry["status"] for entry in looked_up["results"]}, set(STATUSES)
        )

        period = {"from_night": "2026-11-10", "to_night": "2026-11-14"}
        self.assert_documented(
            "/class-search", "class-search", 503, **{"class": "SNIa"}, **period
        )
        refresh_class_scores(at("2026-11-16 08:00:00"), timedelta(seconds=60))
        found = self.assert_documented(
            "/class-search", "class-search", **{"class": "SNIa"}, **period
        )
        self.assertTrue(found["lists"][0]["objects"])
        self.assertTrue(found["not_offering"])
        self.assertTrue(found["without_scores"])
        self.assert_documented(
            "/class-search", "class-search", 400, **{"class": "nonesuch"}, **period
        )
        self.assert_documented(
            "/class-search",
            "class-search",
            400,
            package_name="nonesuch",
            **{"class": "SNIa"},
            **period,
        )

    @override_settings(API_LIMITS=ApiSettings(described_brokers="fink,babamul"))
    def test_service(self) -> None:
        """The description with models, heads and brokers."""
        ModelDeployment.objects.filter(package_version="2.0.0").update(
            declaration={
                "heads": [
                    {"name": CLASSES, "output_kind": "class_probabilities"},
                    {"name": FLUX, "output_kind": "flux_series"},
                ]
            }
        )

        self.assert_documented("/service", "service")

    def test_refusals(self) -> None:
        """A refused parameter, several of them, and a missing object."""
        self.assert_documented("/objects", "objects", 400, nonesuch="1")
        self.assert_documented("/objects", "objects", 400, nonesuch="1", other="2")
        self.assert_documented("/objects", "objects", 400, limit="100000")
        missing = self.assert_documented("/objects/{dia_object_id}", "objects/77", 404)
        self.assertEqual(missing["param"], "dia_object_id")
        self.assertNotIn("param", get(self.client, "nonesuch").json())
