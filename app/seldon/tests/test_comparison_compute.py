"""Tests for comparing one object's measurements with its flux forecasts.

These drive ``compare_object`` directly with forecast metadata, measurements
and payloads held in memory, so they need no database. Times are MJD TAI;
MJD 61000 falls on the night of 20 November 2025.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.test import SimpleTestCase

from seldon.comparison.compute import (
    ABOVE,
    BELOW,
    BIN_COUNT,
    ForecastRef,
    compare_object,
    pair_rows,
    residual_bin,
)
from seldon.domain.intake.light_curve import observed_key


@dataclass
class Point:
    """A measurement as the comparison reads it."""

    observed_mjd: float
    flux: float
    band: str = "g"
    flux_err: float = 5.0
    observed_key: int = field(init=False)

    def __post_init__(self) -> None:
        """Round the observation time as stored points are."""
        self.observed_key = observed_key(self.observed_mjd)


def flat(value: float, start: float, end: float, band: str = "g") -> dict[str, Any]:
    """A flux series of ``value`` +/- 10 nJy from ``start`` to ``end``.

    Args:
        value: The flux, nJy.
        start: The first grid time.
        end: The last grid time.
        band: The LSST band.

    Returns:
        The payload, at the nJy zero point.
    """
    return {
        "times": [start, end],
        "bands": [["lsst", band], ["lsst", band]],
        "flux": [value, value],
        "flux_err": [10.0, 10.0],
        "zero_point": 31.4,
    }


def ref(
    product_id: int,
    packet_end: float,
    observed: float | None = None,
    deployment_id: int = 1,
    head: str = "flux_forecast",
) -> ForecastRef:
    """A forecast whose packet ends at ``packet_end``.

    Args:
        product_id: Its product id, also used as its ``diaSourceId``.
        packet_end: When its packet ends.
        observed: When its detection was observed; the packet end by default.
        deployment_id: Its deployment.
        head: Its head.

    Returns:
        The forecast.
    """
    return ForecastRef(
        product_id=product_id,
        deployment_id=deployment_id,
        head=head,
        dia_source_id=product_id,
        observed_mjd=packet_end if observed is None else observed,
        packet_end_mjd=packet_end,
    )


class CompareObjectTests(SimpleTestCase):
    """One object's measurements against the forecast before each."""

    def setUp(self) -> None:
        """Record which payloads each test loads."""
        self.loaded: list[int] = []
        self.payloads: dict[int, dict[str, Any]] = {}

    def load(self, product_id: int) -> dict[str, Any]:
        """Hand out a payload and note that it was loaded.

        Args:
            product_id: The forecast's product id.

        Returns:
            Its payload.
        """
        self.loaded.append(product_id)
        return self.payloads[product_id]

    def test_newer_forecast_before_the_measurement_is_the_one_used(self) -> None:
        """Packets ending at 61000 (100 nJy) and 61002 (300 nJy) both end
        before 61003, so the measurement is compared with the second."""
        self.payloads = {1: flat(100.0, 61000, 61010), 2: flat(300.0, 61002, 61010)}

        (row,) = compare_object(
            [ref(1, 61000.0), ref(2, 61002.0)], [Point(61003.0, 300.0)], self.load
        )

        self.assertEqual(row.forecast_dia_source_id, 2)
        self.assertAlmostEqual(row.residual, 0.0)

    def test_among_packets_ending_together_the_last_stored_counts(self) -> None:
        """Two forecasts from one head end at 61000; the one stored second
        (200 nJy) is the one compared."""
        self.payloads = {1: flat(100.0, 61000, 61010), 2: flat(200.0, 61000, 61010)}

        (row,) = compare_object(
            [ref(1, 61000.0), ref(2, 61000.0)], [Point(61001.0, 200.0)], self.load
        )

        self.assertEqual(row.forecast_dia_source_id, 2)

    def test_row_belongs_to_the_forecast_detections_night(self) -> None:
        """A forecast detection observed at MJD 61002 is on the night of 22
        November 2025, whatever night the measurement is on."""
        self.payloads = {1: flat(100.0, 61002, 61010)}

        (row,) = compare_object([ref(1, 61002.0)], [Point(61005.0, 100.0)], self.load)

        self.assertEqual(row.forecast_night, date(2025, 11, 22))

    def test_band_the_latest_forecast_lacks_is_not_compared_with_an_older_one(
        self,
    ) -> None:
        """The older forecast covers r but the latest covers only g, so an r
        measurement after both gives no row."""
        self.payloads = {
            1: flat(100.0, 61000, 61010, band="r"),
            2: flat(100.0, 61002, 61010),
        }

        rows = compare_object(
            [ref(1, 61000.0), ref(2, 61002.0)],
            [Point(61003.0, 100.0, band="r")],
            self.load,
        )

        self.assertEqual(rows, [])

    def test_each_deployment_head_gives_its_own_row(self) -> None:
        """Two deployments forecasting the same detection each compare the
        same measurement."""
        self.payloads = {1: flat(100.0, 61000, 61010), 2: flat(90.0, 61000, 61010)}

        rows = compare_object(
            [ref(1, 61000.0, deployment_id=1), ref(2, 61000.0, deployment_id=2)],
            [Point(61001.0, 110.0)],
            self.load,
        )

        self.assertEqual(
            sorted((row.deployment_id, round(row.residual, 9)) for row in rows),
            [(1, 1.0), (2, 2.0)],
        )

    def test_only_forecasts_some_measurement_uses_are_decoded(self) -> None:
        """Of forty forecasts ending at 61000, 61001, ..., a measurement at
        61039.5 uses only the last, so only that payload is loaded."""
        forecasts = [ref(i, 61000.0 + i) for i in range(40)]
        self.payloads = {i: flat(100.0, 61000.0 + i, 61100) for i in range(40)}

        rows = compare_object(forecasts, [Point(61039.5, 100.0)], self.load)

        self.assertEqual(len(rows), 1)
        self.assertEqual(self.loaded, [39])


