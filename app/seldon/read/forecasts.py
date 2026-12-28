"""Answer for a list of objects: what is each one's status and forecast?

Each input gets one entry, in input order, whatever the others are. An
entry covers the live models; when no live model has any outcome for the
object, it falls back to retired releases and marks them.

A flux forecast is a daily grid in every band, too long to read for several
objects, so it is summarized: per band, where its maximum is and how bright.
A maximum at the first or last grid time is not a peak, only the brightest
end of the window, and is reported as such.

The number of queries does not depend on the number of objects, and
payloads are read only for the products shown.
"""

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from typing import Any

from django.db.models import Q
from seldon_model_contract import OutputKind

from seldon.api.errors import ApiError
from seldon.domain.contract.packets import LSST_SURVEY
from seldon.domain.intake.light_curve import LSST_ZERO_POINT
from seldon.models import (
    Detection,
    HeadRevision,
    LightCurvePoint,
    OutcomeClaim,
    Product,
    RubinObject,
    night_of,
)
from seldon.read import FLUX_UNIT, brokers_by, enabled_at, iso, mjd_to_utc, parse_whole
from seldon.read.caveats import describe_caveats, service_caveat
from seldon.read.labels import UNCALIBRATED, alert_input, model_label
from seldon.read.links import flux_curve_url, object_links
from seldon.read.objects import (
    flux_series,
    marked_event,
    predicted_class,
    qualifying_event_of,
)

#: What each status tells the reader, and its message in an entry.
STATUSES = {
    "forecast": "At least one model has a result for the object.",
    "awaiting_forecast": "The object qualified and a live model has not "
    "answered for it yet; ask again in a few minutes.",
    "not_qualified": "SELDON has received the object, but no detection of it "
    "has met a broker's cuts, so no forecast is due unless a later detection "
    "qualifies.",
    "no_forecast": "The object qualified, but no model has a result for it.",
    "no_record": "SELDON has no record of this diaObjectId. Either no broker "
    "delivered it, or it arrived, did not qualify within the 7-day hold and "
    "was dropped. It may still exist in Rubin data.",
    "invalid": "The input is not a diaObjectId.",
}

#: The caveat on an entry answered from releases no longer in use.
RETIRED_CAVEAT = service_caveat(
    "retired_models_only",
    "No live model has an outcome for this object; these results come from "
    "model releases that are no longer in use.",
)


def object_forecasts(inputs: Sequence[str], param: str) -> list[dict[str, Any]]:
    """Answer for each of a list of objects.

    Args:
        inputs: The identifiers as the caller sent them.
        param: The name of the caller's parameter holding them, for the
            error of an input that is not an identifier.

    Returns:
        One entry per input, in input order, with its ``index``, the input,
        its ``status`` (see ``STATUSES``) and a message. An invalid input's
        entry carries the ``error``; the entry of an object with a record
        carries what ``_entry`` gives.
    """
    identifiers = [parse_whole(text) for text in inputs]
    known = _records({i for i in identifiers if i is not None})
    entries = []
    for index, (text, identifier) in enumerate(zip(inputs, identifiers)):
        entry: dict[str, Any] = {"index": index, "dia_object_id": text}
        if identifier is None:
            entry |= _status("invalid") | {
                "error": ApiError(
                    "invalid_parameter",
                    f"{param}[{index}] must be a diaObjectId: decimal digits only.",
                    params=[f"{param}[{index}]"],
                ).body()
            }
        elif identifier not in known:
            entry |= _status("no_record")
        else:
            entry |= known[identifier]
        entries.append(entry)
    return entries


def _status(status: str) -> dict[str, Any]:
    """Start an entry's answer.

    Args:
        status: A key of ``STATUSES``.

    Returns:
        The status, its message and an empty caveat list.
    """
    return {"status": status, "message": STATUSES[status], "caveats": []}


