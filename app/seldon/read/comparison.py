"""How far later measurements fell from the flux forecasts made before them.

Each measurement of an object observed after the last point of a flux
forecast's input packet, in a band the forecast covers, is compared with
the most recent such forecast from each deployment head: the forecast
whose packet ended latest before the measurement. Only that forecast is
used; if it does not cover the measurement's band or time, the measurement
is not compared with an older one. The forecast flux and uncertainty are
interpolated linearly in time between the two grid points around the
measurement; a measurement outside the grid, or where the interpolated
uncertainty is not positive, is skipped. Forecasts are converted to nJy
through the zero point they state, the unit measurements are stored in.
The residual is (observed minus forecast) divided by the forecast
uncertainty, so a measurement brighter than forecast is positive.
"""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from seldon_model_contract import OutputKind

from seldon.domain.contract.packets import LSST_SURVEY
from seldon.domain.intake.light_curve import observed_key
from seldon.models import LightCurvePoint, Product
from seldon.read import (
    FLUX_UNIT,
    deployment_label,
    iso,
    mjd_to_utc,
    night_start,
    to_light_curve_unit,
    utc_to_mjd,
)

COMPARISON_DEFINITION = (
    "Each measurement observed after the last point of a flux forecast's "
    "input packet, in a band the forecast covers, against the most recent "
    "such forecast from each deployment head. Forecast flux and uncertainty "
    "are interpolated linearly in time between grid points and converted to "
    "nJy through the forecast's zero point; measurements outside the grid, "
    "or where the forecast uncertainty is zero, are skipped. Residual: "
    "(observed minus forecast) divided by the forecast uncertainty. The "
    "night range selects forecasts by the night their detection was "
    "observed."
)

SAMPLE_NOTE = (
    "The sample covers only objects whose later detections the brokers "
    "delivered: an object that faded below detection, or whose later alerts "
    "no broker sent, has no later measurement to compare."
)


@dataclass
class _Forecast:
    """One flux forecast, ready to compare.

    Attributes:
        dia_source_id: The forecast detection's ``diaSourceId``.
        packet_end_key: The packet's last point, as an observation key.
        grids: Per LSST band, the grid times in order and the flux and
            uncertainty at each, in nJy.
    """

    dia_source_id: int
    packet_end_key: int
    grids: dict[str, tuple[list[float], list[float], list[float]]] = field(
        default_factory=dict
    )


def _packet_end(product: Product) -> float:
    """Find when a forecast's input packet ends.

    Args:
        product: The product, with its detection loaded.

    Returns:
        The time of the packet's last point, MJD TAI; the forecast
        detection's own observation time when the stored packet lists no
        points.
    """
    points = (product.light_curve or {}).get("points") or []
    times = [point["time"] for point in points if "time" in point]
    return max(times) if times else product.claim.detection.observed_mjd


def _grids(payload: dict[str, Any]) -> dict[str, tuple[list[float], ...]]:
    """Split a flux series into one time-ordered grid per LSST band, in nJy.

    Args:
        payload: The product's flux series.

    Returns:
        Per band, the grid times and the flux and uncertainty at each.
    """
    zero_point = payload["zero_point"]
    by_band: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for time, (survey, band), flux, flux_err in zip(
        payload["times"], payload["bands"], payload["flux"], payload["flux_err"]
    ):
        if survey == LSST_SURVEY:
            by_band[band].append(
                (
                    time,
                    to_light_curve_unit(flux, zero_point),
                    to_light_curve_unit(flux_err, zero_point),
                )
            )
    grids = {}
    for band, rows in by_band.items():
        rows.sort()
        grids[band] = tuple(list(column) for column in zip(*rows))
    return grids


def interpolate(
    times: list[float], values: list[float], errors: list[float], at: float
) -> tuple[float, float] | None:
    """Interpolate a forecast linearly in time.

    Args:
        times: The grid times, in order.
        values: The flux at each time.
        errors: The uncertainty at each time.
        at: The time to interpolate at.

    Returns:
        The flux and uncertainty at ``at``, or ``None`` when it is outside
        the grid.
    """
    if not times or at < times[0] or at > times[-1]:
        return None
    right = bisect_left(times, at)
    if times[right] == at:
        return values[right], errors[right]
    left = right - 1
    weight = (at - times[left]) / (times[right] - times[left])
    return (
        values[left] + weight * (values[right] - values[left]),
        errors[left] + weight * (errors[right] - errors[left]),
    )


def _histogram(
    residuals: list[float], bin_width: float, limit: float
) -> dict[str, Any]:
    """Count residuals in equal bins.

    Args:
        residuals: The residuals.
        bin_width: Each bin's width, in units of the forecast uncertainty.
        limit: The bins run from ``-limit`` to ``limit``.

    Returns:
        The count, each bin's lower and upper edge (lower inclusive) and
        count, and how many fell below ``-limit`` or at or above ``limit``.
    """
    edges = int(round(2 * limit / bin_width))
    counts = [0] * edges
    below = above = 0
    for residual in residuals:
        if residual < -limit:
            below += 1
        elif residual >= limit:
            above += 1
        else:
            counts[min(edges - 1, math.floor((residual + limit) / bin_width))] += 1
    return {
        "count": len(residuals),
        "bin_width": bin_width,
        "bins": [
            {
                "low": -limit + i * bin_width,
                "high": -limit + (i + 1) * bin_width,
                "count": count,
            }
            for i, count in enumerate(counts)
        ],
        "below": below,
        "above": above,
    }


