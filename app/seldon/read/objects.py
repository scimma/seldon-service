"""Queries about Rubin objects: their outcomes, light curves, and recent ones.

Outcomes belong to a model deployment and one of its heads. Each outcome is
labeled with the package name, version and head that produced it, so
forecasts from two releases running side by side are never mixed.
"""

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from django.db.models import Case, Count, JSONField, Max, When
from django.db.models.fields.json import KeyTransform
from seldon_model_contract import OutputKind

from seldon.domain.intake.light_curve import LSST_ZERO_POINT
from seldon.models import (
    Delivery,
    HeadRefusal,
    LightCurvePoint,
    OutcomeClaim,
    Product,
    ProductFailure,
    RubinObject,
    night_of,
)
from seldon.read import (
    FLUX_UNIT,
    SETTLED,
    deployment_label,
    iso,
    mjd_to_utc,
    night_start,
    settled_outcome,
    to_light_curve_unit,
)
from seldon.read.caveats import describe_caveats
from seldon.read.labels import UNCALIBRATED, alert_input, model_label


def predicted_class(probabilities: dict[str, float] | None) -> str | None:
    """Name the most probable class of a class-probabilities product.

    Args:
        probabilities: The product's class probabilities, or ``None`` for a
            product of another kind.

    Returns:
        The class with the highest probability, or ``None`` when there are
        no probabilities.
    """
    return max(probabilities, key=probabilities.get) if probabilities else None


def outcome_fields(claim: OutcomeClaim) -> dict[str, Any]:
    """Describe one settled outcome.

    Args:
        claim: The claim, with its deployment and outcome loaded and its
            class ``probabilities`` annotated (see ``_settled_claims``).

    Returns:
        Its kind, deployment, head, stored time, release, and, for a
        product, its output kind, caveat codes and predicted class; for a
        refusal, its code and message; for a failure, its reason.
    """
    outcome = settled_outcome(claim)
    fields: dict[str, Any] = {
        "kind": claim.state,
        "package_name": claim.deployment.package_name,
        "package_version": claim.deployment.package_version,
        "head": claim.head,
        "stored_at": iso(outcome.stored_at),
        "app_version": outcome.app_version,
        "output_kind": None,
        "caveats": [],
        "predicted_class": None,
        "code": None,
        "message": None,
        "reason": None,
    }
    if isinstance(outcome, Product):
        fields["output_kind"] = outcome.output_kind
        fields["caveats"] = [caveat.get("code") for caveat in outcome.caveats]
        fields["predicted_class"] = predicted_class(claim.probabilities)
    elif isinstance(outcome, HeadRefusal):
        fields["code"] = outcome.code
        fields["message"] = outcome.message
    else:
        fields["reason"] = outcome.reason
    return fields


def flux_series(product: Product) -> dict[str, Any] | None:
    """Give a flux forecast in the unit light curves are stored in.

    Args:
        product: The product.

    Returns:
        The aligned ``times``, ``bands``, ``flux`` and ``flux_err`` lists,
        with flux and uncertainty converted to nJy, the nJy ``zero_point``,
        and the ``payload_zero_point`` the package returned them at; or
        ``None`` for a product of another kind.
    """
    if product.output_kind != OutputKind.FLUX_SERIES:
        return None
    payload = product.payload
    zero_point = payload["zero_point"]
    return {
        "times": payload["times"],
        "bands": payload["bands"],
        "flux": [to_light_curve_unit(v, zero_point) for v in payload["flux"]],
        "flux_err": [to_light_curve_unit(v, zero_point) for v in payload["flux_err"]],
        "zero_point": LSST_ZERO_POINT,
        "payload_zero_point": zero_point,
    }


def marked_event(event: dict[str, Any] | None) -> dict[str, Any] | None:
    """Mark a qualifying event's broker scores as uncalibrated.

    Args:
        event: The event, which names the broker, or ``None``.

    Returns:
        The event with its calibration mark, or ``None``.
    """
    return None if event is None else {**event, "calibration": UNCALIBRATED}