def _records(identifiers: set[int]) -> dict[int, dict[str, Any]]:
    """Collect the answers for the objects SELDON has a record of.

    Args:
        identifiers: The ``diaObjectId`` values.

    Returns:
        Each recorded object's answer, without its index and input.
    """
    objects = {
        obj.pk: obj
        for obj in RubinObject.objects.select_related("qualifying_detection").filter(
            dia_object_id__in=identifiers
        )
    }
    latest = _latest_claims(objects)
    shown: dict[int, list[OutcomeClaim]] = {}
    for pk in objects:
        live = [c for c in latest[pk] if c.deployment.retired_at is None]
        shown[pk] = live or latest[pk]
    products = {
        product.claim_id: product
        for product in Product.objects.filter(
            claim__in=[
                claim.pk
                for claims in shown.values()
                for claim in claims
                if claim.state == OutcomeClaim.State.PRODUCT
            ],
            output_kind__in=(OutputKind.CLASS_PROBABILITIES, OutputKind.FLUX_SERIES),
        ).defer("light_curve")
    }
    brokers = brokers_by(
        "detection_id",
        detection__in={c.detection_id for claims in shown.values() for c in claims},
    )
    observed: dict[int, set[str]] = defaultdict(set)
    for dia_object_id, band in (
        LightCurvePoint.objects.filter(dia_object_id__in=identifiers)
        .values_list("dia_object_id", "band")
        .distinct()
    ):
        observed[dia_object_id].add(band)
    awaiting = _awaiting(
        [
            pk
            for pk, obj in objects.items()
            if obj.qualifying_detection_id is not None
            and all(c.state != OutcomeClaim.State.PRODUCT for c in shown[pk])
        ]
    )
    return {
        obj.dia_object_id: _entry(
            obj,
            shown[pk],
            products,
            brokers,
            observed[obj.dia_object_id],
            pk in awaiting,
        )
        for pk, obj in objects.items()
    }


def _latest_claims(objects: Iterable[int]) -> dict[int, list[OutcomeClaim]]:
    """Find what to show of each object's settled outcomes.

    Args:
        objects: The objects' primary keys.

    Returns:
        Per object, for each deployment head, the claim of its latest
        product and that of any refusal or failure from a later detection
        (from any detection, when there is no product), by model and head.
        Later means later in ``(observed_mjd, dia_source_id)``.
    """
    newest = (
        OutcomeClaim.objects.filter(detection__rubin_object__in=objects)
        .exclude(state=OutcomeClaim.State.DUE)
        .annotate(succeeded=Q(state=OutcomeClaim.State.PRODUCT))
        .order_by(
            "detection__rubin_object",
            "deployment",
            "head",
            "succeeded",
            "-detection__observed_mjd",
            "-detection__dia_source_id",
        )
        .distinct("detection__rubin_object", "deployment", "head", "succeeded")
        .select_related("detection", "deployment", "refusal", "failure")
    )
    by_head: dict[tuple[int, int, str], list[OutcomeClaim]] = defaultdict(list)
    for claim in newest:
        by_head[
            (claim.detection.rubin_object_id, claim.deployment_id, claim.head)
        ].append(claim)
    found: dict[int, list[OutcomeClaim]] = defaultdict(list)
    for (pk, _, _), claims in by_head.items():
        if len(claims) == 2:
            unsuccessful, product = claims  # As ordered by "succeeded".
            if _when(unsuccessful) < _when(product):
                claims = [product]
        found[pk].extend(claims)
    for claims in found.values():
        claims.sort(
            key=lambda c: (
                c.deployment.package_name,
                c.deployment.package_version,
                c.head,
            )
        )
    return found


def _when(claim: OutcomeClaim) -> tuple[float, int]:
    """Order claims by their detections.

    Args:
        claim: The claim, with its detection loaded.

    Returns:
        The detection's observation time, then its identifier.
    """
    return claim.detection.observed_mjd, claim.detection.dia_source_id


