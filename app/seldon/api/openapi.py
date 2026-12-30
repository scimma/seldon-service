"""Build and serve the API's OpenAPI document.

The document is put together on each request from the routes themselves (their
addresses and declared parameters), the limits in force, and the code tables,
so it cannot fall behind them. Only the prose about each route is written
here, and the response members in ``seldon.api.schemas``.
"""

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import URLPattern, get_resolver

from seldon.api import schemas
from seldon.api.errors import ERROR_CODES
from seldon.api.guard import (
    BUSY_RETRY_AFTER_SECONDS,
    CONTRACT_VERSION,
    api_endpoint,
)
from seldon.api.schemas import Schema
from seldon.api.views import (
    COMPARISON_NIGHTS,
    DEFAULT_LIMIT,
    OBJECT_NIGHTS,
    SUMMARY_NIGHTS,
)
from seldon.read import IDENTIFIER_RULE
from seldon.read.class_search import CLASS_SEARCH_NIGHTS
from seldon.read.links import site_url
from seldon.read.service import DOES_NOT_ANSWER, NIGHT_DEFINITION, PURPOSE

OPENAPI_VERSION = "3.1.0"

#: What the abbreviations of the classes stand for.
CLASS_NAMES = (
    "Among the names: KN is a kilonova, TDE a tidal disruption event, SLSN a "
    "superluminous supernova, PISN a pair-instability supernova, ILOT an "
    "intermediate-luminosity optical transient, and CART a calcium-rich "
    "transient; the others are supernova types."
)

#: Said of each route whose parts can come from different models.
PER_PART = (
    " Parts of this answer can come from different models, so `model` and "
    "`input` are on each part and never in `provenance`."
)


@dataclass(frozen=True)
class Route:
    """What the document says about a route beyond its declaration.

    Attributes:
        summary: One line on what it answers.
        description: What to know before calling it.
        response: The schema of its successful response.
        nights: Nights it covers when the caller names no period.
        page: Gives its default and largest page size.
        codes: The error codes it can answer with, besides those every
            route can.
    """

    summary: str
    description: str
    response: Schema
    nights: int | None = None
    page: Callable[[], tuple[int, int]] = lambda: (
        DEFAULT_LIMIT,
        settings.API_LIMITS.api_page_max,
    )
    codes: Sequence[str] = ()


#: Error codes every route can answer with.
COMMON_CODES = (
    "unsupported_parameter",
    "query_too_expensive",
    "method_not_allowed",
    "service_unavailable",
    "internal_error",
)

