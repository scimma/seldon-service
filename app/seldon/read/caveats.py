"""Say in words what each caveat code means.

A model package attaches a caveat as a code with structured details; the
service writes the message a person reads. A code from outside the model
contract's vocabulary is passed on as given, with a general message. The
service attaches caveats of its own too, whose codes are listed here.
"""

from collections.abc import Iterable
from typing import Any

from seldon_model_contract.vocabulary import CaveatCode

from seldon.domain.contract.negative_flux import NEGATIVE_FLUX_ONLY

#: Per code, a message that uses its details and one for when they are missing.
MESSAGES = {
    CaveatCode.SPARSE_LIGHT_CURVE.value: (
        "The model used {n_observations} observations; it was trained on "
        "light curves with at least {min_points}.",
        "The model had fewer observations than its training light curves.",
    ),
    CaveatCode.UNTRAINED_BAND.value: (
        "The model had no training data for these bands: {bands}.",
        "An observed or requested band had no training data.",
    ),
    CaveatCode.EVAL_SPAN_BEYOND_TRAINING.value: (
        "The forecast spans {eval_span_days} days, more than the model was "
        "trained on.",
        "The forecast reaches past the time span the model was trained on.",
    ),
    CaveatCode.EXCLUDED_POINTS.value: (
        "{n_points} points were left out, in bands the model does not "
        "accept: {pairs}.",
        "Points in bands the model does not accept were left out.",
    ),
    CaveatCode.TRUNCATED_LIGHT_CURVE.value: (
        "The model used at most {max_points} of the object's "
        "{n_observations} points.",
        "The model used fewer points than the object has.",
    ),
    NEGATIVE_FLUX_ONLY: (
        "All {n_points} flux measurements in the light curve are negative: the "
        "object was always fainter than in Rubin's reference image. The model's "
        "answer may mean nothing, however high its score.",
        "Every flux measurement in the light curve is negative: the object was "
        "always fainter than in Rubin's reference image. The model's answer may "
        "mean nothing, however high its score.",
    ),
}

#: The message of a code without an entry above.
UNKNOWN_MESSAGE = (
    "The model package attached this caveat; its code is not one the service "
    "has a description for."
)


#: The caveats the service itself attaches to an answer, and what each means.
SERVICE_CAVEATS = {
    "uncalibrated_ranking": "Objects are ordered by an uncalibrated model "
    "score, not by likelihood or follow-up priority.",
    "latest_scores_only": "The period ends before the current night, and an "
    "object scored again after it is not listed.",
    "no_scores_yet": "No model asked for has class scores yet, so nothing was "
    "ranked and the class name was not checked.",
    "partial_coverage": "The model covers only part of the period asked for.",
    "retired_models_only": "The results come from model releases no longer in use.",
    "later_detections_only": "The comparison covers only objects the brokers "
    "delivered again after the forecast.",
    "comparison_building": "The comparison is still being built and has no "
    "figures yet.",
    "nights_pending": "Some nights' figures are not stored yet.",
    "brokers_not_listed": "This deployment does not say which brokers it reads.",
}


def service_caveat(code: str, message: str, **detail: Any) -> dict[str, Any]:
    """Build a caveat of the service's own.

    Args:
        code: A code of ``SERVICE_CAVEATS``.
        message: What a person should know, about this answer.
        **detail: Structured facts behind it.

    Returns:
        The caveat's code, message and detail.

    Raises:
        KeyError: If the code is not in the table, from which the API's
            document lists the codes.
    """
    if code not in SERVICE_CAVEATS:
        raise KeyError(code)
    return {"code": code, "message": message, "detail": detail}


def _readable(value: Any) -> Any:
    """Write a caveat's detail value for a sentence.

    Args:
        value: The value; bands come as ``[survey, band]`` pairs.

    Returns:
        Pairs as ``lsst g, lsst r``, a number to at most one decimal, and
        anything else unchanged.
    """
    if isinstance(value, list):
        return ", ".join(
            (
                " ".join(str(part) for part in item)
                if isinstance(item, list)
                else str(item)
            )
            for item in value
        )
    if isinstance(value, float):
        return f"{value:.1f}".removesuffix(".0")
    return value


def describe_caveats(caveats: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give stored caveats a message each.

    Args:
        caveats: The caveats as a product stores them, with ``code`` and
            ``detail``.

    Returns:
        Each caveat's code, message and detail, in the same order.
    """
    described = []
    for caveat in caveats:
        code = caveat.get("code")
        detail = caveat.get("detail") or {}
        if code in MESSAGES:
            full, general = MESSAGES[code]
            try:
                message = full.format_map(
                    {name: _readable(value) for name, value in detail.items()}
                )
            except KeyError:
                message = general
        else:
            message = UNKNOWN_MESSAGE
        described.append({"code": code, "message": message, "detail": detail})
    return described
