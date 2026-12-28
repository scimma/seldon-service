"""Read the stored forecast-versus-later-data comparison.

The comparison is computed ahead of time by ``seldon.comparison.refresh``;
this module only reads it. A request reads one page of rows, in order of
absolute residual, sums the per-night counts for each compared model's
totals and histograms, and aggregates the shared-measurement pairs in the
database for the head-to-head figures, so its Python work and the rows it
loads do not grow with how many forecasts are stored; the database's
aggregation of the pairs grows with how many fall in the night range.
The rules the comparison follows are stated in ``seldon.comparison.compute``.
"""

from datetime import date
from typing import Any

from django.db import models

from seldon.comparison.compute import (
    ABOVE,
    BELOW,
    BIN_COUNT,
    BIN_WIDTH,
    LIMIT,
    RULES_VERSION,
)
from seldon.models import (
    ComparisonCount,
    ComparisonPair,
    ComparisonRow,
    ComparisonState,
    ModelDeployment,
)
from seldon.read import FLUX_UNIT, deployment_label, iso, mjd_to_utc
from seldon.read.labels import alert_input, model_label

COMPARISON_DEFINITION = (
    "Each measurement observed after the last point of a flux forecast's "
    "input packet, in a band the forecast covers, against the most recent "
    "such forecast from each compared deployment (the live deployments that "
    "declare a flux head or have stored a flux forecast, at most the two "
    "registered last). Forecast flux and "
    "uncertainty are interpolated linearly in time between grid points and "
    "converted to nJy through the forecast's zero point; measurements outside "
    "the grid, or where the forecast uncertainty is zero, are skipped. "
    "Residual: (observed minus forecast) divided by the forecast uncertainty. "
    "With two compared deployments, each one's histograms cover the shared "
    "set: the measurements for which both chosen forecasts were made from the "
    "same detection. On each shared measurement the closer forecast is the "
    "one with the smaller absolute error (distance from the measured flux), "
    "and the median difference is the newer deployment's absolute error "
    "minus the older one's, so a negative value means the newer deployment "
    "was closer. A measurement belongs to the night its forecast's detection "
    "was observed, and the night range selects by that night, so a past "
    "range can change when a newer forecast arrives."
)

SAMPLE_NOTE = (
    "The sample covers only objects whose later detections the brokers "
    "delivered: an object that faded below detection, or whose later alerts "
    "no broker sent, has no later measurement to compare."
)