ROUTES = {
    "objects": Route(
        "List recently forecast objects, or find one",
        "Lists objects with an outcome stored in the period, newest first. With "
        "`dia_object_id`, searches all history for that object instead; no other "
        "parameter can be given with it.",
        schemas.OBJECTS,
        nights=OBJECT_NIGHTS,
        codes=("invalid_parameter",),
    ),
    "object": Route(
        "Get everything stored for one object",
        "Gives the object's light curve and every model outcome. For a short "
        "answer, or for several objects, use `/forecasts`." + PER_PART,
        schemas.OBJECT,
        codes=("invalid_parameter", "not_found"),
    ),
    "forecast": Route(
        "Get one whole flux forecast",
        "Gives the forecast curve one model head made from one detection. The "
        "`full_curve` links of `/forecasts` lead here. The answer always comes "
        "from one model, which `provenance` names with its input.",
        schemas.FORECAST,
        codes=("invalid_parameter", "not_found"),
    ),
    "comparison": Route(
        "Compare flux forecasts with later measurements",
        "Compares at most the two live models registered last. The period selects "
        "by the night the forecast's detection was observed." + PER_PART,
        schemas.COMPARISON,
        nights=COMPARISON_NIGHTS,
        codes=("invalid_parameter",),
    ),
    "nights": Route(
        "Summarize intake and forecasting per night",
        "Counts alerts, due detections and outcomes, and gives forecast delays.",
        schemas.NIGHTS,
        nights=SUMMARY_NIGHTS,
        codes=("invalid_parameter",),
    ),
    "night": Route(
        "Summarize intake and forecasting for one night",
        "Gives the figures `/nights` gives, for one night.",
        schemas.ONE_NIGHT,
        codes=("invalid_parameter",),
    ),
    "forecasts": Route(
        "Look up the forecasts of one or several objects",
        "Gives exactly one entry per identifier, in the order sent, each with a "
        "`status`. An identifier that cannot be read fails only its own entry; "
        "too many identifiers refuse the whole request. Entries cover the live "
        "models, and retired ones only when no live model has any outcome for "
        "the object. A model with nothing stored for an object is not listed in "
        "its entry; `/service` lists all live models." + PER_PART,
        schemas.FORECASTS,
        codes=("invalid_parameter",),
    ),
    "class_search": Route(
        "Rank objects by the models' scores for a class",
        "Gives one list per live model that knows the class, by each object's "
        "latest scores, and the forecasts of every object listed. The order is "
        "by an uncalibrated model score, not by likelihood or follow-up "
        "priority. Scores computed from too few observations, or from only "
        "negative flux, are left out and counted unless asked for. It answers "
        "`service_unavailable` until the scores are first "
        "built. When no model asked for has scores yet, `lists` is empty and a "
        "caveat says so." + PER_PART,
        schemas.CLASS_SEARCH,
        nights=CLASS_SEARCH_NIGHTS,
        page=lambda: (
            settings.API_LIMITS.api_class_search_default,
            settings.API_LIMITS.api_class_search_max,
        ),
        codes=("invalid_parameter",),
    ),
    "service": Route(
        "Describe the service",
        "Lists the live models and their classes, the brokers and their cuts, "
        "the limits in force, and the questions SELDON does not answer.",
        schemas.SERVICE,
    ),
    "openapi": Route(
        "Get this document",
        "This route alone is outside the response contract: its body is the "
        "OpenAPI document, without `provenance` or `caveats`.",
        {"type": "object", "description": "This document."},
    ),
}


