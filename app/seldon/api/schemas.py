"""The members of every API response, as JSON Schemas.

``seldon.api.openapi`` publishes them. Each leaf says what the member means,
with its unit, and gives an example value, from which the document's example
responses are put together. The tests check real responses against these
schemas, so a member added to a response must be added here.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from seldon_model_contract import OutputKind
from seldon_model_contract.vocabulary import RefusalCode

from seldon.api.errors import ERROR_CODES
from seldon.api.guard import API_STATUS, CONTRACT_VERSION
from seldon.config.api import BROKER_NAMES
from seldon.domain.intake.delivery import BrokerRole
from seldon.models import Detection, OutcomeClaim
from seldon.read import FLUX_UNIT, IDENTIFIER_RULE
from seldon.read.caveats import MESSAGES, SERVICE_CAVEATS
from seldon.read.class_search import RANKING_CAVEAT
from seldon.read.forecasts import STATUSES

Schema = dict[str, Any]

#: The object, detection and model of the examples.
OBJECT_ID = "170019696011640884"
DETECTION_ID = "170019696011640885"
MODEL_NAME = "seldon-reference-model"
MODEL_VERSION = "2.1.0"

UTC_TIME = "ISO 8601 with its UTC offset"


def leaf(kind: str, description: str, example: Any, **more: Any) -> Schema:
    """Describe a member that holds one value.

    Args:
        kind: Its JSON type.
        description: What it means, with its unit.
        example: An example value.
        **more: Further schema keywords, such as ``enum``.

    Returns:
        The schema.
    """
    return {"type": kind, "description": description, "examples": [example], **more}


def text(description: str, example: str, **more: Any) -> Schema:
    """Describe a text member; see :func:`leaf`."""
    return leaf("string", description, example, **more)


def number(description: str, example: float, **more: Any) -> Schema:
    """Describe a numeric member; see :func:`leaf`."""
    return leaf("number", description, example, **more)


def whole(description: str, example: int = 1, **more: Any) -> Schema:
    """Describe a whole-number member; see :func:`leaf`."""
    return leaf("integer", description, example, **more)


def flag(description: str, example: bool = False) -> Schema:
    """Describe a true-or-false member; see :func:`leaf`."""
    return leaf("boolean", description, example)


def nullable(schema: Schema) -> Schema:
    """Let a member be ``null`` too.

    Args:
        schema: The member's schema.

    Returns:
        A schema that also accepts ``null``.
    """
    if "$ref" in schema:
        return {"anyOf": [schema, {"type": "null"}]}
    more = {"enum": [*schema["enum"], None]} if "enum" in schema else {}
    return {**schema, "type": [schema["type"], "null"], **more}


def items(description: str, schema: Schema, **more: Any) -> Schema:
    """Describe a list.

    Args:
        description: What it holds and in what order.
        schema: The schema of one element.
        **more: Further schema keywords, such as ``examples``.

    Returns:
        The schema.
    """
    return {"type": "array", "description": description, "items": schema, **more}


def by_name(description: str, schema: Schema, example: Mapping[str, Any]) -> Schema:
    """Describe an object whose keys are data, such as class names.

    Args:
        description: What the keys and values are.
        schema: The schema of a value.
        example: An example.

    Returns:
        The schema.
    """
    return {
        "type": "object",
        "description": description,
        "additionalProperties": schema,
        "examples": [dict(example)],
    }


def record(
    description: str, members: Mapping[str, Schema], optional: Iterable[str] = ()
) -> Schema:
    """Describe an object with fixed members.

    Args:
        description: What the object is.
        members: The schema of each member.
        optional: The members that can be absent.

    Returns:
        The schema.
    """
    left_out = set(optional)
    return {
        "type": "object",
        "description": description,
        "properties": dict(members),
        "required": [name for name in members if name not in left_out],
    }


def ref(name: str) -> Schema:
    """Point to a shared schema.

    Args:
        name: A key of ``COMPONENTS``.

    Returns:
        The reference.
    """
    return {"$ref": f"#/components/schemas/{name}"}


def listed(meanings: Mapping[str, str]) -> str:
    """Write a code table as text.

    Args:
        meanings: Each code and its meaning.

    Returns:
        A Markdown list.
    """
    return "\n".join(f"- `{code}`: {meaning}" for code, meaning in meanings.items())


#: Every caveat code this release knows, and its meaning.
CAVEAT_CODES = SERVICE_CAVEATS | {code: m[1] for code, m in MESSAGES.items()}

DIA_OBJECT_ID = text("Rubin's `diaObjectId`, as a decimal string.", OBJECT_ID)
DIA_SOURCE_ID = text(
    "Rubin's `diaSourceId` of the detection, as a decimal string.", DETECTION_ID
)
OBSERVED_MJD = number("When it was observed: MJD in days, TAI scale.", 61356.2)
OBSERVED_UTC = text(f"When it was observed, {UTC_TIME}.", "2026-11-12T04:47:23+00:00")
NIGHT = text(
    "The night, `YYYY-MM-DD`. A night runs from 12:00 UTC to 12:00 UTC and is "
    "named by the date it starts on.",
    "2026-11-11",
)
BAND = text("The filter band; `lsst` has u, g, r, i, z and y.", "r")
SURVEY = text("The survey the band belongs to; Rubin's own is `lsst`.", "lsst")
FLUX_UNIT_MEMBER = text(
    "The unit of every flux in this part.", FLUX_UNIT, const=FLUX_UNIT
)
ZERO_POINT = number("AB magnitude of a flux of 1 in the flux unit.", 31.4)
BROKERS = items(
    "The brokers that delivered the detection, by name.", text("A broker.", "fink")
)
CALIBRATION = text(
    "Whether the probability or score beside it comes from a model with a "
    "published calibration for this kind of input. `uncalibrated` means it is "
    "a model score, not a likelihood.",
    "uncalibrated",
    enum=["calibrated", "uncalibrated"],
)
HEAD = text(
    "The model output it came from; a model can have several.", "classification"
)
PACKAGE = {
    "package_name": text(
        "The model package's name, the same as `model.name`.", MODEL_NAME
    ),
    "package_version": text(
        "The model package's version, the same as `model.version`.", MODEL_VERSION
    ),
}
DEPLOYMENT = text(
    "The model's name and version in one text.", f"{MODEL_NAME} {MODEL_VERSION}"
)
PROBABILITIES = by_name(
    "Class name to the model's probability for it (0 to 1).",
    {"type": "number", "description": "Probability, 0 to 1."},
    {"SNIa": 0.55, "SNIIn": 0.4, "SLSN": 0.05},
)
CAVEATS = items("What qualifies this part; empty when nothing does.", ref("Caveat"))
#: For a part with parts of its own, whose caveats are not repeated on it.
OUTER_CAVEATS = items(
    "What qualifies this part as a whole; empty when nothing does. The caveats "
    "of the parts inside it are only on those.",
    ref("Caveat"),
    examples=[[]],
)
OUTPUT_KIND = text(
    "What kind of result the head gives.",
    "class_probabilities",
    enum=[kind.value for kind in OutputKind],
)
FROM_NIGHT = NIGHT | {"description": "The first night covered, `YYYY-MM-DD`."}
TO_NIGHT = NIGHT | {
    "description": "The last night covered, inclusive, `YYYY-MM-DD`.",
    "examples": ["2026-11-14"],
}
LIMIT = whole("The most entries this page can hold.", 10)
OFFSET = whole("How many entries were skipped before this page.", 0)
REFUSAL_CODE = (
    "Why the model gave no result. Known codes: "
    + ", ".join(f"`{code.value}`" for code in RefusalCode)
    + ". A model package can add its own."
)
COUNT_BY_BROKER = by_name(
    "Broker name to how many alerts it delivered.",
    {"type": "integer", "description": "Number of alerts."},
    {"fink": 412, "lasair": 388},
)

#: Members that name the model behind a part and its input.
SOURCE = {"model": ref("Model"), "input": ref("Input")}

#: Members that say which detection a part belongs to.
DETECTION = {
    "dia_source_id": DIA_SOURCE_ID,
    "observed_mjd": OBSERVED_MJD,
    "observed_utc": OBSERVED_UTC,
    "night": NIGHT,
    "brokers": BROKERS,
}

#: Members that say which model result a part of a lookup entry is.
PART = SOURCE | {
    "retired": flag("Whether the model release is no longer in use."),
    "head": HEAD,
    "observed_utc": OBSERVED_UTC,
    "night": NIGHT,
}

#: A forecast flux at one time.
BRIGHTNESS = {
    "mjd": number("The time: MJD in days, TAI scale.", 61364.2),
    "utc": text(f"The time, {UTC_TIME}.", "2026-11-20T04:47:23+00:00"),
    "flux": number("Forecast flux in nJy.", 3631.0),
    "ab_magnitude": nullable(
        number(
            "The flux as an AB magnitude; `null` when the flux is not " "positive.",
            22.5,
        )
    ),
}

COMPONENTS: dict[str, Schema] = {
    "Error": record(
        "Why a request was refused or failed.",
        {
            "api_status": text("The API's status.", API_STATUS, const=API_STATUS),
            "code": text(
                "The reason, for a program to branch on.\n\n"
                + listed(
                    {
                        code: f"HTTP {known.status}. {known.meaning}"
                        for code, known in ERROR_CODES.items()
                    }
                ),
                "invalid_parameter",
                enum=list(ERROR_CODES),
            ),
            "message": text(
                "The reason, for a person. Its wording can change.",
                "class must be given and not empty.",
            ),
            "retryable": flag("Whether the same request can succeed later unchanged."),
            "param": text("The one parameter at fault.", "class"),
            "params": items(
                "The parameters at fault, when there are several.",
                text("A parameter.", "from_night"),
            ),
            "retry_after_seconds": whole(
                "Seconds to wait before a retry, the same as `Retry-After`.", 5
            ),
            "maximum": whole(
                "The largest number, page or period (in nights) allowed, when the "
                "parameter at fault exceeded it.",
                100,
            ),
            "known_classes": items(
                "The classes the live models know, when `class` is none of them.",
                text("A class.", "SNIa"),
            ),
            "live_models": items(
                "The models that can be named, when the one named is not live.",
                ref("Model"),
            ),
        },
        optional=(
            "param",
            "params",
            "retry_after_seconds",
            "maximum",
            "known_classes",
            "live_models",
        ),
    ),
    "Caveat": record(
        "Something to keep in mind when reading the answer.",
        {
            "code": text(
                "What kind of caveat it is. A model package can attach a code "
                "that is not listed here; keep it as given.\n\n" + listed(CAVEAT_CODES),
                "sparse_light_curve",
            ),
            "message": text(
                "The caveat, for a person.",
                "The model used 6 observations; it was trained on light curves "
                "with at least 8.",
            ),
            "detail": {
                "type": "object",
                "description": "Facts behind the caveat; the keys depend on the code.",
                "additionalProperties": True,
                "examples": [{"n_observations": 6, "min_points": 8}],
            },
        },
    ),
    "Model": record(
        "The model release behind a result.",
        {
            "name": text("The model package's name.", MODEL_NAME),
            "version": text("The package's version.", MODEL_VERSION),
        },
    ),
    "Input": record(
        "What the model was run on.",
        {
            "source": text(
                "Where the data came from: alerts the service subscribes to.",
                "alert_stream",
                const="alert_stream",
            ),
            "detection_id": text(
                "The `diaSourceId` of the detection whose alert the model was "
                "run on, as a decimal string. Absent from a figure that sums up "
                "many alerts.",
                DETECTION_ID,
            ),
            "brokers": BROKERS,
        },
        optional=("detection_id", "brokers"),
    ),
    "QualifyingEvent": record(
        "The delivery that made the object due for forecasts. The scores are "
        "the named broker's, not SELDON's.",
        {
            "dia_source_id": DIA_SOURCE_ID,
            "broker": text("The broker whose scores qualified the object.", "fink"),
            "reliability_score": nullable(
                number("The broker's score that the detection is real, 0 to 1.", 0.97)
            ),
            "sn_like_score": nullable(
                number("The broker's supernova-likeness score, 0 to 1.", 0.83)
            ),
            "reliability_cut": nullable(
                number("The lowest reliability score that qualified then.", 0.6)
            ),
            "sn_like_threshold": nullable(
                number("The lowest supernova-likeness score that qualified then.", 0.5)
            ),
            "qualified_at": nullable(
                text(f"When it qualified, {UTC_TIME}.", "2026-11-12T05:02:11+00:00")
            ),
            "calibration": CALIBRATION,
        },
        optional=("qualified_at",),
    ),
    "FluxSeries": record(
        "A flux forecast as aligned lists: element i of each list belongs together.",
        {
            "times": items(
                "Forecast times.", number("MJD in days, TAI scale.", 61356.2)
            ),
            "bands": items(
                "The band of each value.",
                {
                    "type": ["array", "string"],
                    "description": "A `[survey, band]` pair; a forecast stored "
                    "by an old release can hold the band alone.",
                    "items": text("The survey, then the band.", "lsst"),
                    "examples": [["lsst", "r"]],
                },
            ),
            "flux": items("Forecast flux.", number("Flux in nJy.", 1450.0)),
            "flux_err": items(
                "Forecast uncertainty.", number("One standard deviation in nJy.", 95.0)
            ),
            "zero_point": ZERO_POINT,
            "payload_zero_point": number(
                "AB magnitude of a flux of 1 as the model returned it, before the "
                "conversion to nJy.",
                27.5,
            ),
        },
    ),
    "Brightness": record("A forecast flux at one time.", BRIGHTNESS),
    "BandSummary": record(
        "Where one band's forecast is brightest. Exactly one of `peak` and "
        "`edge` is given. The curve `full_curve` links to has the "
        "uncertainties.",
        {
            "survey": SURVEY,
            "band": BAND,
            "observed": flag(
                "Whether the object has a stored measurement in this band.", True
            ),
            "window_start_utc": text(
                f"The forecast's first time, {UTC_TIME}.", "2026-11-12T04:47:23+00:00"
            ),
            "window_end_utc": text(
                f"The forecast's last time, {UTC_TIME}.", "2026-12-12T04:47:23+00:00"
            ),
            "peak": {
                "description": "The predicted peak, when the maximum falls inside "
                "the window; otherwise `null`. The window starts before the latest "
                "observation, so the peak can be in the past. It can also be far "
                "too faint to observe: check `ab_magnitude`.",
                **nullable(ref("Brightness")),
            },
            "edge": {
                **nullable(
                    record(
                        "When no peak falls inside the window: the end of the "
                        "window at which the forecast is brightest. It is not a "
                        "predicted peak.",
                        {
                            "at": text(
                                "Which end of the window. `start`: the forecast "
                                "is never brighter later. `end`: it is "
                                "brightest when the window closes, so a peak "
                                "may come after it.",
                                "start",
                                enum=["start", "end"],
                            )
                        }
                        | BRIGHTNESS,
                    )
                ),
                "examples": [None],
            },
        },
    ),
    "Classification": record(
        "One model's latest class probabilities for the object.",
        PART
        | {
            "predicted_class": text(
                "The class with the highest probability, however low that is. It "
                "can be barely ahead of the others, so compare `probabilities`.",
                "SNIa",
            ),
            "probabilities": PROBABILITIES,
            "calibration": CALIBRATION,
            "caveats": CAVEATS,
        },
    ),
    "FluxForecast": record(
        "One model's latest flux forecast for the object, summarized per band.",
        PART
        | {
            "head": HEAD | {"examples": ["flux_forecast"]},
            "flux_unit": FLUX_UNIT_MEMBER,
            "bands": items("Each forecast band.", ref("BandSummary")),
            "caveats": CAVEATS,
            "full_curve": text(
                "The address of the whole forecast curve.",
                f"https://seldon.example.org/api/v0/objects/{OBJECT_ID}/forecasts/"
                f"{DETECTION_ID}?package_name={MODEL_NAME}&package_version="
                f"{MODEL_VERSION}&head=flux_forecast",
            ),
        },
    ),
    "Unsuccessful": record(
        "A refusal or failure that is newer than the model's latest result, or "
        "stands in its place.",
        PART
        | {
            "kind": text(
                "`refusal`: the model declined the object. `failure`: the "
                "service gave up after repeated errors.",
                "refusal",
                enum=["refusal", "failure"],
            ),
            "code": nullable(
                text(f"{REFUSAL_CODE} `null` for a failure.", "no_usable_observations")
            ),
            "message": text(
                "The reason, for a person.", "No point can condition the model."
            ),
        },
    ),
    "ObjectForecasts": record(
        "The answer for one identifier. Every entry has the first five members. "
        "An `invalid` entry adds `error`; one for an object SELDON has a record "
        "of adds the rest.",
        {
            "index": whole("The identifier's position in the request, from 0.", 0),
            "dia_object_id": text("The identifier as it was sent.", OBJECT_ID),
            "status": text(
                "What SELDON has for the object.\n\n" + listed(STATUSES),
                "forecast",
                enum=list(STATUSES),
            ),
            "message": text("The status, for a person.", STATUSES["forecast"]),
            "caveats": OUTER_CAVEATS,
            "error": record(
                "Why the identifier could not be read.",
                {
                    "code": text(
                        "The reason.", "invalid_parameter", const="invalid_parameter"
                    ),
                    "message": text(
                        "The reason, for a person.",
                        "dia_object_ids[1] must be a diaObjectId: "
                        f"{IDENTIFIER_RULE}.",
                    ),
                    "retryable": flag("Whether a retry can help."),
                    "param": text("The input at fault.", "dia_object_ids[1]"),
                },
            ),
            "qualifying_event": nullable(ref("QualifyingEvent")),
            "links": record(
                "Where to see the object.",
                {
                    "page": text(
                        "Its web page.",
                        f"https://seldon.example.org/objects/{OBJECT_ID}",
                    ),
                    "rest": text(
                        "Everything stored for it, over REST.",
                        f"https://seldon.example.org/api/v0/objects/{OBJECT_ID}",
                    ),
                },
            ),
            "classifications": items(
                "The latest class probabilities, one entry per model.",
                ref("Classification"),
            ),
            "flux_forecasts": items(
                "The latest flux forecasts, one entry per model.", ref("FluxForecast")
            ),
            "unsuccessful": items(
                "Refusals and failures newer than those, or in their place.",
                ref("Unsuccessful"),
                examples=[[]],
            ),
        },
        optional=(
            "error",
            "qualifying_event",
            "links",
            "classifications",
            "flux_forecasts",
            "unsuccessful",
        ),
    ),
}

ENVELOPE = {
    "api_status": text(
        "The API's status. While it is `preview`, any part of it can change "
        "between releases.",
        API_STATUS,
        const=API_STATUS,
    ),
    "provenance": record(
        "What produced the answer.",
        {
            "service_version": text("The SELDON release that answered.", "0.9.0"),
            "contract_version": text(
                "The version of the SCiMMA Agent Response Contract followed.",
                CONTRACT_VERSION,
            ),
        },
    ),
    "caveats": items(
        "What qualifies the answer as a whole; empty when nothing does. The "
        "caveats of its parts are only on those, so read them there.",
        ref("Caveat"),
        examples=[[]],
    ),
}


def response(
    description: str, members: Mapping[str, Schema], optional: Iterable[str] = ()
) -> Schema:
    """Describe a successful response body.

    Args:
        description: What the body is.
        members: Its members besides the envelope's; one that is in both
            replaces the envelope's.
        optional: The members that can be absent.

    Returns:
        The schema.
    """
    return record(description, {**ENVELOPE, **members}, optional)


LISTED_OBJECT = record(
    "One object.",
    {
        "dia_object_id": DIA_OBJECT_ID,
        "latest_outcome_at": nullable(
            text(
                f"When its newest outcome was stored, {UTC_TIME}; `null` before "
                "the first.",
                "2026-11-12T05:10:00+00:00",
            )
        ),
        "latest_outcome_night": nullable(
            NIGHT | {"description": "The night that outcome was stored."}
        ),
        "products": whole("Number of model results counted.", 4),
        "refusals": whole("Number of times a model declined it.", 0),
        "failures": whole("Number of times forecasting failed for good.", 0),
    },
)

OBJECTS = {
    "description": "A page of objects, newest outcome first; or, with "
    "`dia_object_id`, the object searched for.",
    "anyOf": [
        response(
            "A page of objects.",
            {
                "from_night": FROM_NIGHT,
                "to_night": TO_NIGHT,
                "limit": LIMIT,
                "offset": OFFSET,
                "total": whole("Number of objects found, on all pages.", 1),
                "objects": items("The objects on this page.", LISTED_OBJECT),
            },
        ),
        response(
            "The object searched for.",
            {
                "dia_object_id": DIA_OBJECT_ID,
                "total": whole("1 when the object was found, otherwise 0.", 1),
                "objects": items("The object, when it was found.", LISTED_OBJECT),
            },
        ),
    ],
}

OUTCOME = record(
    "What one model head returned for one detection.",
    DETECTION
    | SOURCE
    | {
        "kind": text(
            "`product`: a result. `refusal`: the model declined. `failure`: the "
            "service gave up after repeated errors.",
            "product",
            enum=[
                state.value
                for state in OutcomeClaim.State
                if state != OutcomeClaim.State.DUE
            ],
        ),
        "deployment": DEPLOYMENT,
        **PACKAGE,
        "head": HEAD,
        "stored_at": text(
            f"When the outcome was stored, {UTC_TIME}.", "2026-11-12T05:10:00+00:00"
        ),
        "app_version": text("The SELDON release that stored it.", "0.9.0"),
        "output_kind": nullable(OUTPUT_KIND),
        "caveats": CAVEATS,
        "predicted_class": nullable(text("The most probable class.", "SNIa")),
        "probabilities": {**PROBABILITIES, "type": ["object", "null"]},
        "calibration": CALIBRATION,
        "has_flux_series": flag("Whether a flux forecast is stored for it."),
        "flux_series": {
            "description": "The flux forecast. Only a series' newest one is given "
            "here; fetch the others by detection.",
            **nullable(ref("FluxSeries")),
            "examples": [None],
        },
        "code": nullable(text(f"For a refusal: {REFUSAL_CODE}", "unknown_band")),
        "message": nullable(
            text("For a refusal: the reason, for a person.", "No usable band.")
        ),
        "reason": nullable(text("For a failure: the reason.", "attempts exhausted")),
        "qualifying_event": nullable(ref("QualifyingEvent")),
    },
    optional=("calibration",),
)

OBJECT = response(
    "Everything stored for one object.",
    {
        "dia_object_id": DIA_OBJECT_ID,
        "qualifying_event": nullable(ref("QualifyingEvent")),
        "light_curve": record(
            "The measurements that came with the object's alerts.",
            {
                "dia_object_id": DIA_OBJECT_ID,
                "flux_unit": FLUX_UNIT_MEMBER,
                "zero_point": ZERO_POINT,
                "points": items(
                    "The measurements, by band, then time.",
                    record(
                        "One difference-image measurement.",
                        {
                            "band": BAND,
                            "observed_mjd": OBSERVED_MJD,
                            "observed_utc": OBSERVED_UTC,
                            "flux": number("Flux in nJy.", 1320.0),
                            "flux_err": number(
                                "Uncertainty: one standard deviation in nJy.", 88.0
                            ),
                            "dia_source_id": nullable(DIA_SOURCE_ID),
                        },
                    ),
                ),
            },
        ),
        "series": items(
            "The outcomes, one series per model release and head.",
            record(
                "One model head's outcomes for the object.",
                {
                    "deployment": DEPLOYMENT,
                    **PACKAGE,
                    "head": HEAD,
                    "outcomes": items("In order of observation.", OUTCOME),
                },
            ),
        ),
        "unresolved_detections": items(
            "Detections with no outcome yet.",
            record(
                "One detection.",
                DETECTION
                | {
                    "state": text(
                        "`owed`: a forecast is due. `pending`: the object has "
                        "not qualified. `missed`: it came too late to forecast.",
                        "owed",
                        enum=list(Detection.State.values),
                    )
                },
            ),
        ),
    },
)

FORECAST = response(
    "One flux forecast's whole curve. The model and its input are in `provenance`.",
    {
        "provenance": record(
            "What produced the answer.",
            ENVELOPE["provenance"]["properties"] | SOURCE,
        ),
        "dia_object_id": DIA_OBJECT_ID,
        "dia_source_id": DIA_SOURCE_ID,
        **PACKAGE,
        "head": HEAD | {"examples": ["flux_forecast"]},
        "deployment": DEPLOYMENT,
        "flux_series": ref("FluxSeries"),
    },
)

COMPARED_MODEL = {"deployment": DEPLOYMENT, **PACKAGE, **SOURCE}

COMPARISON = response(
    "How flux forecasts compared with later measurements.",
    {
        "definition": text("Exactly what is compared, and how.", "Each measurement..."),
        "note": text("What the sample leaves out.", "The sample covers only..."),
        "from_night": FROM_NIGHT,
        "to_night": TO_NIGHT,
        "flux_unit": FLUX_UNIT_MEMBER,
        "updated_at": nullable(
            text(
                f"When the comparison was last updated, {UTC_TIME}.",
                "2026-11-15T08:00:00+00:00",
            )
        ),
        "building": flag("Whether it is still being built and has no figures yet."),
        "total": whole("Number of compared measurements, on all pages.", 1),
        "limit": LIMIT,
        "offset": OFFSET,
        "rows": items(
            "Compared measurements, largest absolute residual first.",
            record(
                "One measurement and the forecast it is compared with.",
                {
                    "dia_object_id": DIA_OBJECT_ID,
                    "band": BAND,
                    "observed_mjd": OBSERVED_MJD,
                    "observed_utc": OBSERVED_UTC,
                    "observed_flux": number("Measured flux in nJy.", 1510.0),
                    "observed_flux_err": number(
                        "Its uncertainty: one standard deviation in nJy.", 90.0
                    ),
                    **COMPARED_MODEL,
                    "head": HEAD | {"examples": ["flux_forecast"]},
                    "forecast_dia_source_id": DIA_SOURCE_ID
                    | {
                        "description": "The `diaSourceId` of the detection the "
                        "forecast was made from, as a decimal string."
                    },
                    "forecast_flux": number("Forecast flux in nJy.", 1450.0),
                    "forecast_flux_err": number(
                        "Its uncertainty: one standard deviation in nJy.", 95.0
                    ),
                    "residual": number(
                        "Measured minus forecast flux, in units of the forecast "
                        "uncertainty.",
                        0.63,
                    ),
                },
            ),
        ),
        "models": items(
            "The compared models, at most two, the one registered first first.",
            record(
                "One compared model's figures.",
                COMPARED_MODEL
                | {
                    "shared": whole(
                        "Number of measurements both compared models have a "
                        "forecast for from the same detection."
                    ),
                    "outside_shared": whole(
                        "Number of its other compared measurements.", 0
                    ),
                    "histograms": items(
                        "Its residuals, per band.",
                        record(
                            "One band's residuals.",
                            {
                                "band": BAND,
                                "count": whole("Number of measurements."),
                                "within_one_sigma": nullable(
                                    number(
                                        "Share (0 to 1) with a residual between "
                                        "-1 and 1.",
                                        1.0,
                                    )
                                ),
                                "median_bin": nullable(
                                    record(
                                        "The bin that holds the median residual.",
                                        {
                                            "low": nullable(
                                                number(
                                                    "Lower edge, in forecast "
                                                    "uncertainties; `null` when "
                                                    "open.",
                                                    0.5,
                                                )
                                            ),
                                            "high": nullable(
                                                number(
                                                    "Upper edge, in forecast "
                                                    "uncertainties; `null` when "
                                                    "open.",
                                                    1.0,
                                                )
                                            ),
                                        },
                                    )
                                ),
                                "bin_width": number(
                                    "Width of a bin, in forecast uncertainties.", 0.5
                                ),
                                "bins": items(
                                    "The histogram, lowest residual first.",
                                    record(
                                        "One bin.",
                                        {
                                            "low": number(
                                                "Lower edge, inclusive, in forecast "
                                                "uncertainties.",
                                                0.5,
                                            ),
                                            "high": number(
                                                "Upper edge, in forecast "
                                                "uncertainties.",
                                                1.0,
                                            ),
                                            "count": whole("Number of measurements."),
                                        },
                                    ),
                                ),
                                "below": whole(
                                    "Number of measurements below the lowest bin.", 0
                                ),
                                "above": whole(
                                    "Number of measurements above the highest bin.", 0
                                ),
                            },
                        ),
                    ),
                },
            ),
        ),
        "head_to_head": {
            **nullable(
                record(
                    "The two compared models on their shared measurements; `null` "
                    "unless two are compared.",
                    {
                        "older": record("The one registered first.", COMPARED_MODEL),
                        "newer": record("The one registered last.", COMPARED_MODEL),
                        "bands": items(
                            "The figures per band.",
                            record(
                                "One band.",
                                {
                                    "band": BAND,
                                    "shared": whole("Number of shared measurements."),
                                    "newer_closer": whole(
                                        "Number for which `newer` was closer."
                                    ),
                                    "older_closer": whole(
                                        "Number for which `older` was closer.", 0
                                    ),
                                    "ties": whole("Number for which neither was.", 0),
                                    "median_difference": nullable(
                                        number(
                                            "Median of `newer`'s absolute error minus "
                                            "`older`'s, in nJy; negative when `newer` "
                                            "was closer.",
                                            -4.0,
                                        )
                                    ),
                                },
                            ),
                        ),
                    },
                )
            ),
            "examples": [None],
        },
    },
)

NIGHT_MEMBERS = {
    "night": NIGHT,
    "alerts": record(
        "Alerts taken in.",
        {
            "brokers": COUNT_BY_BROKER,
            "all": whole("Number of alerts from all brokers.", 800),
        },
    ),
    "pending": flag("Whether the night's other figures are not stored yet."),
    "detections": record(
        "Detections that became due for forecasts.",
        {
            "owed": whole("Number due a forecast.", 120),
            "missed": whole("Number that came too late to forecast.", 0),
        },
    ),
    "heads": items(
        "How the due detections ended, per model release and head.",
        record(
            "One model head.",
            {
                **PACKAGE,
                "head": HEAD,
                "detections": whole("Number of detections due.", 120),
                "products": whole("Number that got a result.", 118),
                "refusals": whole("Number the model declined.", 2),
                "failures": whole("Number that failed for good.", 0),
                "due": whole("Number still waiting.", 0),
                "share": nullable(
                    number("Share (0 to 1) that got a result or a refusal.", 1.0)
                ),
            },
        ),
    ),
    "latency": items(
        "How long results took, per model release and head.",
        record(
            "One model head.",
            {
                **PACKAGE,
                "head": HEAD,
                "products": whole("Number of results stored that night.", 118),
                "measured": whole("Number whose delay could be measured.", 118),
                "median_minutes": nullable(
                    number(
                        "Median time from the broker's publication to the stored "
                        "result, in minutes.",
                        6.5,
                    )
                ),
                "p90_minutes": nullable(
                    number("90th percentile of that time, in minutes.", 14.0)
                ),
            },
        ),
    ),
    "summarized_at": nullable(
        text(
            f"When the figures were computed, {UTC_TIME}; `null` for a night "
            "without data.",
            "2026-11-12T12:05:00+00:00",
        )
    ),
}
NIGHT_OPTIONAL = ("detections", "heads", "latency", "summarized_at")
NIGHT_DEFINITIONS = {
    "definition": text("Exactly what each figure counts.", "Per night..."),
    "checked_at": nullable(
        text(
            f"When the stored figures were last found up to date, {UTC_TIME}.",
            "2026-11-15T08:00:00+00:00",
        )
    ),
}

NIGHTS = response(
    "Intake and forecasting per night.",
    {
        **NIGHT_DEFINITIONS,
        "from_night": FROM_NIGHT,
        "to_night": TO_NIGHT,
        "nights": items(
            "Every night of the range, oldest first. A pending night has only "
            "its alert counts.",
            record("One night.", NIGHT_MEMBERS, NIGHT_OPTIONAL),
        ),
    },
)

ONE_NIGHT = response(
    "Intake and forecasting for one night. A pending night has only its alert counts.",
    {**NIGHT_DEFINITIONS, **NIGHT_MEMBERS},
    NIGHT_OPTIONAL,
)

FORECASTS = response(
    "One entry per identifier, in the order sent.",
    {"results": items("The entries.", ref("ObjectForecasts"))},
)

MODEL_AND_HEAD = {"model": ref("Model"), "head": HEAD}

CLASS_SEARCH = response(
    "One ranked list per live model that knows the class. Scores of different "
    "models cannot be compared, so the lists are never merged.",
    {
        "caveats": ENVELOPE["caveats"] | {"examples": [[RANKING_CAVEAT]]},
        "class": text("The class asked for, as it was sent.", "SNIIn"),
        "from_night": FROM_NIGHT,
        "to_night": TO_NIGHT,
        "limit": LIMIT,
        "offset": OFFSET,
        "include_sparse": flag("Whether sparse light curves' scores are ranked too."),
        "include_negative_flux": flag(
            "Whether scores from only negative flux are ranked too."
        ),
        "scores_refreshed_at": text(
            f"When the scores were last refreshed, {UTC_TIME}.",
            "2026-11-15T08:00:00+00:00",
        ),
        "lists": items(
            "The lists, the model registered first first.",
            record(
                "One model's list.",
                MODEL_AND_HEAD
                | {
                    "class": text("The class as this model spells it.", "SNIIn"),
                    "objects_in_period": whole(
                        "Number of objects whose latest scores are from the period.", 41
                    ),
                    "sparse_left_out": whole(
                        "Number of those left out because the model had too few "
                        "observations.",
                        29,
                    ),
                    "negative_flux_left_out": whole(
                        "Number of the rest left out because every flux in their "
                        "light curve is negative.",
                        3,
                    ),
                    "considered": whole("Number of objects ranked.", 9),
                    "most_probable": whole(
                        "Number of the ranked objects whose most probable class is "
                        "this one. When it is close to `considered`, the model "
                        "gives most objects this class.",
                        5,
                    ),
                    "covers_from_night": nullable(
                        NIGHT | {"description": "The first night the model covers."}
                    ),
                    "caveats": OUTER_CAVEATS,
                    "objects": items(
                        "This page of objects, highest probability first.",
                        record(
                            "One ranked object.",
                            {
                                "rank": whole("Its place in the list, from 1."),
                                "dia_object_id": DIA_OBJECT_ID,
                                "probability": number(
                                    "The model's probability for the class, 0 to 1.",
                                    0.4,
                                ),
                                "predicted_class": text(
                                    "The model's most probable class for the object.",
                                    "SNIa",
                                ),
                                "predicted_probability": number(
                                    "That class's probability, 0 to 1.", 0.55
                                ),
                                "calibration": CALIBRATION,
                                "input": ref("Input"),
                                "observed_utc": OBSERVED_UTC,
                                "night": NIGHT,
                                "n_points": whole(
                                    "Number of light-curve points the scores were "
                                    "computed from.",
                                    6,
                                ),
                                "caveats": CAVEATS,
                            },
                        ),
                    ),
                },
            ),
        ),
        "on_several_lists": items(
            "The objects on this page of more than one list.",
            record("One object.", {"dia_object_id": DIA_OBJECT_ID}),
        ),
        "not_offering": items(
            "Live models that do not know the class.",
            record(
                "One model.",
                MODEL_AND_HEAD
                | {"classes": items("The classes it knows.", text("A class.", "SNIa"))},
            ),
            examples=[[]],
        ),
        "without_scores": items(
            "Live models that have not scored any object yet.",
            record("One model.", MODEL_AND_HEAD),
            examples=[[]],
        ),
        "forecasts": items(
            "Each listed object's forecasts, once, in the order they are first "
            "listed. `index` counts within this list.",
            ref("ObjectForecasts"),
        ),
    },
)

REST_LIMITS = {
    "lookup_max_objects": whole("Most objects in one lookup.", 100),
    "class_search_default": whole(
        "Class-search results per model when no number is given.", 10
    ),
    "class_search_max": whole("Most class-search results per model.", 50),
    "max_nights": whole("Longest night range, in nights.", 31),
}

SERVICE = response(
    "What this deployment holds, its limits, and what it does not answer.",
    {
        "service": text("The service's name.", "SELDON"),
        "purpose": text("What the service does.", "SELDON runs supernova models..."),
        "models": items(
            "The live models, the one registered first first.",
            record(
                "One model release.",
                {
                    "model": ref("Model"),
                    "registered_at": text(
                        f"When it was first registered, {UTC_TIME}.",
                        "2026-11-01T00:00:00+00:00",
                    ),
                    "heads": items(
                        "What it returns.",
                        record(
                            "One model output.",
                            {
                                "head": HEAD,
                                "output_kind": OUTPUT_KIND,
                                "enabled": flag(
                                    "Whether new detections are run through it.", True
                                ),
                                "classes": nullable(
                                    items(
                                        "The classes it knows, from its newest "
                                        "scores; empty before the first and `null` "
                                        "for a head without classes.",
                                        text("A class.", "SNIa"),
                                    )
                                ),
                            },
                        ),
                    ),
                },
            ),
        ),
        "calibration": CALIBRATION,
        "calibration_note": text("What that means.", "No model here has..."),
        "brokers": items(
            "The brokers whose alerts the service reads.",
            record(
                "One broker.",
                {
                    "name": text("Its name.", "fink", enum=list(BROKER_NAMES)),
                    "role": text(
                        "`qualifying`: its scores can make an object due for "
                        "forecasts. `full_stream`: it only supplies detections.",
                        "qualifying",
                        enum=[role.value for role in BrokerRole],
                    ),
                    "reliability_cut": nullable(
                        number("The lowest reliability score that qualifies.", 0.6)
                    ),
                    "sn_like_threshold": nullable(
                        number(
                            "The lowest supernova-likeness score that qualifies.", 0.5
                        )
                    ),
                },
            ),
        ),
        "night_definition": text("What a night is.", "A night runs from..."),
        "class_search_default_nights": whole(
            "Nights a class search covers when no period is given.", 14
        ),
        "limits": record(
            "The limits in force on this deployment.",
            {
                "rest": record(
                    "Over REST.",
                    REST_LIMITS
                    | {"page_max": whole("Most entries on a page of a list.", 200)},
                ),
                "chat": record(
                    "In the chat tools.",
                    REST_LIMITS
                    | {
                        "result_max_characters": whole(
                            "Most characters of JSON in one answer; a longer one "
                            "is shortened and says so.",
                            140000,
                        )
                    },
                ),
                "heavy_requests_at_once": whole(
                    "Number of class searches, REST lookups of several objects, "
                    "and chat lookups and performance reports that run at once, "
                    "for all callers together.",
                    2,
                ),
                "request_budget_seconds": number(
                    "Longest a request may run, in seconds.", 5.0
                ),
            },
        ),
        "does_not_answer": items(
            "Questions the service does not answer, and where to go instead. "
            "Read it before taking a missing answer for a negative one.",
            text("One statement.", "SELDON does not forecast photometry you submit."),
        ),
        "links": record(
            "Where to go next.",
            {
                "website": text("The web pages.", "https://seldon.example.org/"),
                "openapi": text(
                    "The API's OpenAPI document.",
                    "https://seldon.example.org/api/v0/openapi.json",
                ),
                "contract": text(
                    "The response contract the API follows.",
                    "https://github.com/scimma/agent-response-contract",
                ),
            },
        ),
    },
)