def _detail_fields(claim: OutcomeClaim, common: dict[str, Any]) -> dict[str, Any]:
    """Describe what an object page shows of an outcome beyond the report.

    The flux series itself is left empty: ``object_detail`` fills it in for
    the forecasts it sends.

    Args:
        claim: The claim, with its deployment and outcome loaded and its
            class ``probabilities`` annotated.
        common: The detection's fields, with the brokers that delivered it.

    Returns:
        The deployment label, the model and its input, whether the outcome
        has a flux series, the class probabilities of a class-probabilities
        product with their calibration mark (``None`` and no mark
        otherwise), and the caveats with a message each in place of the
        report's codes.
    """
    outcome = settled_outcome(claim)
    fields: dict[str, Any] = {
        "deployment": deployment_label(
            claim.deployment.package_name, claim.deployment.package_version
        ),
        "model": model_label(
            claim.deployment.package_name, claim.deployment.package_version
        ),
        "input": alert_input(common["dia_source_id"], common["brokers"]),
        "has_flux_series": False,
        "flux_series": None,
        "probabilities": None,
        "caveats": [],
    }
    if isinstance(outcome, Product):
        fields["has_flux_series"] = outcome.output_kind == OutputKind.FLUX_SERIES
        fields["probabilities"] = claim.probabilities
        if claim.probabilities is not None:
            fields["calibration"] = UNCALIBRATED
        fields["caveats"] = describe_caveats(outcome.caveats)
    return fields


def _settled_claims(**filters: Any) -> Any:
    """Query settled claims with their outcomes, but not their payloads.

    A product's stored input light curve is never shown, and its payload
    holds a whole flux grid for a flux forecast; for a long-lived object
    both add up to far more than the outcomes. Only the class
    probabilities are read from the payload, and only for products of
    that kind: Postgres decompresses a whole ``jsonb`` value to read one
    key, so an unconditional lookup would still unpack every grid.

    Args:
        **filters: Filters on the claims.

    Returns:
        The claims, each with its outcome loaded and its ``probabilities``
        annotated (``None`` unless it is a class-probabilities product).
    """
    probabilities = Case(
        When(
            product__output_kind=OutputKind.CLASS_PROBABILITIES,
            then=KeyTransform("probabilities", "product__payload"),
        ),
        default=None,
        output_field=JSONField(),
    )
    return (
        OutcomeClaim.objects.filter(state__in=SETTLED, **filters)
        .select_related("deployment", "product", "refusal", "failure")
        .defer("product__light_curve", "product__payload")
        .annotate(probabilities=probabilities)
    )


def _object_records(
    rubin_object: RubinObject, detailed: bool
) -> tuple[list[tuple[dict[str, Any], int | None]], list[dict[str, Any]]]:
    """Collect one object's outcomes and its detections without one.

    Args:
        rubin_object: The object.
        detailed: Whether to add what an object page shows beyond the
            report (see ``_detail_fields``).

    Returns:
        Each outcome record, in observation order, then stored order, paired
        with the id of the product behind it (``None`` for a refusal or
        failure); and the detections with no outcome yet.
    """
    detections = list(rubin_object.detections.order_by("observed_mjd", "dia_source_id"))
    brokers: dict[int, list[str]] = defaultdict(list)
    for detection_id, broker in Delivery.objects.filter(
        detection__in=detections
    ).values_list("detection_id", "broker"):
        brokers[detection_id].append(broker)

    claims: dict[int, list[OutcomeClaim]] = defaultdict(list)
    for claim in _settled_claims(detection__in=detections).order_by("pk"):
        claims[claim.detection_id].append(claim)

    records: list[tuple[dict[str, Any], int | None]] = []
    unresolved = []
    for detection in detections:
        observed = mjd_to_utc(detection.observed_mjd)
        common = {
            "dia_source_id": detection.dia_source_id,
            "observed_mjd": detection.observed_mjd,
            "observed_utc": iso(observed),
            "night": night_of(observed).isoformat(),
            "brokers": sorted(brokers[detection.pk]),
        }
        settled = sorted(
            claims[detection.pk], key=lambda c: (settled_outcome(c).stored_at, c.pk)
        )
        if not settled:
            unresolved.append({**common, "state": detection.state})
        event = (detection.qualification or {}).get("qualifying_event") or None
        if detailed:
            event = marked_event(event)
        for claim in settled:
            record = {**common, **outcome_fields(claim), "qualifying_event": event}
            if detailed:
                record.update(_detail_fields(claim, common))
            outcome = settled_outcome(claim)
            records.append(
                (record, outcome.pk if isinstance(outcome, Product) else None)
            )
    return records, unresolved


def qualifying_event_of(rubin_object: RubinObject) -> dict[str, Any] | None:
    """Describe the event that qualified an object.

    Args:
        rubin_object: The object, with its qualifying detection loaded.

    Returns:
        The qualifying event and when it qualified, or ``None`` when the
        object has not qualified.
    """
    if rubin_object.qualifying_detection is None:
        return None
    return {
        **rubin_object.qualifying_event(),
        "qualified_at": iso(rubin_object.qualified_at),
    }


def _find_object(dia_object_id: int) -> RubinObject | None:
    """Look up a received object.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.

    Returns:
        The object, or ``None`` when it was never received.
    """
    return (
        RubinObject.objects.select_related("qualifying_detection")
        .filter(dia_object_id=dia_object_id)
        .first()
    )