def _parameter(name: str, route: Route) -> Schema:
    """Describe one parameter of a route.

    Args:
        name: The parameter.
        route: The route's documentation.

    Returns:
        The parameter's ``schema``, ``description`` and ``example``, and
        ``required`` when a request must have it.

    Raises:
        KeyError: If the parameter is not described here.
    """
    limits = settings.API_LIMITS
    if name == "limit":
        default, most = route.page()
        what = "objects per model" if route is ROUTES["class_search"] else "entries"
        return {
            "description": f"Most {what} to return: {default} by default, at most "
            f"{most}. A larger number is refused.",
            "schema": {
                "type": "integer",
                "minimum": 0,
                "maximum": most,
                "default": default,
            },
            "example": 10,
        }
    if name in ("from_night", "to_night"):
        nights = min(route.nights or 0, limits.api_max_nights)
        text = {
            "to_night": "The last night, inclusive: the current night by default.",
            "from_night": "The first night. By default the period is the "
            f"{nights} nights that end with `to_night`. A period can span at most "
            f"{limits.api_max_nights} nights.",
        }[name]
        return {
            "description": f"{text} {NIGHT_DEFINITION}",
            "schema": {"type": "string", "format": "date"},
            "example": {"from_night": "2026-11-11", "to_night": "2026-11-14"}[name],
        }
    identifier = {"type": "string", "pattern": "^[0-9]{1,19}$"}
    return {
        "dia_object_id": {
            "description": "Rubin's `diaObjectId`, in decimal digits.",
            "schema": identifier,
            "example": schemas.OBJECT_ID,
        },
        "dia_source_id": {
            "description": "The `diaSourceId` of the detection the forecast was "
            "made from, in decimal digits.",
            "schema": identifier,
            "example": schemas.DETECTION_ID,
        },
        "night_name": {
            "description": f"The night, `YYYY-MM-DD`. {NIGHT_DEFINITION}",
            "schema": {"type": "string", "format": "date"},
            "example": "2026-11-11",
        },
        "dia_object_ids": {
            "description": "The `diaObjectId`s, separated by commas; at most "
            f"{limits.api_lookup_max_objects}. Every item counts and gets an "
            "entry, also one that is repeated, empty or malformed. Spaces "
            "around an item are ignored, and the commas may be percent-encoded. "
            f"An identifier is {IDENTIFIER_RULE}.",
            "schema": {"type": "string"},
            "example": schemas.OBJECT_ID,
            "required": True,
        },
        "class": {
            "description": "The class, in any letter case. Percent-encode a "
            "slash: `SNIb%2Fc`. An unknown class is refused with the list of "
            "known ones, which `/service` gives too. The models do not all know "
            f"the same classes. {CLASS_NAMES}",
            "schema": {"type": "string"},
            "example": "SNIIn",
            "required": True,
        },
        "package_name": {
            "description": "The model's name, as `model.name` gives it."
            + (
                " Without `package_version`, every live version of it is searched; "
                "without either, every live model."
                if route is ROUTES["class_search"]
                else ""
            ),
            "schema": {"type": "string"},
            "example": schemas.MODEL_NAME,
            "required": route is ROUTES["forecast"],
        },
        "package_version": {
            "description": "The model's version, as `model.version` gives it."
            + (
                " Without `package_name`, every live model with this version is "
                "searched."
                if route is ROUTES["class_search"]
                else ""
            ),
            "schema": {"type": "string"},
            "example": schemas.MODEL_VERSION,
            "required": route is ROUTES["forecast"],
        },
        "head": {
            "description": "The model output, as `head` gives it.",
            "schema": {"type": "string"},
            "example": "flux_forecast",
            "required": True,
        },
        "offset": {
            "description": "How many entries to skip, of each list.",
            "schema": {"type": "integer", "minimum": 0, "default": 0},
            "example": 0,
        },
        "include_sparse": {
            "description": "Whether to rank scores computed from fewer "
            "observations than the model was trained on. They are left out and "
            "counted by default.",
            "schema": {"type": "boolean", "default": False},
            "example": False,
        },
        "include_negative_flux": {
            "description": "Whether to rank scores computed from light curves in "
            "which every flux is negative, so that the object was always fainter "
            "than in Rubin's reference image. They are left out and counted by "
            "default, because the models' answers for them may mean nothing.",
            "schema": {"type": "boolean", "default": False},
            "example": False,
        },
    }[name]


def _example(schema: Schema) -> Any:
    """Put an example value together from a schema.

    Args:
        schema: The schema.

    Returns:
        Its own example, or one made of its members' examples, without the
        ``error`` that only an entry that could not be answered has.
    """
    if "$ref" in schema:
        return _example(schemas.COMPONENTS[schema["$ref"].rsplit("/", 1)[1]])
    if "examples" in schema:
        return schema["examples"][0]
    if "anyOf" in schema:
        return _example(schema["anyOf"][0])
    if "items" in schema:
        return [_example(schema["items"])]
    return {
        name: _example(member)
        for name, member in schema.get("properties", {}).items()
        if name != "error"
    }


def routes() -> Iterator[tuple[str, URLPattern]]:
    """List the API's documented routes.

    Yields:
        Each route's path, with parameters in braces, and its URL pattern;
        not the answer to an unknown path.
    """
    for pattern in get_resolver("seldon.api.urls").url_patterns:
        if pattern.callback.parameters is not None:
            path = re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", str(pattern.pattern))
            yield f"/{path}", pattern


