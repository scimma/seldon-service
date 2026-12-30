"""The four tools a chat assistant can call.

Each answers a question a researcher asks, reads through the functions the
REST routes use and under the same guard, and gives their answer shortened
for a chat (``projection``). The performance tool joins two routes' reads.
The limits in the descriptions are the settings in force.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from django.conf import settings

from seldon.api.errors import ApiError
from seldon.api.guard import INTERNAL_MESSAGE, answer_body, error_body, run_guarded
from seldon.api.parameters import invalid, night_range
from seldon.mcp.projection import fit, left_out, shorten_forecasts
from seldon.read import parse_whole
from seldon.read.class_search import CLASS_SEARCH_NIGHTS, class_search
from seldon.read.forecasts import object_forecasts
from seldon.read.links import site_url
from seldon.read.performance import model_performance
from seldon.read.service import NIGHT_DEFINITION, service_description

logger = logging.getLogger("seldon.mcp")

#: Nights the performance tool covers by default, as the comparison does.
PERFORMANCE_NIGHTS = 30

#: Longest text argument taken; every real name is far shorter.
TEXT_MAX_CHARACTERS = 200

#: Every tool only reads this service's own records.
ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

UNCALIBRATED_NOTE = (
    "Class probabilities are uncalibrated model scores: tell the user so, and "
    "do not present them as the likelihood of the class."
)

SEPARATE_NOTE = (
    "Each model's results stand alone: keep them apart and labeled by model "
    "and version, and never merge, average or re-rank them."
)

Arguments = dict[str, Any]


@dataclass(frozen=True)
class Outcome:
    """How a tool call ended.

    Attributes:
        body: The answer, or the contract's error body.
        code: The error's code, or ``None`` when it was answered.
        results: How many objects or nights the answer holds; ``None`` for
            an error or an answer that is not a list.
    """

    body: dict[str, Any]
    code: str | None = None
    results: int | None = None


@dataclass(frozen=True)
class Tool:
    """A tool.

    Attributes:
        name: Its name.
        title: Its name for people.
        describe: Gives its description, with the limits in force.
        properties: Gives its arguments' schemas, with the limits in force.
        run: Answers a call, given the arguments that are not null.
        required: The arguments a call must have.
    """

    name: str
    title: str
    describe: Callable[[], str]
    properties: Callable[[], dict[str, dict[str, Any]]]
    run: Callable[[Arguments], Outcome]
    required: tuple[str, ...] = ()

    def definition(self) -> dict[str, Any]:
        """Describe the tool as ``tools/list`` does.

        Returns:
            Its name, title, description, input schema and annotations.
        """
        schema: dict[str, Any] = {
            "type": "object",
            "properties": self.properties(),
            "additionalProperties": False,
        }
        if self.required:
            schema["required"] = list(self.required)
        return {
            "name": self.name,
            "title": self.title,
            "description": self.describe(),
            "inputSchema": schema,
            "annotations": {"title": self.title, **ANNOTATIONS},
        }

    def call(self, arguments: Arguments) -> Outcome:
        """Answer a call.

        Args:
            arguments: The arguments, as the client sent them.

        Returns:
            The answer, or the error an assistant can act on.
        """
        try:
            known = self.properties()
            unknown = sorted(set(arguments) - set(known))
            if unknown:
                named = ", ".join(name[:50] for name in unknown[:5])
                raise ApiError(
                    "unsupported_parameter",
                    f"{self.name} has no argument {named}. "
                    f"It has: {', '.join(known) or 'none'}.",
                    params=[name[:50] for name in unknown[:5]],
                )
            given = {k: v for k, v in arguments.items() if v is not None}
            for name in self.required:
                if name not in given:
                    raise invalid(name, "given")
            return self.run(given)
        except ApiError as error:
            return Outcome(error_body(error), error.code)
        except Exception:
            logger.exception("mcp tool %s failed", self.name)
            error = ApiError("internal_error", INTERNAL_MESSAGE)
            return Outcome(error_body(error), error.code)


def _text(arguments: Arguments, name: str) -> str | None:
    """Read a text argument.

    Args:
        arguments: The arguments.
        name: The argument's name.

    Returns:
        The text, or ``None`` when it was not given.

    Raises:
        ApiError: If it is not a text, is empty or is too long.
    """
    value = arguments.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise invalid(name, "a string that is not empty")
    if len(value) > TEXT_MAX_CHARACTERS:
        raise invalid(
            name, f"at most {TEXT_MAX_CHARACTERS} characters", TEXT_MAX_CHARACTERS
        )
    return value


def _period(arguments: Arguments, default_nights: int) -> tuple[date, date]:
    """Read the period arguments.

    Args:
        arguments: The arguments.
        default_nights: How many nights a missing ``from_night`` reaches back.

    Returns:
        The first and last night.

    Raises:
        ApiError: As ``night_range`` does.
    """
    return night_range(
        _text(arguments, "from_night"),
        _text(arguments, "to_night"),
        default_nights,
        settings.API_LIMITS.mcp_max_nights,
    )


def _period_schema(default_nights: int) -> dict[str, dict[str, Any]]:
    """Describe the period arguments.

    Args:
        default_nights: How many nights the period has by default.

    Returns:
        Their schemas.
    """
    most = settings.API_LIMITS.mcp_max_nights
    return {
        "from_night": {
            "type": "string",
            "description": "First night, YYYY-MM-DD. By default the period is "
            f"the last {min(default_nights, most)} nights; it may span at most "
            f"{most}. {NIGHT_DEFINITION}",
        },
        "to_night": {
            "type": "string",
            "description": "Last night, inclusive, YYYY-MM-DD; the current "
            "night by default.",
        },
    }


def _lookup_url(identifiers: list[str]) -> str:
    """Give the REST request that looks objects up.

    Args:
        identifiers: The identifiers; those that are not valid, and those
            beyond one request's maximum, are left out.

    Returns:
        The address.
    """
    valid = [i for i in identifiers if parse_whole(i) is not None]
    most = settings.API_LIMITS.api_lookup_max_objects
    return site_url("/api/v0/forecasts", {"dia_object_ids": ",".join(valid[:most])})


def _rest_of(gone: list[dict[str, Any]]) -> str:
    """Give the REST request for the entries an answer had no room for.

    Args:
        gone: The entries.

    Returns:
        The address.
    """
    return _lookup_url([entry["dia_object_id"] for entry in gone])


def _get_object_forecasts(arguments: Arguments) -> Outcome:
    """Answer ``get_object_forecasts``.

    Args:
        arguments: The arguments.

    Returns:
        One entry per identifier, up to the chat's maximum.

    Raises:
        ApiError: If the identifiers are not a list of strings.
    """
    limits = settings.API_LIMITS
    name = "dia_object_ids"
    inputs = arguments[name]
    if not isinstance(inputs, list) or not inputs:
        raise invalid(name, "a list with at least one diaObjectId")
    if not all(isinstance(i, str) for i in inputs):
        raise invalid(
            name,
            "a list of strings. A diaObjectId sent as a JSON number may already "
            "have been rounded; send the digits in quotes",
        )
    if any(len(i) > TEXT_MAX_CHARACTERS for i in inputs):
        raise invalid(name, "a list of diaObjectIds in decimal digits")
    asked = inputs[: limits.mcp_lookup_max_objects]
    body = answer_body(
        run_guarded(lambda: {"results": object_forecasts(asked, name)}, heavy=True)
    )
    body["results"] = shorten_forecasts(body["results"])
    body["shortened"] = []
    if len(inputs) > len(asked):
        linked = limits.api_lookup_max_objects
        part = (
            f", which covers the next {linked} of them"
            if len(inputs) - len(asked) > linked
            else ""
        )
        body["shortened"].append(
            left_out(
                "results",
                len(asked),
                len(inputs),
                f"A chat lookup answers the first {len(asked)} objects. Call "
                f"again with the others, or use the REST request{part}.",
                _lookup_url(inputs[len(asked) :]),
            )
        )
    body = fit(
        body,
        "results",
        limits.mcp_result_max_characters,
        rest=_rest_of,
        priority=lambda entry: entry["index"],
    )
    return Outcome(body, results=len(body["results"]))


def _find_top_objects(arguments: Arguments) -> Outcome:
    """Answer ``find_top_objects_for_class``.

    Args:
        arguments: The arguments.

    Returns:
        One ranked list per live model and the listed objects' forecasts.

    Raises:
        ApiError: For an argument that cannot be used, or as
            ``class_search`` does.
    """
    limits = settings.API_LIMITS
    limit = arguments.get("limit", limits.mcp_class_search_default)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise invalid("limit", "a whole number, at least 1")
    if limit > limits.mcp_class_search_max:
        most = limits.mcp_class_search_max
        raise invalid("limit", f"at most {most}", most)
    include_sparse = arguments.get("include_sparse", False)
    if not isinstance(include_sparse, bool):
        raise invalid("include_sparse", "true or false")
    include_negative_flux = arguments.get("include_negative_flux", False)
    if not isinstance(include_negative_flux, bool):
        raise invalid("include_negative_flux", "true or false")
    wanted = _text(arguments, "class")
    package_name = _text(arguments, "package_name")
    package_version = _text(arguments, "package_version")
    from_night, to_night = _period(arguments, CLASS_SEARCH_NIGHTS)
    body = answer_body(
        run_guarded(
            lambda: class_search(
                wanted,
                from_night,
                to_night,
                limit,
                package_name=package_name,
                package_version=package_version,
                include_sparse=include_sparse,
                include_negative_flux=include_negative_flux,
            ),
            heavy=True,
        )
    )
    body["forecasts"] = shorten_forecasts(body["forecasts"])
    longest = max((ranked["considered"] for ranked in body["lists"]), default=0)
    body["shortened"] = []
    if longest > limit:
        body["shortened"].append(
            left_out(
                "lists",
                limit,
                longest,
                f"Each list has its first {limit} objects; its `considered` is "
                "how many it could have. The total here is the longest list's.",
                site_url(
                    "/api/v0/class-search",
                    {
                        "class": wanted,
                        "from_night": from_night.isoformat(),
                        "to_night": to_night.isoformat(),
                        "package_name": package_name,
                        "package_version": package_version,
                        "include_sparse": "true" if include_sparse else None,
                        "include_negative_flux": (
                            "true" if include_negative_flux else None
                        ),
                        "limit": limits.api_class_search_default,
                        "offset": limit,
                    },
                ),
            )
        )
    best: dict[str, int] = {}
    for ranked in body["lists"]:
        for entry in ranked["objects"]:
            key = entry["dia_object_id"]
            best[key] = min(entry["rank"], best.get(key, entry["rank"]))
    listed = len(best)
    body = fit(
        body,
        "forecasts",
        limits.mcp_result_max_characters,
        rest=_rest_of,
        priority=lambda entry: best[entry["dia_object_id"]],
    )
    return Outcome(body, results=listed)


def _summarize_performance(arguments: Arguments) -> Outcome:
    """Answer ``summarize_model_performance``.

    Args:
        arguments: The arguments.

    Returns:
        The comparison's figures and the nightly figures of the period.

    Raises:
        ApiError: If the period cannot be used.
    """
    from_night, to_night = _period(arguments, PERFORMANCE_NIGHTS)
    body = answer_body(
        run_guarded(lambda: model_performance(from_night, to_night), heavy=True)
    )
    period = {"from_night": from_night.isoformat(), "to_night": to_night.isoformat()}
    body["links"] = {
        "comparison": site_url("/api/v0/comparison", period),
        "nights": site_url("/api/v0/nights", period),
    }
    body["shortened"] = []
    newest = {n["night"]: i for i, n in enumerate(reversed(body["nights"]))}
    body = fit(
        body,
        "nights",
        settings.API_LIMITS.mcp_result_max_characters,
        rest=lambda gone: site_url(
            "/api/v0/nights",
            {"from_night": gone[0]["night"], "to_night": gone[-1]["night"]},
        ),
        priority=lambda night: newest[night["night"]],
    )
    return Outcome(body, results=len(body["nights"]))


def _describe_seldon(arguments: Arguments) -> Outcome:
    """Answer ``describe_seldon``.

    Args:
        arguments: The arguments; there are none.

    Returns:
        The service's description.
    """
    return Outcome(answer_body(run_guarded(service_description)))


def _forecasts_description() -> str:
    """Describe ``get_object_forecasts``.

    Returns:
        The description.
    """
    return (
        "Get SELDON's supernova class probabilities and flux forecasts for "
        "Rubin objects given by diaObjectId. Use it for questions about one or "
        "a few named objects, such as whether a forecast exists, what the "
        "models say the object is, or when it will peak. Gives one entry per "
        "identifier with a status, each live model's latest class "
        "probabilities, and per band the forecast's peak time and brightness. "
        "When `peak` is null, no peak falls inside the forecast window, and "
        "`edge` gives the brightness at the brightest end, which is not a "
        "peak. `observed` false means that Rubin measurements in that band "
        "were not seen for this object. A status other than `forecast` is "
        "explained in `message`; `no_record` does not mean that the object "
        "does not exist. "
        f"{UNCALIBRATED_NOTE} {SEPARATE_NOTE} Give the user each object's page "
        f"link. Answers at most {settings.API_LIMITS.mcp_lookup_max_objects} "
        "objects at once."
    )


def _search_description() -> str:
    """Describe ``find_top_objects_for_class``.

    Returns:
        The description.
    """
    limits = settings.API_LIMITS
    return (
        "Find the Rubin objects that SELDON's models score highest for a class, "
        "such as the top 10 SNIIn, with their forecasts in the same answer. "
        "Gives one ranked list per live model, by each object's latest scores "
        "in the period, and in `forecasts` one entry per listed object. An "
        "object can be listed although another class is more probable: compare "
        "`probability` with `predicted_class` and say so. A list shorter than "
        "asked for means that there are no more objects. Objects with fewer "
        "observations than the model was trained on are left out and counted "
        "in `sparse_left_out`; those that were always fainter than in Rubin's "
        "reference image, for which the models' answers may mean nothing, in "
        "`negative_flux_left_out`. Models in `not_offering` do not know the class. "
        f"{UNCALIBRATED_NOTE} {SEPARATE_NOTE} The order is not a follow-up "
        "priority. Say which period was searched. Gives "
        f"{limits.mcp_class_search_default} objects per model by default, "
        f"{limits.mcp_class_search_max} at most."
    )


def _performance_description() -> str:
    """Describe ``summarize_model_performance``.

    Returns:
        The description.
    """
    return (
        "Report how SELDON's flux forecasts compared with later measurements, "
        "and how many alerts, forecasts, refusals and failures there were each "
        "night and how fast. Use it for questions about the models or the "
        "service, not about single objects. `comparison` covers at most two "
        "live models; name those in `live_models_left_out` as not compared. "
        "While `building` is true it has no figures, which does not mean that "
        "the forecasts were wrong or missing. It judges flux forecasts only, "
        "never class probabilities. `within_one_sigma` near 0.68 is what "
        "well-stated uncertainties would give. `totals` adds the nights up. "
        "Pass on the caveats: only objects detected again can be compared."
    )


def _description_description() -> str:
    """Describe ``describe_seldon``.

    Returns:
        The description.
    """
    return (
        "Describe SELDON: its live models with their versions and the classes "
        "each knows, the brokers it reads and their cuts, the limits in force, "
        "and `does_not_answer`, the questions it cannot answer and where to go "
        "instead. Use it when asked what SELDON is or can do, to find a "
        "class's exact name, or before telling a user that SELDON has no "
        "answer."
    )


def _forecasts_properties() -> dict[str, dict[str, Any]]:
    """Describe the arguments of ``get_object_forecasts``.

    Returns:
        Their schemas.
    """
    return {
        "dia_object_ids": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "description": "Rubin diaObjectIds, each a string of decimal "
            "digits. Never send them as numbers, which are rounded. The first "
            f"{settings.API_LIMITS.mcp_lookup_max_objects} are answered. To "
            "find one from a TNS name or a sky position, use the SCiMMA "
            "Crossmatch service.",
        }
    }


def _search_properties() -> dict[str, dict[str, Any]]:
    """Describe the arguments of ``find_top_objects_for_class``.

    Returns:
        Their schemas.
    """
    limits = settings.API_LIMITS
    return {
        "class": {
            "type": "string",
            "description": "The class, such as SNIa, SNIIn or TDE, in any letter "
            "case. An unknown one is refused with the known ones.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": limits.mcp_class_search_max,
            "default": limits.mcp_class_search_default,
            "description": "How many objects to list per model.",
        },
        **_period_schema(CLASS_SEARCH_NIGHTS),
        "package_name": {
            "type": "string",
            "description": "Only the model with this `model.name`; all live "
            "models by default.",
        },
        "package_version": {
            "type": "string",
            "description": "Only models with this `model.version`.",
        },
        "include_sparse": {
            "type": "boolean",
            "default": False,
            "description": "Whether to rank scores computed from fewer "
            "observations than the model was trained on too.",
        },
        "include_negative_flux": {
            "type": "boolean",
            "default": False,
            "description": "Whether to rank scores computed from only negative "
            "flux too.",
        },
    }


TOOLS = {
    tool.name: tool
    for tool in (
        Tool(
            "get_object_forecasts",
            "Get forecasts for Rubin objects",
            _forecasts_description,
            _forecasts_properties,
            _get_object_forecasts,
            required=("dia_object_ids",),
        ),
        Tool(
            "find_top_objects_for_class",
            "Find the top objects for a supernova class",
            _search_description,
            _search_properties,
            _find_top_objects,
            required=("class",),
        ),
        Tool(
            "summarize_model_performance",
            "Summarize how the models are doing",
            _performance_description,
            lambda: _period_schema(PERFORMANCE_NIGHTS),
            _summarize_performance,
        ),
        Tool(
            "describe_seldon",
            "Describe SELDON",
            _description_description,
            dict,
            _describe_seldon,
        ),
    )
}


def instructions() -> str:
    """Tell an assistant how to use the server.

    Returns:
        The server instructions.
    """
    return (
        "SELDON runs supernova models on Rubin Observatory transients and keeps "
        "their class probabilities and flux forecasts. For named objects use "
        "get_object_forecasts, for the best candidates of a class "
        "find_top_objects_for_class, for how well forecasts matched later data "
        "summarize_model_performance, and for models, classes, limits and what "
        f"SELDON cannot answer describe_seldon. {UNCALIBRATED_NOTE} "
        f"{SEPARATE_NOTE} Always send diaObjectIds as strings. Pass on the "
        "caveats in an answer, and when `shortened` is not empty, say what was "
        "left out and give its link. SELDON is a preview, does not forecast "
        "photometry a user submits, and does not say what deserves follow-up."
    )