def object_report(dia_object_id: int) -> dict[str, Any] | None:
    """Collect one object's outcomes in observation order.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.

    Returns:
        The object's qualifying event, each settled outcome as a record
        naming its detection, deployment, head and outcome, and its
        detections with no outcome yet; ``None`` when the object was never
        received.
    """
    rubin_object = _find_object(dia_object_id)
    if rubin_object is None:
        return None
    paired, unresolved = _object_records(rubin_object, detailed=False)
    return {
        "dia_object_id": rubin_object.dia_object_id,
        "qualifying_event": qualifying_event_of(rubin_object),
        "records": [record for record, _ in paired],
        "unresolved_detections": unresolved,
    }


def object_detail(dia_object_id: int) -> dict[str, Any] | None:
    """Collect what an object page shows: light curve and labeled outcomes.

    Outcomes are grouped into one series per deployment and head, each
    labeled with the deployment's package name and version. Within a
    series, outcomes are in observation order, then stored order. Every
    outcome says whether it has a flux series, but only the last one that
    has, the series' newest flux forecast, carries it. A refused or failed detection has no flux series or
    probabilities; its refusal code and message, or failure reason, stand
    in their place.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.

    Returns:
        The object's qualifying event, light curve (see
        ``object_light_curve``), outcome series, and detections with no
        outcome yet; ``None`` when the object was never received.
    """
    rubin_object = _find_object(dia_object_id)
    if rubin_object is None:
        return None
    paired, unresolved = _object_records(rubin_object, detailed=True)
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    newest: dict[tuple[str, str, str], tuple[dict[str, Any], int]] = {}
    for record, product_id in paired:
        key = (record["package_name"], record["package_version"], record["head"])
        grouped[key].append(record)
        if record["has_flux_series"]:
            newest[key] = (record, product_id)
    sent = {product_id: record for record, product_id in newest.values()}
    if sent:
        for product in Product.objects.filter(pk__in=sent).only(
            "output_kind", "payload"
        ):
            sent[product.pk]["flux_series"] = flux_series(product)
    series = [
        {
            "deployment": deployment_label(name, version),
            "package_name": name,
            "package_version": version,
            "head": head,
            "outcomes": outcomes,
        }
        for (name, version, head), outcomes in sorted(grouped.items())
    ]
    return {
        "dia_object_id": rubin_object.dia_object_id,
        "qualifying_event": marked_event(qualifying_event_of(rubin_object)),
        "light_curve": object_light_curve(rubin_object.dia_object_id),
        "series": series,
        "unresolved_detections": unresolved,
    }


def forecast_grid(
    dia_object_id: int,
    dia_source_id: int,
    package_name: str,
    package_version: str,
    head: str,
) -> dict[str, Any] | None:
    """Give one flux forecast's grid, which the object detail may not carry.

    The detection, deployment and head name at most one outcome. A retired
    deployment's forecast is still given, as the object detail lists it.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.
        dia_source_id: The forecast detection's ``diaSourceId``.
        package_name: The deployment's package name.
        package_version: The deployment's package version.
        head: The head's name.

    Returns:
        The forecast's identifiers, its deployment label, model, input and
        caveats, and its flux series (see ``flux_series``); ``None`` when the
        object has no such detection, or the deployment head no flux forecast
        for it.
    """
    claim = (
        OutcomeClaim.objects.filter(
            detection__rubin_object__dia_object_id=dia_object_id,
            detection__dia_source_id=dia_source_id,
            deployment__package_name=package_name,
            deployment__package_version=package_version,
            head=head,
            state=OutcomeClaim.State.PRODUCT,
            product__output_kind=OutputKind.FLUX_SERIES,
        )
        .select_related("deployment", "product")
        .defer("product__light_curve")
        .first()
    )
    if claim is None:
        return None
    return {
        "dia_object_id": dia_object_id,
        "dia_source_id": dia_source_id,
        "package_name": package_name,
        "package_version": package_version,
        "head": head,
        "deployment": deployment_label(package_name, package_version),
        "model": model_label(package_name, package_version),
        "input": alert_input(
            dia_source_id,
            Delivery.objects.filter(detection_id=claim.detection_id).values_list(
                "broker", flat=True
            ),
        ),
        "caveats": describe_caveats(claim.product.caveats),
        "flux_series": flux_series(claim.product),
    }