def _awaiting(objects: Collection[int]) -> set[int]:
    """Find the objects a live model still owes an outcome.

    A model owes one when it has a due claim, or when no worker has claimed
    an owed detection yet for a head that was enabled when the detection
    became owed. A detection whose light curve was released is never
    claimed.

    Args:
        objects: The objects' primary keys.

    Returns:
        The primary keys of those with an outcome due.
    """
    if not objects:
        return set()
    live = Q(deployment__retired_at__isnull=True)
    timelines: dict[tuple[int, str], tuple[list[datetime], list[bool]]] = defaultdict(
        lambda: ([], [])
    )
    for deployment, head, effective_at, enabled in (
        HeadRevision.objects.filter(live)
        .order_by("effective_at", "pk")
        .values_list("deployment", "head", "effective_at", "enabled")
    ):
        times, states = timelines[(deployment, head)]
        times.append(effective_at)
        states.append(enabled)
    claimed: dict[int, dict[tuple[int, str], str]] = defaultdict(dict)
    for detection, deployment, head, state in OutcomeClaim.objects.filter(
        live, detection__rubin_object__in=objects
    ).values_list("detection", "deployment", "head", "state"):
        claimed[detection][(deployment, head)] = state
    found = set()
    owed = Detection.objects.filter(
        rubin_object__in=objects, state=Detection.State.OWED
    )
    for pk, rubin_object, owed_at, released_at in owed.values_list(
        "pk", "rubin_object", "owed_at", "light_curve_released_at"
    ):
        if OutcomeClaim.State.DUE in claimed[pk].values():
            found.add(rubin_object)
        elif released_at is None and owed_at is not None:
            if any(
                key not in claimed[pk] and enabled_at(times, states, owed_at)
                for key, (times, states) in timelines.items()
            ):
                found.add(rubin_object)
    return found


def _entry(
    obj: RubinObject,
    claims: list[OutcomeClaim],
    products: dict[int, Product],
    brokers: dict[int, list[str]],
    observed: set[str],
    awaiting: bool,
) -> dict[str, Any]:
    """Answer for one object SELDON has a record of.

    Args:
        obj: The object, with its qualifying detection loaded.
        claims: The settled claims to show.
        products: The class and flux products among them, by claim.
        brokers: The brokers that delivered each detection.
        observed: The bands the object has a stored measurement in.
        awaiting: Whether a live model still owes an outcome.

    Returns:
        The status, its message and caveats; the event that qualified the
        object; its links; the models' latest class probabilities and flux
        forecast summaries; and the refusals and failures that are newer
        than those, or stand alone.
    """
    classes, fluxes, unsuccessful = [], [], []
    for claim in claims:
        part = _part(claim, brokers[claim.detection_id])
        product = products.get(claim.pk)
        if product is not None and product.output_kind == OutputKind.FLUX_SERIES:
            fluxes.append(part | _flux_summary(obj, claim, product, observed))
        elif product is not None:
            classes.append(part | _class_summary(product))
        elif claim.state == OutcomeClaim.State.REFUSAL:
            unsuccessful.append(
                part
                | {
                    "kind": "refusal",
                    "code": claim.refusal.code,
                    "message": claim.refusal.message,
                }
            )
        elif claim.state == OutcomeClaim.State.FAILURE:
            unsuccessful.append(
                part
                | {
                    "kind": "failure",
                    "code": None,
                    "message": "The service gave up after repeated errors.",
                }
            )
    if any(claim.state == OutcomeClaim.State.PRODUCT for claim in claims):
        answer = _status("forecast")
        if any(claim.deployment.retired_at is not None for claim in claims):
            answer["caveats"] = [RETIRED_CAVEAT]
    elif obj.qualifying_detection_id is None:
        answer = _status("not_qualified")
    elif awaiting:
        answer = _status("awaiting_forecast")
    else:
        answer = _status("no_forecast")
        answer["message"] += (
            " Every attempt was refused or failed, as listed."
            if unsuccessful
            else " No enabled model covered its detections."
        )
    return answer | {
        "qualifying_event": marked_event(qualifying_event_of(obj)),
        "links": object_links(obj.dia_object_id),
        "classifications": classes,
        "flux_forecasts": fluxes,
        "unsuccessful": unsuccessful,
    }


