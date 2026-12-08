"""Read the stored forecast-versus-later-data comparison.

The comparison is computed ahead of time by ``seldon.comparison.refresh``;
this module only reads it. A request reads one page of rows, in order of
absolute residual, and sums the per-night counts for the totals and the
histograms, so its cost does not depend on how many forecasts are stored.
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
from seldon.models import ComparisonCount, ComparisonRow, ComparisonState
from seldon.read import FLUX_UNIT, deployment_label, iso, mjd_to_utc

COMPARISON_DEFINITION = (
    "Each measurement observed after the last point of a flux forecast's "
    "input packet, in a band the forecast covers, against the most recent "
    "such forecast from each deployment head among all stored forecasts. "
    "Forecast flux and uncertainty are interpolated linearly in time between "
    "grid points and converted to nJy through the forecast's zero point; "
    "measurements outside the grid, or where the forecast uncertainty is "
    "zero, are skipped. Residual: (observed minus forecast) divided by the "
    "forecast uncertainty. A measurement belongs to the night its forecast's "
    "detection was observed, and the night range selects by that night, so a "
    "past range can change when a newer forecast arrives."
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
    """Read one page of the stored comparison, with its totals and histograms.

    Args:
        from_night: Only forecasts whose detection was observed on this
            night or later; ``None`` for no lower bound.
        to_night: Only forecasts whose detection was observed on this night
            or earlier; ``None`` for no upper bound.
        limit: The most rows to return.
        offset: How many rows to skip.

    Returns:
        The definition, the note on what the sample leaves out, the range,
        the flux unit, when the comparison was last updated and whether it is
        still being built, the total number of compared measurements, one
        page of rows (largest absolute residual first, then in the order they
        were stored), and per band a histogram of the residuals. While the
        comparison is being built there are no rows and no histograms.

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
        "from_night": None if from_night is None else from_night.isoformat(),
        "to_night": None if to_night is None else to_night.isoformat(),
        "flux_unit": FLUX_UNIT,
        "updated_at": None if state is None else iso(state.updated_at),
        "building": building,
        "total": 0,
        "rows": [],
        "histograms": [],
    }
    if building:
        return result
    in_range = models.Q()
    if from_night is not None:
        in_range &= models.Q(forecast_night__gte=from_night)
    if to_night is not None:
        in_range &= models.Q(forecast_night__lte=to_night)
    counts = (
        ComparisonCount.objects.filter(in_range)
        .values("band", "bin")
        .annotate(count=models.Sum("count"))
    )
    by_band: dict[str, dict[int, int]] = {}
    for count in counts:
        by_band.setdefault(count["band"], {})[count["bin"]] = count["count"]
    result["histograms"] = [
        _histogram(band, bins) for band, bins in sorted(by_band.items())
    ]
    result["total"] = sum(histogram["count"] for histogram in result["histograms"])
    page = (
        ComparisonRow.objects.filter(in_range)
        .select_related("deployment")
        .order_by("-abs_residual", "id")[offset : offset + limit]
    )
    result["rows"] = [_row(row) for row in page]
    return result


def _histogram(band: str, bins: dict[int, int]) -> dict[str, Any]:
    """Lay out one band's counts as a histogram.

    Args:
        band: The band.
        bins: Count per bin, as stored.

    Returns:
        The band, the count, each bin's lower and upper edge (lower
        inclusive) and count, and how many fell below ``-LIMIT`` or at or
        above ``LIMIT``.
    """
    return {
        "band": band,
        "count": sum(bins.values()),
        "bin_width": BIN_WIDTH,
        "bins": [
            {
                "low": -LIMIT + i * BIN_WIDTH,
                "high": -LIMIT + (i + 1) * BIN_WIDTH,
                "count": bins.get(i, 0),
            }
            for i in range(BIN_COUNT)
        ],
        "below": bins.get(BELOW, 0),
        "above": bins.get(ABOVE, 0),
    }


def _row(row: ComparisonRow) -> dict[str, Any]:
    """Shape one stored row as the API gives it.

    Args:
        row: The row, with its deployment loaded.

    Returns:
        The object, band, observation time, observed flux, the forecast's
        deployment label, head and detection, forecast flux and uncertainty,
        and residual.
    """
    deployment = row.deployment
    return {
        "dia_object_id": row.dia_object_id,
        "band": row.band,
        "observed_mjd": row.observed_mjd,
        "observed_utc": iso(mjd_to_utc(row.observed_mjd)),
        "observed_flux": row.observed_flux,
        "observed_flux_err": row.observed_flux_err,
        "deployment": deployment_label(
            deployment.package_name, deployment.package_version
        ),
        "package_name": deployment.package_name,
        "package_version": deployment.package_version,
        "head": row.head,
        "forecast_dia_source_id": row.forecast_dia_source_id,
        "forecast_flux": row.forecast_flux,
        "forecast_flux_err": row.forecast_flux_err,
        "residual": row.residual,
    }
