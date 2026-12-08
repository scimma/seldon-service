"""How far later measurements fell from the flux forecasts made before them.

Each measurement of an object observed after the last point of a flux
forecast's input packet, in a band the forecast covers, is compared with
the most recent such forecast from each deployment head across all of the
object's stored forecasts: the forecast whose packet ended latest before the
measurement, and among forecasts ending together the one stored last. Only
that forecast is used; if it does not cover the measurement's band or time,
the measurement is not compared with an older one. The forecast flux and
uncertainty are interpolated linearly in time between the two grid points
around the measurement; a measurement outside the grid, or where the
interpolated uncertainty is not positive, is skipped. Forecasts are
converted to nJy through the zero point they state, the unit measurements
are stored in. The residual is (observed minus forecast) divided by the
forecast uncertainty, so a measurement brighter than forecast is positive.

A comparison row belongs to the night its forecast's detection was
observed. Forecasts are chosen from their metadata first and their
payloads decoded one at a time, only for forecasts some measurement is
compared with, so an object with many forecasts never holds more than one
decoded payload.
"""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from seldon.domain.contract.packets import LSST_SURVEY
from seldon.domain.intake.light_curve import observed_key
from seldon.models import night_of
from seldon.read import mjd_to_utc, to_light_curve_unit

#: The version of the rules above. Change it whenever they change, so the
#: stored comparison is rebuilt under the new rules.
RULES_VERSION = 1

#: The histogram's bin width and range, in units of the forecast uncertainty.
BIN_WIDTH = 0.5
LIMIT = 5.0
BIN_COUNT = int(round(2 * LIMIT / BIN_WIDTH))

#: The bins for residuals below and at or above the plotted range.
BELOW = -1
ABOVE = BIN_COUNT


class Measurement(Protocol):
    """What the comparison reads from a light-curve point."""

    observed_mjd: float
    observed_key: int
    band: str
    flux: float
    flux_err: float


@dataclass(frozen=True)
class ForecastRef:
    """One flux forecast without its payload.

    Attributes:
        product_id: The stored product's id.
        deployment_id: The deployment that made it.
        head: The head that made it.
        dia_source_id: The forecast detection's ``diaSourceId``.
        observed_mjd: When the forecast detection was observed, MJD TAI.
        packet_end_mjd: The time of the input packet's last point, MJD TAI.
    """

    product_id: int
    deployment_id: int
    head: str
    dia_source_id: int
    observed_mjd: float
    packet_end_mjd: float


@dataclass(frozen=True)
class ComparedRow:
    """One measurement compared with one forecast.

    Attributes:
        band: The measurement's band.
        observed_mjd: When it was observed, MJD TAI.
        observed_flux: Its flux, nJy.
        observed_flux_err: Its uncertainty, nJy.
        deployment_id: The forecast's deployment.
        head: The forecast's head.
        forecast_dia_source_id: The forecast detection's ``diaSourceId``.
        forecast_night: The night the forecast detection was observed.
        forecast_flux: The forecast flux at the measurement, nJy.
        forecast_flux_err: The forecast uncertainty there, nJy.
        residual: Observed minus forecast, over the forecast uncertainty.
        bin: The residual's histogram bin.
    """

    band: str
    observed_mjd: float
    observed_flux: float
    observed_flux_err: float
    deployment_id: int
    head: str
    forecast_dia_source_id: int
    forecast_night: date
    forecast_flux: float
    forecast_flux_err: float
    residual: float
    bin: int


def packet_end(light_curve: dict[str, Any] | None, observed_mjd: float) -> float:
    """Find when a forecast's input packet ends.

    Args:
        light_curve: The packet the package was given.
        observed_mjd: The forecast detection's observation time, MJD TAI.

    Returns:
        The time of the packet's last point; the detection's own
        observation time when the packet lists no points.
    """
    points = (light_curve or {}).get("points") or []
    times = [point["time"] for point in points if "time" in point]
    return max(times) if times else observed_mjd


def grids(payload: dict[str, Any]) -> dict[str, tuple[list[float], ...]]:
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
    found = {}
    for band, rows in by_band.items():
        rows.sort()
        found[band] = tuple(list(column) for column in zip(*rows))
    return found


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


def residual_bin(residual: float) -> int:
    """Place a residual in the histogram.

    Args:
        residual: The residual, in units of the forecast uncertainty.

    Returns:
        Its bin, lower edge inclusive; :data:`BELOW` below ``-LIMIT`` and
        :data:`ABOVE` at or above ``LIMIT``.
    """
    if residual < -LIMIT:
        return BELOW
    if residual >= LIMIT:
        return ABOVE
    return min(BIN_COUNT - 1, math.floor((residual + LIMIT) / BIN_WIDTH))


def assign(
    forecasts: Iterable[ForecastRef], points: Iterable[Measurement]
) -> dict[ForecastRef, list[Measurement]]:
    """Choose, per deployment head, the forecast each measurement is compared with.

    Args:
        forecasts: The object's flux forecasts, in the order they were
            stored.
        points: The object's measurements.

    Returns:
        Each forecast some measurement is compared with, and those
        measurements.
    """
    by_head: dict[tuple[int, str], list[ForecastRef]] = defaultdict(list)
    for forecast in forecasts:
        by_head[(forecast.deployment_id, forecast.head)].append(forecast)
    measurements = list(points)
    chosen: dict[ForecastRef, list[Measurement]] = defaultdict(list)
    for series in by_head.values():
        # A stable sort keeps the stored order among equal packet ends, so
        # the last stored of them is the one found.
        series.sort(key=lambda forecast: observed_key(forecast.packet_end_mjd))
        ends = [observed_key(forecast.packet_end_mjd) for forecast in series]
        for point in measurements:
            latest = bisect_right(ends, point.observed_key - 1) - 1
            if latest >= 0:
                chosen[series[latest]].append(point)
    return chosen


def compare_object(
    forecasts: Iterable[ForecastRef],
    points: Iterable[Measurement],
    load_payload: Callable[[int], dict[str, Any]],
) -> list[ComparedRow]:
    """Compare one object's later measurements with its flux forecasts.

    Args:
        forecasts: The object's flux forecasts without payloads, in the order
            they were stored.
        points: The object's measurements.
        load_payload: Fetches one forecast's flux series by product id.

    Returns:
        One row per compared measurement and deployment head.
    """
    rows = []
    for forecast, compared in assign(forecasts, points).items():
        forecast_grids = grids(load_payload(forecast.product_id))
        night = night_of(mjd_to_utc(forecast.observed_mjd))
        for point in compared:
            grid = forecast_grids.get(point.band)
            if grid is None:
                continue
            found = interpolate(*grid, point.observed_mjd)
            if found is None:
                continue
            flux, flux_err = found
            if flux_err <= 0:
                continue
            residual = (point.flux - flux) / flux_err
            rows.append(
                ComparedRow(
                    band=point.band,
                    observed_mjd=point.observed_mjd,
                    observed_flux=point.flux,
                    observed_flux_err=point.flux_err,
                    deployment_id=forecast.deployment_id,
                    head=forecast.head,
                    forecast_dia_source_id=forecast.dia_source_id,
                    forecast_night=night,
                    forecast_flux=flux,
                    forecast_flux_err=flux_err,
                    residual=residual,
                    bin=residual_bin(residual),
                )
            )
        del forecast_grids
    return rows