def _part(claim: OutcomeClaim, brokers: list[str]) -> dict[str, Any]:
    """Describe the model and detection behind one outcome.

    Args:
        claim: The claim, with its deployment and detection loaded.
        brokers: The brokers that delivered the detection.

    Returns:
        The model, whether it is retired, the head, the model's input, and
        when the detection was observed.
    """
    detected = mjd_to_utc(claim.detection.observed_mjd)
    return {
        "model": model_label(
            claim.deployment.package_name, claim.deployment.package_version
        ),
        "retired": claim.deployment.retired_at is not None,
        "head": claim.head,
        "input": alert_input(claim.detection.dia_source_id, brokers),
        "observed_utc": iso(detected),
        "night": night_of(detected).isoformat(),
    }


def _class_summary(product: Product) -> dict[str, Any]:
    """Give a class product's probabilities.

    Args:
        product: The product.

    Returns:
        The most probable class, every class's probability, their
        calibration mark and the caveats.
    """
    probabilities = product.payload["probabilities"]
    return {
        "predicted_class": predicted_class(probabilities),
        "probabilities": probabilities,
        "calibration": UNCALIBRATED,
        "caveats": describe_caveats(product.caveats),
    }


def _flux_summary(
    obj: RubinObject, claim: OutcomeClaim, product: Product, observed: set[str]
) -> dict[str, Any]:
    """Summarize a flux forecast per band.

    Args:
        obj: The object.
        claim: The product's claim, with its deployment and detection.
        product: The flux product.
        observed: The bands the object has a stored measurement in.

    Returns:
        The flux unit, each band's summary (see ``summarize_band``) with
        whether the object has been observed in it, the caveats, and the
        address of the whole curve.
    """
    series = flux_series(product)
    grids: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    for time, pair, flux in zip(series["times"], series["bands"], series["flux"]):
        survey, band = (LSST_SURVEY, pair) if isinstance(pair, str) else pair
        grids[(survey, band)].append((time, flux))
    return {
        "flux_unit": FLUX_UNIT,
        "bands": [
            {
                "survey": survey,
                "band": band,
                "observed": survey == LSST_SURVEY and band in observed,
                **summarize_band(grid),
            }
            for (survey, band), grid in grids.items()
        ],
        "caveats": describe_caveats(product.caveats),
        "full_curve": flux_curve_url(
            obj.dia_object_id,
            claim.detection.dia_source_id,
            claim.deployment.package_name,
            claim.deployment.package_version,
            claim.head,
        ),
    }


def summarize_band(grid: Iterable[tuple[float, float]]) -> dict[str, Any]:
    """Say where one band's forecast is brightest.

    Args:
        grid: The forecast's times (MJD TAI) and fluxes in nJy; at least one.

    Returns:
        The window's first and last time; and either ``peak``, the time and
        brightness of a maximum inside the window, or ``edge``, those of the
        window's ``start`` or ``end`` when the forecast is as bright there as
        anywhere, with ``None`` for the other.
    """
    ordered = sorted(grid)
    first, last = ordered[0], ordered[-1]
    highest = max(flux for _, flux in ordered)
    peak = edge = None
    if first[1] == highest:
        edge = {"at": "start", **_brightness(*first)}
    elif last[1] == highest:
        edge = {"at": "end", **_brightness(*last)}
    else:
        peak = _brightness(*next(point for point in ordered if point[1] == highest))
    return {
        "window_start_utc": iso(mjd_to_utc(first[0])),
        "window_end_utc": iso(mjd_to_utc(last[0])),
        "peak": peak,
        "edge": edge,
    }


def _brightness(mjd: float, flux: float) -> dict[str, Any]:
    """Give a forecast flux at a time, also as a magnitude.

    Args:
        mjd: The time, MJD TAI.
        flux: The flux in nJy.

    Returns:
        The time (MJD TAI and UTC), the flux, and the AB magnitude, or
        ``None`` for a flux that is not positive.
    """
    magnitude = LSST_ZERO_POINT - 2.5 * math.log10(flux) if flux > 0 else None
    return {
        "mjd": mjd,
        "utc": iso(mjd_to_utc(mjd)),
        "flux": flux,
        "ab_magnitude": None if magnitude is None else round(magnitude, 3),
    }