class PairRowsTests(SimpleTestCase):
    """Which compared measurements both models forecast from one detection."""

    def setUp(self) -> None:
        """Payloads for the forecasts each test builds."""
        self.payloads: dict[int, dict[str, Any]] = {}

    def rows(self, forecasts: list[ForecastRef], points: list[Point]) -> list:
        """Compare an object's measurements with its forecasts.

        Args:
            forecasts: The forecasts, in stored order.
            points: The measurements.

        Returns:
            The compared rows.
        """
        return compare_object(forecasts, points, self.payloads.__getitem__)

    def test_same_detection_makes_a_shared_measurement_and_one_pair(self) -> None:
        """Deployment 1 (older) is 4 nJy off with a 4 nJy uncertainty and
        deployment 2 (newer) is 3 nJy off with a 1 nJy uncertainty, both from
        detection 7: both rows are shared, the pair holds both absolute
        errors, and each row keeps its own residual."""
        older = flat(96.0, 61000, 61010)
        older["flux_err"] = [4.0, 4.0]
        newer = flat(97.0, 61000, 61010)
        newer["flux_err"] = [1.0, 1.0]
        self.payloads = {1: older, 2: newer}
        forecasts = [
            ForecastRef(1, 1, "flux_forecast", 7, 61000.0, 61000.0),
            ForecastRef(2, 2, "flux_forecast", 7, 61000.0, 61000.0),
        ]

        rows, pairs = pair_rows(self.rows(forecasts, [Point(61001.0, 100.0)]), (1, 2))

        self.assertEqual([row.shared for row in rows], [True, True])
        self.assertEqual(
            sorted((row.deployment_id, round(row.residual, 9)) for row in rows),
            [(1, 1.0), (2, 3.0)],
        )
        (pair,) = pairs
        self.assertEqual((pair.older_deployment_id, pair.newer_deployment_id), (1, 2))
        self.assertAlmostEqual(pair.older_abs_error, 4.0)
        self.assertAlmostEqual(pair.newer_abs_error, 3.0)
        self.assertEqual(pair.band, "g")
        self.assertEqual(pair.forecast_night, date(2025, 11, 20))

    def test_forecasts_from_different_detections_are_not_shared(self) -> None:
        """The newer model refused detection 8, so its latest forecast is
        from detection 7 while the older model's is from 8: neither row is
        shared and there is no pair."""
        self.payloads = {
            1: flat(100.0, 61000, 61010),
            2: flat(100.0, 61000, 61010),
            3: flat(100.0, 61002, 61010),
        }
        forecasts = [
            ForecastRef(1, 1, "flux_forecast", 7, 61000.0, 61000.0),
            ForecastRef(2, 2, "flux_forecast", 7, 61000.0, 61000.0),
            ForecastRef(3, 1, "flux_forecast", 8, 61002.0, 61002.0),
        ]

        rows, pairs = pair_rows(self.rows(forecasts, [Point(61003.0, 100.0)]), (1, 2))

        self.assertEqual([row.shared for row in rows], [False, False])
        self.assertEqual(pairs, [])

    def test_measurement_only_one_model_forecast_is_not_shared(self) -> None:
        """Only the older model forecast the object."""
        self.payloads = {1: flat(100.0, 61000, 61010)}
        forecasts = [ForecastRef(1, 1, "flux_forecast", 7, 61000.0, 61000.0)]

        rows, pairs = pair_rows(self.rows(forecasts, [Point(61001.0, 100.0)]), (1, 2))

        self.assertEqual([row.shared for row in rows], [False])
        self.assertEqual(pairs, [])

    def test_one_compared_deployment_has_no_shared_rows(self) -> None:
        """With a single compared deployment nothing is paired."""
        self.payloads = {1: flat(100.0, 61000, 61010)}
        forecasts = [ForecastRef(1, 1, "flux_forecast", 7, 61000.0, 61000.0)]

        rows, pairs = pair_rows(self.rows(forecasts, [Point(61001.0, 100.0)]), (1,))

        self.assertEqual([row.shared for row in rows], [False])
        self.assertEqual(pairs, [])

    def test_absolute_error_is_in_flux_units(self) -> None:
        """A 100 nJy forecast against a 110 nJy measurement is 10 nJy off."""
        self.payloads = {1: flat(100.0, 61000, 61010)}

        (row,) = self.rows([ref(1, 61000.0)], [Point(61001.0, 110.0)])

        self.assertAlmostEqual(row.abs_error, 10.0)


class ResidualBinTests(SimpleTestCase):
    """Half-sigma bins from -5 to +5, lower edge inclusive."""

    def test_edges(self) -> None:
        """-5 is the first bin, just under +5 the last, +5 and above count
        above, and anything under -5 counts below."""
        self.assertEqual(residual_bin(-5.0), 0)
        self.assertEqual(residual_bin(4.999), BIN_COUNT - 1)
        self.assertEqual(residual_bin(5.0), ABOVE)
        self.assertEqual(residual_bin(-5.001), BELOW)
        self.assertEqual(residual_bin(1.0), 12)