def stored_comparison(
    from_night: date | None,
    to_night: date | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    """Read one page of the stored comparison, with each model's figures.

    Args:
        from_night: Only forecasts whose detection was observed on this
            night or later; ``None`` for no lower bound.
        to_night: Only forecasts whose detection was observed on this night
            or earlier; ``None`` for no upper bound.
        limit: The most rows to return.
        offset: How many rows to skip.

    Returns:
        The definition, the note on what the sample leaves out (also given
        as a caveat), the range, the flux unit, when the comparison was last
        updated and whether it is still being built, the total number of
        compared measurements, one page of rows (largest absolute residual
        first, then in the order they were stored), one block per compared
        model (earlier-registered first) and, with two compared models, the
        head-to-head figures per band. With two models each model's
        histograms cover the shared set; with one they cover all its
        measurements. While the comparison is being built there are no rows,
        models or head-to-head figures, and a caveat says so.

    Raises:
        ValueError: If the range is reversed.
    """
    if from_night is not None and to_night is not None and from_night > to_night:
        raise ValueError("the first night is after the last")
    state = ComparisonState.objects.first()
    building = (
        state is None or state.rules_version != RULES_VERSION or not state.complete
    )
    result: dict[str, Any] = {
        "definition": COMPARISON_DEFINITION,
        "note": SAMPLE_NOTE,
        "caveats": [
            {"code": "later_detections_only", "message": SAMPLE_NOTE, "detail": {}}
        ],
        "from_night": None if from_night is None else from_night.isoformat(),
        "to_night": None if to_night is None else to_night.isoformat(),
        "flux_unit": FLUX_UNIT,
        "updated_at": None if state is None else iso(state.updated_at),
        "building": building,
        "total": 0,
        "rows": [],
        "models": [],
        "head_to_head": None,
    }
    if building:
        result["caveats"].append(
            {
                "code": "comparison_building",
                "message": "The comparison is still being built, so no rows or "
                "figures are given yet; ask again in a few minutes.",
                "detail": {},
            }
        )
        return result
    in_range = models.Q()
    if from_night is not None:
        in_range &= models.Q(forecast_night__gte=from_night)
    if to_night is not None:
        in_range &= models.Q(forecast_night__lte=to_night)
    compared = list(state.compared)
    deployments = ModelDeployment.objects.in_bulk(compared)
    labels = {pk: _deployment(deployments[pk]) for pk in compared if pk in deployments}
    counts = (
        ComparisonCount.objects.filter(in_range, deployment_id__in=compared)
        .values("deployment_id", "band", "bin", "shared")
        .annotate(count=models.Sum("count"))
    )
    paired = len(compared) == 2
    histogram_bins: dict[int, dict[str, dict[int, int]]] = {pk: {} for pk in compared}
    shared = dict.fromkeys(compared, 0)
    outside = dict.fromkeys(compared, 0)
    bands: set[str] = set()
    for count in counts:
        pk = count["deployment_id"]
        bands.add(count["band"])
        if count["shared"]:
            shared[pk] += count["count"]
        else:
            outside[pk] += count["count"]
        if count["shared"] or not paired:
            by_band = histogram_bins[pk].setdefault(count["band"], {})
            by_band[count["bin"]] = by_band.get(count["bin"], 0) + count["count"]
    result["models"] = [
        {
            **labels[pk],
            "shared": shared[pk],
            "outside_shared": outside[pk],
            "histograms": [
                _histogram(band, bins)
                for band, bins in sorted(histogram_bins[pk].items())
            ],
        }
        for pk in compared
        if pk in labels
    ]
    result["total"] = sum(shared.values()) + sum(outside.values())
    if paired and all(pk in labels for pk in compared):
        result["head_to_head"] = _head_to_head(
            in_range, compared[0], compared[1], labels, bands
        )
    page = (
        ComparisonRow.objects.filter(in_range, deployment_id__in=compared)
        .select_related("deployment")
        .order_by("-abs_residual", "id")[offset : offset + limit]
    )
    result["rows"] = [_row(row) for row in page]
    return result


class _Median(models.Aggregate):
    """The median of an expression, as the database computes it."""

    function = "percentile_cont"
    template = "%(function)s(0.5) WITHIN GROUP (ORDER BY %(expressions)s)"
    output_field = models.FloatField()


def _deployment(deployment: ModelDeployment) -> dict[str, Any]:
    """Name a compared deployment as the API gives it.

    Args:
        deployment: The deployment.

    Returns:
        Its label, package name and package version, and the model and
        input members of the response contract.
    """
    return {
        "deployment": deployment_label(
            deployment.package_name, deployment.package_version
        ),
        "package_name": deployment.package_name,
        "package_version": deployment.package_version,
        "model": model_label(deployment.package_name, deployment.package_version),
        "input": alert_input(),
    }


def _head_to_head(
    in_range: models.Q,
    older: int,
    newer: int,
    labels: dict[int, dict[str, Any]],
    bands: set[str],
) -> dict[str, Any]:
    """Compare the two models on their shared measurements, per band.

    Args:
        in_range: The night-range filter.
        older: The earlier-registered compared deployment.
        newer: The later-registered compared deployment.
        labels: Each compared deployment's name.
        bands: Every band either model has compared measurements in.

    Returns:
        Both deployments' names and, per band, how many shared measurements
        there are, how often each model was closer, the ties, and the median
        of the newer model's absolute error minus the older one's (negative
        when the newer model was closer).
    """
    newer_error = models.F("newer_abs_error")
    older_error = models.F("older_abs_error")
    found = {
        row["band"]: row
        for row in ComparisonPair.objects.filter(
            in_range, older_deployment_id=older, newer_deployment_id=newer
        )
        .values("band")
        .annotate(
            shared=models.Count("id"),
            newer_closer=models.Count(
                "id", filter=models.Q(newer_abs_error__lt=older_error)
            ),
            older_closer=models.Count(
                "id", filter=models.Q(older_abs_error__lt=newer_error)
            ),
            ties=models.Count("id", filter=models.Q(newer_abs_error=older_error)),
            median_difference=_Median(newer_error - older_error),
        )
    }
    return {
        "older": labels[older],
        "newer": labels[newer],
        "bands": [
            found.get(
                band,
                {
                    "band": band,
                    "shared": 0,
                    "newer_closer": 0,
                    "older_closer": 0,
                    "ties": 0,
                    "median_difference": None,
                },
            )
            for band in sorted(bands)
        ],
    }


def _histogram(band: str, bins: dict[int, int]) -> dict[str, Any]:
    """Lay out one band's counts as a histogram.

    Args:
        band: The band.
        bins: Count per bin, as stored.

    Returns:
        The band, the count, each bin's lower and upper edge (lower
        inclusive) and count, how many fell below ``-LIMIT`` or at or above
        ``LIMIT``, the share within one sigma, and the edges of the bin
        holding the median (an open edge is ``None``).
    """
    count = sum(bins.values())
    within = sum(
        bins.get(i, 0)
        for i in range(BIN_COUNT)
        if -1.0 <= _edges(i)[0] and _edges(i)[1] <= 1.0
    )
    return {
        "band": band,
        "count": count,
        "within_one_sigma": within / count if count else None,
        "median_bin": _median_bin(bins, count),
        "bin_width": BIN_WIDTH,
        "bins": [
            {"low": low, "high": high, "count": bins.get(i, 0)}
            for i, (low, high) in ((i, _edges(i)) for i in range(BIN_COUNT))
        ],
        "below": bins.get(BELOW, 0),
        "above": bins.get(ABOVE, 0),
    }


def _median_bin(bins: dict[int, int], count: int) -> dict[str, float | None] | None:
    """Find the histogram bin holding the median residual.

    Args:
        bins: Count per bin, as stored.
        count: The total count.

    Returns:
        The bin's lower and upper edge, ``None`` for the open edge of the
        below or above range; ``None`` when there is nothing to count.
    """
    if not count:
        return None
    middle = (count + 1) // 2
    seen = 0
    for index in [BELOW, *range(BIN_COUNT), ABOVE]:
        seen += bins.get(index, 0)
        if seen >= middle:
            break
    if index == BELOW:
        return {"low": None, "high": -LIMIT}
    if index == ABOVE:
        return {"low": LIMIT, "high": None}
    low, high = _edges(index)
    return {"low": low, "high": high}


def _edges(index: int) -> tuple[float, float]:
    """Give a plotted histogram bin's lower and upper edge.

    Args:
        index: The bin, from 0 to the bin count less one.

    Returns:
        Its lower (inclusive) and upper edge, in forecast uncertainties.
    """
    return -LIMIT + index * BIN_WIDTH, -LIMIT + (index + 1) * BIN_WIDTH


def _row(row: ComparisonRow) -> dict[str, Any]:
    """Shape one stored row as the API gives it.

    Args:
        row: The row, with its deployment loaded.

    Returns:
        The object, band, observation time, observed flux, the forecast's
        deployment label, head and detection, forecast flux and uncertainty,
        and residual.
    """
    return {
        "dia_object_id": row.dia_object_id,
        "band": row.band,
        "observed_mjd": row.observed_mjd,
        "observed_utc": iso(mjd_to_utc(row.observed_mjd)),
        "observed_flux": row.observed_flux,
        "observed_flux_err": row.observed_flux_err,
        **_deployment(row.deployment),
        "input": alert_input(row.forecast_dia_source_id),
        "head": row.head,
        "forecast_dia_source_id": row.forecast_dia_source_id,
        "forecast_flux": row.forecast_flux,
        "forecast_flux_err": row.forecast_flux_err,
        "residual": row.residual,
    }