def _operation(path: str, pattern: URLPattern) -> dict[str, Any]:
    """Describe a route's GET operation.

    Args:
        path: Its path, with parameters in braces.
        pattern: Its URL pattern.

    Returns:
        The OpenAPI operation.
    """
    route = ROUTES[pattern.name]
    parameters = [
        {"name": name, "in": "path", **_parameter(name, route), "required": True}
        for name in re.findall(r"{(\w+)}", path)
    ] + [
        {"name": name, "in": "query", **_parameter(name, route)}
        for name in pattern.callback.parameters
    ]
    description = route.description
    codes = {*COMMON_CODES, *route.codes}
    if pattern.callback.heavy is not None:
        codes.add("busy")
        which = "" if pattern.name == "class_search" else " with several identifiers"
        description += (
            f" A request{which} is refused with `busy` while "
            f"{settings.API_LIMITS.heavy_request_limit} such requests, class "
            "searches, lookups and chat reports together, are already running."
        )
    responses: dict[str, Any] = {
        "200": {
            "description": route.response["description"],
            "content": {"application/json": {"schema": route.response}},
        }
    }
    if pattern.name != "openapi":
        responses["200"]["content"]["application/json"]["example"] = _example(
            route.response
        )
    by_status: dict[int, list[str]] = {}
    for code in ERROR_CODES:
        if code in codes:
            by_status.setdefault(ERROR_CODES[code].status, []).append(code)
    for status, listed in by_status.items():
        responses[str(status)] = {
            "description": schemas.listed(
                {code: ERROR_CODES[code].meaning for code in listed}
            ),
            "content": {"application/json": {"schema": schemas.ref("Error")}},
        }
        if status == 503:
            responses["503"]["headers"] = {
                "Retry-After": {
                    "description": "Seconds to wait before a retry.",
                    "schema": {"type": "integer"},
                }
            }
    return {
        "operationId": pattern.name,
        "summary": route.summary,
        "description": description,
        "parameters": parameters,
        "responses": responses,
    }


def openapi() -> dict[str, Any]:
    """Build the OpenAPI document for the limits now in force.

    Returns:
        The document.
    """
    limits = settings.API_LIMITS
    seconds = float(settings.API_REQUEST_BUDGET_SECONDS)
    about = [
        PURPOSE,
        "**Preview.** The API is a preview: any part of it can change between "
        "releases. It is public and read-only, and needs no sign-in.",
        f"**Responses.** Every route but `/openapi.json` follows version "
        f"{CONTRACT_VERSION} of the SCiMMA Agent Response Contract "
        "(https://github.com/scimma/agent-response-contract). Branch on `code` "
        "and `status`, never on `message`. Ignore members you do not know. "
        "Rubin identifiers are decimal strings, because they are too large for "
        "a JavaScript number.",
        "**Caveats.** A caveat is given once, on the part it qualifies, and is not "
        "repeated on the parts around it. Read the `caveats` of every part you "
        "use: the answer, each list or entry, and each model result. An empty "
        "list on the answer does not mean that its parts have none.",
        "**Scores.** Every class probability is marked `uncalibrated`: it is a "
        "model score, not a likelihood.",
        f"**Limits.** A request may run for {seconds:g} seconds. A lookup holds at "
        f"most {limits.api_lookup_max_objects} objects, a period at most "
        f"{limits.api_max_nights} nights. At most {limits.heavy_request_limit} "
        "class searches, lookups of several objects and chat lookups or reports "
        f"run at once, for all callers together; over that the answer is `busy`, with "
        f"{BUSY_RETRY_AFTER_SECONDS} seconds to wait. An unknown parameter is "
        "refused by name. The web server in front of the API also limits "
        "requests per address. Its `429` answer is outside the contract and has no "
        "JSON body; wait a few seconds, then retry more slowly.",
        "**Does not answer.**\n"
        + "\n".join(f"- {statement}" for statement in DOES_NOT_ANSWER),
    ]
    return {
        "openapi": OPENAPI_VERSION,
        "info": {
            "title": "SELDON API",
            "version": settings.APP_VERSION,
            "summary": "Supernova forecasts for Rubin transients (preview).",
            "description": "\n\n".join(about),
        },
        "servers": [{"url": site_url("/api/v0")}],
        "paths": {
            path: {"get": _operation(path, pattern)} for path, pattern in routes()
        },
        "components": {"schemas": schemas.COMPONENTS},
    }


@api_endpoint()
def openapi_document(request: HttpRequest) -> HttpResponse:
    """Serve the OpenAPI document.

    Args:
        request: The request.

    Returns:
        The document.
    """
    return JsonResponse(openapi())