def object_light_curve(dia_object_id: int) -> dict[str, Any]:
    """List an object's stored measurements.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.

    Returns:
        The flux unit and its zero point, and each point's band, observation
        time (MJD TAI and UTC), flux, uncertainty and ``diaSourceId`` (when
        an alert carried it), by band then observation time.
    """
    points = LightCurvePoint.objects.filter(dia_object_id=dia_object_id).order_by(
        "band", "observed_mjd"
    )
    return {
        "dia_object_id": dia_object_id,
        "flux_unit": FLUX_UNIT,
        "zero_point": LSST_ZERO_POINT,
        "points": [
            {
                "band": point.band,
                "observed_mjd": point.observed_mjd,
                "observed_utc": iso(mjd_to_utc(point.observed_mjd)),
                "flux": point.flux,
                "flux_err": point.flux_err,
                "dia_source_id": point.dia_source_id,
            }
            for point in points
        ],
    }


def recent_objects(
    from_night: date, to_night: date, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    """List objects with a settled outcome stored in a range of nights.

    An outcome counts on the night it was stored. Objects are ordered by
    their newest outcome in the range, newest first.

    Args:
        from_night: The first night.
        to_night: The last night, inclusive.
        limit: How many objects to return at most.
        offset: How many objects to skip first.

    Returns:
        The range, paging, the total number of objects, and for each object
        on the page its ``diaObjectId``, newest outcome time and night, and
        how many products, refusals and failures were stored in the range.

    Raises:
        ValueError: If the range is reversed or the paging is negative.
    """
    if from_night > to_night:
        raise ValueError("the first night is after the last")
    if limit < 0 or offset < 0:
        raise ValueError("limit and offset must not be negative")
    start = night_start(from_night)
    end = night_start(to_night + timedelta(days=1))
    found = _outcome_counts(stored_at__gte=start, stored_at__lt=end)
    ordered = sorted(found.items(), key=lambda item: (item[1]["latest"], item[0]))
    ordered.reverse()
    return {
        "from_night": from_night.isoformat(),
        "to_night": to_night.isoformat(),
        "limit": limit,
        "offset": offset,
        "total": len(ordered),
        "objects": [
            _listed(dia_object_id, entry)
            for dia_object_id, entry in ordered[offset : offset + limit]
        ],
    }


def search_objects(dia_object_id: int) -> dict[str, Any]:
    """Find a received object by its ``diaObjectId``, over all history.

    An object that was received but has no settled outcome yet is still
    found, with zero counts and no newest outcome.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.

    Returns:
        The ``diaObjectId`` searched for, the total found (0 or 1), and the
        object in the same form ``recent_objects`` lists it, its counts
        taken over all history.
    """
    objects = []
    if RubinObject.objects.filter(dia_object_id=dia_object_id).exists():
        found = _outcome_counts(
            claim__detection__rubin_object__dia_object_id=dia_object_id
        )
        entry = found.get(
            dia_object_id,
            {"latest": None, "products": 0, "refusals": 0, "failures": 0},
        )
        objects.append(_listed(dia_object_id, entry))
    return {"dia_object_id": dia_object_id, "total": len(objects), "objects": objects}


def _outcome_counts(**filters: Any) -> dict[int, dict[str, Any]]:
    """Count settled outcomes per object.

    Args:
        **filters: Lookups every product, refusal and failure counted must
            match.

    Returns:
        For each object with a matching outcome, its newest outcome's
        stored time and how many products, refusals and failures match.
    """
    found: dict[int, dict[str, Any]] = {}
    for model, counted in (
        (Product, "products"),
        (HeadRefusal, "refusals"),
        (ProductFailure, "failures"),
    ):
        rows = (
            model.objects.filter(**filters)
            .values("claim__detection__rubin_object__dia_object_id")
            .annotate(latest=Max("stored_at"), count=Count("pk"))
            .values_list(
                "claim__detection__rubin_object__dia_object_id", "latest", "count"
            )
        )
        for dia_object_id, latest, count in rows:
            entry = found.setdefault(
                dia_object_id,
                {"latest": latest, "products": 0, "refusals": 0, "failures": 0},
            )
            entry["latest"] = max(entry["latest"], latest)
            entry[counted] = count
    return found


def _listed(dia_object_id: int, entry: dict[str, Any]) -> dict[str, Any]:
    """Describe one object as object lists show it.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.
        entry: Its newest outcome time (or ``None``) and outcome counts.

    Returns:
        The ``diaObjectId``, newest outcome time and night (``None`` when
        it has none), and the product, refusal and failure counts.
    """
    latest = entry["latest"]
    return {
        "dia_object_id": dia_object_id,
        "latest_outcome_at": iso(latest),
        "latest_outcome_night": (
            None if latest is None else night_of(latest).isoformat()
        ),
        "products": entry["products"],
        "refusals": entry["refusals"],
        "failures": entry["failures"],
    }
