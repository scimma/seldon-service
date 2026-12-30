"""Rank objects by a model's score for a named class.

Each live model's list stands alone: scores are uncalibrated and differ in
meaning between models, so they are never merged into one order. An object is
ranked by its latest scores only, from the stored class scores (see
``seldon.read.class_store``).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.db.models import Count, F, FloatField, Min, Q, QuerySet
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.utils import timezone
from seldon_model_contract import OutputKind

from seldon.api.errors import ApiError
from seldon.domain.contract.negative_flux import NEGATIVE_FLUX_ONLY
from seldon.models import (
    ClassScore,
    ClassScoreState,
    HeadRevision,
    ModelDeployment,
    night_of,
)
from seldon.read import (
    brokers_by,
    deployment_label,
    iso,
    mjd_to_utc,
    night_start,
    utc_to_mjd,
)
from seldon.read.caveats import describe_caveats, service_caveat
from seldon.read.forecasts import object_forecasts
from seldon.read.labels import UNCALIBRATED, alert_input, model_label

#: Seconds a caller is asked to wait while the scores are first built: one
#: run of the scheduled job.
BUILD_RETRY_SECONDS = 300

#: Nights a search covers when the caller names no period: the last 14.
CLASS_SEARCH_NIGHTS = 14

RANKING_CAVEAT = service_caveat(
    "uncalibrated_ranking",
    "Objects are ordered by an uncalibrated model score, which is "
    "neither the likelihood of the class nor a follow-up priority. Scores from "
    "different models cannot be compared.",
)

NO_SCORES_CAVEAT = service_caveat(
    "no_scores_yet",
    "No live model asked for has class scores yet, so nothing could be ranked "
    "and the class name could not be checked. This says nothing about whether "
    "such objects exist.",
)

PAST_PERIOD_CAVEAT = service_caveat(
    "latest_scores_only",
    "The period ends before the current night. Only each object's "
    "latest scores are ranked, so an object scored in the period and again "
    "after it is not listed.",
)


@dataclass(frozen=True)
class ClassHead:
    """One live deployment head that gives class probabilities.

    Attributes:
        deployment: The deployment.
        head: The head's name.
        classes: The classes in its newest stored scores; empty when it has
            none yet.
    """

    deployment: ModelDeployment
    head: str
    classes: tuple[str, ...]

    def offered(self, name: str) -> str | None:
        """Find a class whatever its letter case.

        Args:
            name: The name asked for.

        Returns:
            The class as the model spells it, or ``None``.
        """
        if name in self.classes:
            return name
        wanted = name.casefold()
        return next((c for c in self.classes if c.casefold() == wanted), None)

    def label(self) -> dict[str, Any]:
        """Name the model and head.

        Returns:
            The ``model`` member and the head.
        """
        return {
            "model": model_label(
                self.deployment.package_name, self.deployment.package_version
            ),
            "head": self.head,
        }


def class_heads() -> list[ClassHead]:
    """List the live models' heads that give class probabilities.

    Returns:
        Those with stored scores and those declared without any yet, by when
        the deployment was registered.
    """
    deployments = {
        d.pk: d
        for d in ModelDeployment.objects.filter(retired_at__isnull=True).order_by(
            "registered_at", "pk"
        )
    }
    # One indexed read per head: a DISTINCT ON would read every score.
    classes = {}
    for deployment, head in (
        HeadRevision.objects.filter(deployment__in=deployments)
        .values_list("deployment", "head")
        .distinct()
    ):
        newest = (
            ClassScore.objects.filter(deployment=deployment, head=head)
            .order_by("-observed_mjd")
            .values_list("probabilities", flat=True)
            .first()
        )
        if newest is not None:
            classes[(deployment, head)] = tuple(sorted(newest))
    declared = {
        (pk, head["name"])
        for pk, deployment in deployments.items()
        for head in deployment.declaration.get("heads", [])
        if head.get("output_kind") == OutputKind.CLASS_PROBABILITIES
    }
    order = {pk: position for position, pk in enumerate(deployments)}
    return [
        ClassHead(deployments[pk], head, classes.get((pk, head), ()))
        for pk, head in sorted({*classes, *declared}, key=lambda k: (order[k[0]], k[1]))
    ]


def class_search(
    class_name: str,
    from_night: date,
    to_night: date,
    limit: int,
    offset: int = 0,
    package_name: str | None = None,
    package_version: str | None = None,
    include_sparse: bool = False,
    include_negative_flux: bool = False,
) -> dict[str, Any]:
    """Rank objects by their latest score for a class, one list per live model.

    Args:
        class_name: The class, in any letter case.
        from_night: The first night of the detections scored.
        to_night: The last night, inclusive.
        limit: The most objects per list.
        offset: How many objects of each list to skip.
        package_name: Only this model's list.
        package_version: Only this version's list.
        include_sparse: Whether to rank scores that carry the
            sparse-light-curve caveat too.
        include_negative_flux: Whether to rank scores computed from only
            negative flux too.

    Returns:
        The class, period, paging and when the scores were refreshed; one
        list per model that offers the class (see ``_ranked``); the objects
        on more than one of them; the models that do not offer the class and
        those without scores yet; and the forecast answer for each listed
        object once (see ``seldon.read.forecasts``).

    Raises:
        ApiError: ``service_unavailable`` until the scores are first built;
            ``invalid_parameter`` for a model that is not live, or a class
            that none of the models with scores offers, with the choices.
            When no model has scores yet, the answer is empty and says so.
    """
    state = ClassScoreState.objects.first()
    if state is None or not state.complete:
        raise ApiError(
            "service_unavailable",
            "The class scores are still being built, and a partial ranking "
            "would look complete.",
            retry_after=BUILD_RETRY_SECONDS,
        )
    heads = _named_heads(class_heads(), package_name, package_version)
    offering = [(head, name) for head in heads if (name := head.offered(class_name))]
    known = sorted({name for head in heads for name in head.classes})
    unscored = [head.label() for head in heads if not head.classes]
    if known and not offering:
        waiting = ", ".join(
            deployment_label(m["model"]["name"], m["model"]["version"])
            for m in unscored
        )
        raise ApiError(
            "invalid_parameter",
            f"No live model asked for offers the class {class_name!r}. "
            f"Known classes: {', '.join(known)}."
            + (f" Not known yet, without scores: {waiting}." if waiting else ""),
            params=["class"],
            extra={"known_classes": known},
        )

    lists = [
        _ranked(
            head,
            name,
            from_night,
            to_night,
            limit,
            offset,
            include_sparse,
            include_negative_flux,
        )
        for head, name in offering
    ]
    _add_inputs(lists)
    times_listed: dict[int, int] = {}
    for ranked in lists:
        for entry in ranked["objects"]:
            number = entry["dia_object_id"]
            times_listed[number] = times_listed.get(number, 0) + 1
    caveats = [RANKING_CAVEAT if known else NO_SCORES_CAVEAT]
    if to_night < night_of(timezone.now()):
        caveats.append(PAST_PERIOD_CAVEAT)
    return {
        "class": class_name,
        "from_night": from_night.isoformat(),
        "to_night": to_night.isoformat(),
        "limit": limit,
        "offset": offset,
        "include_sparse": include_sparse,
        "include_negative_flux": include_negative_flux,
        "scores_refreshed_at": iso(state.refreshed_at),
        "caveats": caveats,
        "lists": lists,
        "on_several_lists": [
            {"dia_object_id": n} for n, times in times_listed.items() if times > 1
        ],
        "not_offering": [
            {**head.label(), "classes": list(head.classes)}
            for head in heads
            if head.classes and not head.offered(class_name)
        ],
        "without_scores": unscored,
        "forecasts": object_forecasts([str(n) for n in times_listed], "forecasts"),
    }


def _named_heads(
    heads: list[ClassHead], package_name: str | None, package_version: str | None
) -> list[ClassHead]:
    """Keep the heads of the model asked for.

    Args:
        heads: The live class heads.
        package_name: The package name, or ``None`` for any.
        package_version: Its version, or ``None`` for any.

    Returns:
        The matching heads; all of them when no model was named.

    Raises:
        ApiError: ``invalid_parameter`` when a named model has none.
    """
    given = {"package_name": package_name, "package_version": package_version}
    given = {name: value for name, value in given.items() if value is not None}
    kept = [
        head
        for head in heads
        if all(getattr(head.deployment, name) == v for name, v in given.items())
    ]
    if given and not kept:
        live = [head.label()["model"] for head in heads]
        names = ", ".join(f"{m['name']} {m['version']}" for m in live)
        raise ApiError(
            "invalid_parameter",
            f"No live model with class probabilities is {' '.join(given.values())}. "
            f"Live ones: {names or 'none'}.",
            params=list(given),
            extra={"live_models": live},
        )
    return kept


def _ranked(
    head: ClassHead,
    name: str,
    from_night: date,
    to_night: date,
    limit: int,
    offset: int,
    include_sparse: bool,
    include_negative_flux: bool,
) -> dict[str, Any]:
    """Rank one model's objects.

    Args:
        head: The deployment head.
        name: The class as the model spells it.
        from_night: The first night.
        to_night: The last night, inclusive.
        limit: The most objects to list.
        offset: How many to skip.
        include_sparse: Whether to rank sparse scores too.
        include_negative_flux: Whether to rank scores from only negative
            flux too.

    Returns:
        The model, how many objects have their latest scores in the period,
        how many of those were left out as sparse, how many of the rest for
        having only negative flux, how many were considered
        and for how many of these the class is the most probable; the first
        night the head covers, with a caveat when that is after the period
        starts; and the page of objects.
    """
    rows = ClassScore.objects.filter(
        deployment=head.deployment,
        head=head.head,
        observed_mjd__gte=utc_to_mjd(night_start(from_night)),
        observed_mjd__lt=utc_to_mjd(night_start(to_night + timedelta(days=1))),
        probabilities__has_key=name,
    )
    dense = Q() if include_sparse else Q(sparse=False)
    considered = dense
    if not include_negative_flux:
        considered &= ~Q(caveats__contains=[{"code": NEGATIVE_FLUX_ONLY}])
    counts = rows.aggregate(
        in_period=Count("pk"),
        dense=Count("pk", filter=dense),
        considered=Count("pk", filter=considered),
        most_probable=Count("pk", filter=considered & Q(predicted_class=name)),
    )
    covers_from = _covers_from(head)
    caveats = []
    if covers_from is not None and covers_from > from_night:
        caveats.append(
            service_caveat(
                "partial_coverage",
                f"This model covers only the nights from {covers_from}, later "
                "than the start of the period.",
                covers_from_night=covers_from.isoformat(),
            )
        )
    return {
        **head.label(),
        "class": name,
        "objects_in_period": counts["in_period"],
        "sparse_left_out": counts["in_period"] - counts["dense"],
        "negative_flux_left_out": counts["dense"] - counts["considered"],
        "considered": counts["considered"],
        "most_probable": counts["most_probable"],
        "covers_from_night": None if covers_from is None else covers_from.isoformat(),
        "caveats": caveats,
        "objects": [
            _listed(row, name, offset + position)
            for position, row in enumerate(
                _by_score(rows.filter(considered), name)[offset : offset + limit], 1
            )
        ],
    }


def _by_score(rows: QuerySet, name: str) -> QuerySet:
    """Order scores by the class's probability.

    Args:
        rows: The class scores.
        name: The class.

    Returns:
        The scores with their ``probability``, highest first, then the later
        observed, then by ``diaObjectId``, so that pages do not overlap.
    """
    return (
        rows.annotate(
            probability=Cast(KeyTextTransform(name, "probabilities"), FloatField()),
            dia_object_id=F("rubin_object__dia_object_id"),
        )
        .order_by("-probability", "-observed_mjd", "dia_object_id")
        .only(
            "dia_source_id",
            "observed_mjd",
            "probabilities",
            "predicted_class",
            "n_points",
            "caveats",
            "sparse",
        )
    )


def _covers_from(head: ClassHead) -> date | None:
    """Find the first night a head was owed outcomes for.

    Args:
        head: The deployment head.

    Returns:
        The night it was first enabled, or ``None`` when it never was.
    """
    first = HeadRevision.objects.filter(
        deployment=head.deployment, head=head.head, enabled=True
    ).aggregate(first=Min("effective_at"))["first"]
    return None if first is None else night_of(first)


def _listed(row: ClassScore, name: str, rank: int) -> dict[str, Any]:
    """Describe one ranked object.

    Args:
        row: Its scores, with ``probability`` and ``dia_object_id``.
        name: The class asked for.
        rank: Its place in the list, from 1.

    Returns:
        The object, its probability for the class, its most probable class
        and that one's probability, their calibration mark, and the
        detection, number of points and caveats behind them. ``input``
        holds the detection only; ``_add_inputs`` adds the brokers.
    """
    observed = mjd_to_utc(row.observed_mjd)
    return {
        "rank": rank,
        "dia_object_id": row.dia_object_id,
        "probability": row.probability,
        "predicted_class": row.predicted_class,
        "predicted_probability": row.probabilities[row.predicted_class],
        "calibration": UNCALIBRATED,
        "input": alert_input(row.dia_source_id),
        "observed_utc": iso(observed),
        "night": night_of(observed).isoformat(),
        "n_points": row.n_points,
        "caveats": describe_caveats(row.caveats),
    }


def _add_inputs(lists: list[dict[str, Any]]) -> None:
    """Name the brokers that delivered each listed detection.

    Args:
        lists: The ranked lists, changed in place.
    """
    entries = [entry for ranked in lists for entry in ranked["objects"]]
    brokers = brokers_by(
        "detection__dia_source_id",
        detection__dia_source_id__in={e["input"]["detection_id"] for e in entries},
    )
    for entry in entries:
        detection = entry["input"]["detection_id"]
        entry["input"] = alert_input(detection, brokers[detection])