def forecast_comparison(
    from_night: date | None = None,
    to_night: date | None = None,
    bin_width: float = 0.5,
    limit: float = 5.0,
) -> dict[str, Any]:
    """Compare later measurements with the flux forecasts made before them.

    Args:
        from_night: Only forecasts whose detection was observed on this
            night or later; ``None`` for no lower bound.
        to_night: Only forecasts whose detection was observed on this night
            or earlier; ``None`` for no upper bound.
        bin_width: The histogram bin width, in units of the forecast
            uncertainty.
        limit: The histograms run from ``-limit`` to ``limit``.

    Returns:
        The definition, the note on what the sample leaves out, the range,
        the flux unit, one row per compared measurement (object, band,
        observation time, observed flux, the forecast's deployment label,
        head and detection, forecast flux and uncertainty, and residual),
        largest absolute residual first, and per band a histogram of the
        residuals.

    Raises:
        ValueError: If the range is reversed or the bins are not positive.
    """
    if from_night is not None and to_night is not None and from_night > to_night:
        raise ValueError("the first night is after the last")
    if bin_width <= 0 or limit <= 0:
        raise ValueError("the bin width and limit must be positive")
    products = Product.objects.filter(
        output_kind=OutputKind.FLUX_SERIES
    ).select_related("claim__detection__rubin_object", "claim__deployment")
    if from_night is not None:
        products = products.filter(
            claim__detection__observed_mjd__gte=utc_to_mjd(night_start(from_night))
        )
    if to_night is not None:
        end = night_start(to_night + timedelta(days=1))
        products = products.filter(claim__detection__observed_mjd__lt=utc_to_mjd(end))

    # Per object and deployment head, the forecasts in packet-end order;
    # among forecasts ending together, the last stored counts.
    forecasts: dict[int, dict[tuple[int, str], list[_Forecast]]] = defaultdict(
        lambda: defaultdict(list)
    )
    labels: dict[tuple[int, str], dict[str, str]] = {}
    for product in products.order_by("stored_at", "pk"):
        claim = product.claim
        key = (claim.deployment_id, claim.head)
        labels[key] = {
            "deployment": deployment_label(
                claim.deployment.package_name, claim.deployment.package_version
            ),
            "package_name": claim.deployment.package_name,
            "package_version": claim.deployment.package_version,
            "head": claim.head,
        }
        forecasts[claim.detection.rubin_object.dia_object_id][key].append(
            _Forecast(
                dia_source_id=claim.detection.dia_source_id,
                packet_end_key=observed_key(_packet_end(product)),
                grids=_grids(product.payload),
            )
        )
    for by_head in forecasts.values():
        for series in by_head.values():
            series.sort(key=lambda forecast: forecast.packet_end_key)

    points: dict[int, list[LightCurvePoint]] = defaultdict(list)
    for point in LightCurvePoint.objects.filter(
        dia_object_id__in=list(forecasts)
    ).order_by("observed_mjd", "band"):
        points[point.dia_object_id].append(point)

    rows = []
    for dia_object_id, by_head in forecasts.items():
        for key, series in by_head.items():
            ends = [forecast.packet_end_key for forecast in series]
            for point in points[dia_object_id]:
                latest = bisect_right(ends, point.observed_key - 1) - 1
                if latest < 0:
                    continue
                forecast = series[latest]
                grid = forecast.grids.get(point.band)
                if grid is None:
                    continue
                found = interpolate(*grid, point.observed_mjd)
                if found is None:
                    continue
                flux, flux_err = found
                if flux_err <= 0:
                    continue
                rows.append(
                    {
                        "dia_object_id": dia_object_id,
                        "band": point.band,
                        "observed_mjd": point.observed_mjd,
                        "observed_utc": iso(mjd_to_utc(point.observed_mjd)),
                        "observed_flux": point.flux,
                        "observed_flux_err": point.flux_err,
                        **labels[key],
                        "forecast_dia_source_id": forecast.dia_source_id,
                        "forecast_flux": flux,
                        "forecast_flux_err": flux_err,
                        "residual": (point.flux - flux) / flux_err,
                    }
                )
    rows.sort(key=lambda row: -abs(row["residual"]))

    by_band: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        by_band[row["band"]].append(row["residual"])
    return {
        "definition": COMPARISON_DEFINITION,
        "note": SAMPLE_NOTE,
        "from_night": None if from_night is None else from_night.isoformat(),
        "to_night": None if to_night is None else to_night.isoformat(),
        "flux_unit": FLUX_UNIT,
        "rows": rows,
        "histograms": [
            {"band": band, **_histogram(residuals, bin_width, limit)}
            for band, residuals in sorted(by_band.items())
        ],
    }
