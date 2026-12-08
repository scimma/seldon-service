"""Tests for the forecast-versus-later-data comparison.

Each test builds an object with flux forecasts and later measurements, works
the expected residual out by hand, and checks the comparison's rows as the
API reads them: refreshed into the stored comparison, then read back. Times
are MJD TAI; MJD 61000 falls on the night of 20 November 2025. These need
the compose ``db`` service; run them with ``run/seldonctl slim_dev test``.
"""

from datetime import date
from typing import Any

from django.test import TestCase

from seldon.models import (
    Detection,
    LightCurvePoint,
    ModelDeployment,
    Product,
    RubinObject,
)
from seldon.comparison.refresh import refresh_all
from seldon.read.comparison import stored_comparison
from seldon.tests.test_alert_report import (
    FLUX,
    REFERENCE,
    at,
    make_deployment,
    make_outcome,
)


def make_forecast(
    dia_object_id: int,
    dia_source_id: int,
    deployment: ModelDeployment,
    packet_end: float,
    times: list[float],
    flux: list[float],
    flux_err: list[float],
    band: str = "g",
    zero_point: float = 31.4,
) -> None:
    """Store a flux forecast made from a packet ending at a given time.

    The forecast detection is observed at ``packet_end``, and the packet
    holds it and a point one day earlier, both in ``g``.

    Args:
        dia_object_id: The object's ``diaObjectId``; created on first use.
        dia_source_id: The forecast detection's ``diaSourceId``.
        deployment: The deployment that made it.
        packet_end: The time of the packet's last point, MJD TAI.
        times: The forecast grid's times, all in one band.
        flux: The forecast flux at each time.
        flux_err: Its uncertainty at each time.
        band: The LSST band the grid is in.
        zero_point: The AB zero point the forecast flux is given at.
    """
    obj, _ = RubinObject.objects.get_or_create(dia_object_id=dia_object_id)
    detection = Detection.objects.create(
        dia_source_id=dia_source_id,
        rubin_object=obj,
        state=Detection.State.OWED,
        observed_mjd=packet_end,
    )
    claim = make_outcome(
        detection,
        deployment,
        FLUX,
        "product",
        at("2026-11-12 00:00:00"),
        payload={
            "times": times,
            "bands": [["lsst", band]] * len(times),
            "flux": flux,
            "flux_err": flux_err,
            "zero_point": zero_point,
        },
    )
    packet_points = [
        {"survey": "lsst", "band": "g", "time": time, "flux": 1.0, "flux_err": 0.1}
        for time in (packet_end - 1.0, packet_end)
    ]
    Product.objects.filter(claim=claim).update(
        light_curve={"object_id": str(dia_source_id), "points": packet_points}
    )


def observe(dia_object_id: int, mjd: float, flux: float, band: str = "g") -> None:
    """Store a measurement of an object.

    Args:
        dia_object_id: The object's ``diaObjectId``.
        mjd: When it was observed, MJD TAI.
        flux: Its flux, in nJy.
        band: Its band.
    """
    LightCurvePoint.objects.create(
        dia_object_id=dia_object_id,
        observed_mjd=mjd,
        band=band,
        flux=flux,
        flux_err=5.0,
    )


def comparison(
    from_night: date | None = None, to_night: date | None = None
) -> dict[str, Any]:
    """Refresh the stored comparison and read all of it back.

    Args:
        from_night: The first night, or ``None`` for no lower bound.
        to_night: The last night, or ``None`` for no upper bound.

    Returns:
        The comparison, with every row on one page.
    """
    refresh_all()
    return stored_comparison(from_night, to_night, limit=10_000, offset=0)


def rows_of(result: dict[str, Any], dia_object_id: int) -> list[dict[str, Any]]:
    """Pick one object's rows out of a comparison.

    Args:
        result: The comparison.
        dia_object_id: The object.

    Returns:
        Its rows, in observation order.
    """
    rows = [row for row in result["rows"] if row["dia_object_id"] == dia_object_id]
    return sorted(rows, key=lambda row: row["observed_mjd"])


class ForecastComparisonTests(TestCase):
    """Later measurements against the most recent earlier forecast."""

    def setUp(self) -> None:
        """Register one deployment for each test."""
        self.deployment = make_deployment("1.0.0")

    def test_midway_observation_uses_the_linear_interpolation(self) -> None:
        """Halfway between grid points at 100 +/- 10 and 200 +/- 20 the
        forecast is 150 +/- 15, so 165 observed is (165 - 150) / 15 = 1
        sigma above it."""
        make_forecast(
            1,
            11,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [100.0, 200.0],
            [10.0, 20.0],
        )
        observe(1, 61001.0, 165.0)

        (row,) = rows_of(comparison(), 1)

        self.assertEqual(row["band"], "g")
        self.assertEqual(row["observed_mjd"], 61001.0)
        self.assertEqual(row["observed_flux"], 165.0)
        self.assertAlmostEqual(row["forecast_flux"], 150.0)
        self.assertAlmostEqual(row["forecast_flux_err"], 15.0)
        self.assertAlmostEqual(row["residual"], 1.0)
        self.assertEqual(row["deployment"], f"{REFERENCE} 1.0.0")
        self.assertEqual(row["package_name"], REFERENCE)
        self.assertEqual(row["package_version"], "1.0.0")
        self.assertEqual(row["head"], FLUX)
        self.assertEqual(row["forecast_dia_source_id"], 11)

    def test_observed_brighter_than_forecast_is_positive(self) -> None:
        """At a grid point of 100 +/- 10, 130 observed is +3 sigma and 70
        observed is -3 sigma."""
        make_forecast(
            2,
            21,
            self.deployment,
            61000.0,
            [61000.0, 61004.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(2, 61001.0, 130.0)
        observe(2, 61002.0, 70.0)

        rows = rows_of(comparison(), 2)

        self.assertEqual([round(r["residual"], 9) for r in rows], [3.0, -3.0])

    def test_observation_outside_the_grid_is_skipped(self) -> None:
        """A grid ending at 61002 says nothing about 61003."""
        make_forecast(
            3,
            31,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [100.0, 200.0],
            [10.0, 20.0],
        )
        observe(3, 61003.0, 150.0)

        self.assertEqual(rows_of(comparison(), 3), [])

    def test_band_the_forecast_does_not_cover_is_skipped(self) -> None:
        """A forecast in g says nothing about an r measurement."""
        make_forecast(
            4,
            41,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [100.0, 200.0],
            [10.0, 20.0],
        )
        observe(4, 61001.0, 150.0, band="r")

        self.assertEqual(rows_of(comparison(), 4), [])

    def test_only_the_latest_earlier_forecast_is_used(self) -> None:
        """Forecasts from packets ending at 61000 (100 +/- 10) and 61004
        (300 +/- 10) both cover 61005; only the later one is compared, and
        300 observed sits on it."""
        make_forecast(
            5,
            51,
            self.deployment,
            61000.0,
            [61000.0, 61010.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        make_forecast(
            5,
            52,
            self.deployment,
            61004.0,
            [61004.0, 61010.0],
            [300.0, 300.0],
            [10.0, 10.0],
        )
        observe(5, 61005.0, 300.0)

        (row,) = rows_of(comparison(), 5)

        self.assertEqual(row["forecast_dia_source_id"], 52)
        self.assertAlmostEqual(row["residual"], 0.0)

    def test_photometry_after_the_first_forecast_only_is_compared_to_it(self) -> None:
        """A measurement at 61002 falls after the packet ending at 61000 but
        before the one ending at 61004, so it is compared to the first:
        (110 - 100) / 10 = 1."""
        make_forecast(
            6,
            61,
            self.deployment,
            61000.0,
            [61000.0, 61010.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        make_forecast(
            6,
            62,
            self.deployment,
            61004.0,
            [61004.0, 61010.0],
            [300.0, 300.0],
            [10.0, 10.0],
        )
        observe(6, 61002.0, 110.0)

        (row,) = rows_of(comparison(), 6)

        self.assertEqual(row["forecast_dia_source_id"], 61)
        self.assertAlmostEqual(row["residual"], 1.0)

    def test_object_without_later_photometry_does_not_appear(self) -> None:
        """Measurements at and before the packet's end are not later data."""
        make_forecast(
            7,
            71,
            self.deployment,
            61000.0,
            [61000.0, 61010.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(7, 60999.0, 90.0)
        observe(7, 61000.0, 100.0)

        self.assertEqual(rows_of(comparison(), 7), [])

    def test_zero_uncertainty_is_skipped(self) -> None:
        """A forecast with no uncertainty cannot give a residual."""
        make_forecast(
            8,
            81,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [100.0, 200.0],
            [0.0, 0.0],
        )
        observe(8, 61001.0, 150.0)

        self.assertEqual(rows_of(comparison(), 8), [])

    def test_forecast_flux_is_converted_through_its_zero_point(self) -> None:
        """A forecast of 1.5 +/- 0.15 at zero point 26.4 is 150 +/- 15 nJy,
        five magnitudes being a factor of 100, so 165 nJy is +1 sigma."""
        make_forecast(
            9,
            91,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [1.0, 2.0],
            [0.1, 0.2],
            zero_point=26.4,
        )
        observe(9, 61001.0, 165.0)

        (row,) = rows_of(comparison(), 9)

        self.assertAlmostEqual(row["forecast_flux"], 150.0)
        self.assertAlmostEqual(row["forecast_flux_err"], 15.0)
        self.assertAlmostEqual(row["residual"], 1.0)

    def test_each_deployment_is_compared_separately(self) -> None:
        """Two deployments forecasting the same detection each give a row,
        labeled with their own release."""
        other = make_deployment("2.0.0")
        make_forecast(
            10,
            101,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(10, 61001.0, 110.0)
        claim_detection = Detection.objects.get(dia_source_id=101)
        claim = make_outcome(
            claim_detection,
            other,
            FLUX,
            "product",
            at("2026-11-12 00:00:00"),
            payload={
                "times": [61000.0, 61002.0],
                "bands": [["lsst", "g"], ["lsst", "g"]],
                "flux": [90.0, 90.0],
                "flux_err": [10.0, 10.0],
                "zero_point": 31.4,
            },
        )
        Product.objects.filter(claim=claim).update(
            light_curve={"points": [{"band": "g", "time": 61000.0}]}
        )

        rows = rows_of(comparison(), 10)

        self.assertEqual(
            sorted((r["deployment"], round(r["residual"], 9)) for r in rows),
            [(f"{REFERENCE} 1.0.0", 1.0), (f"{REFERENCE} 2.0.0", 2.0)],
        )

    def test_rows_largest_residual_first_with_band_histograms(self) -> None:
        """Residuals of +1 and -3 in g and +6 in r: rows run from the
        largest absolute residual down, and each band's histogram counts
        them in half-sigma bins from -5 to +5, with anything beyond counted
        above or below."""
        make_forecast(
            11,
            111,
            self.deployment,
            61000.0,
            [61000.0, 61004.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(11, 61001.0, 110.0)
        observe(11, 61002.0, 70.0)
        make_forecast(
            12,
            121,
            self.deployment,
            61000.0,
            [61000.0, 61004.0],
            [100.0, 100.0],
            [10.0, 10.0],
            band="r",
        )
        observe(12, 61001.0, 160.0, band="r")

        result = comparison()

        self.assertEqual(
            [round(r["residual"], 9) for r in result["rows"]], [6.0, -3.0, 1.0]
        )
        histograms = {h["band"]: h for h in result["histograms"]}
        self.assertEqual(sorted(histograms), ["g", "r"])
        g = histograms["g"]
        self.assertEqual(g["count"], 2)
        self.assertEqual(len(g["bins"]), 20)
        self.assertEqual(g["bins"][0], {"low": -5.0, "high": -4.5, "count": 0})
        counted = {(b["low"], b["high"]): b["count"] for b in g["bins"] if b["count"]}
        self.assertEqual(counted, {(-3.0, -2.5): 1, (1.0, 1.5): 1})
        self.assertEqual((g["below"], g["above"]), (0, 0))
        r = histograms["r"]
        self.assertEqual((r["count"], r["below"], r["above"]), (1, 0, 1))

    def test_night_range_selects_forecasts_by_their_detection(self) -> None:
        """The forecast detection observed on the night of 20 November 2025
        is in a range holding that night and out of one starting the next."""
        make_forecast(
            13,
            131,
            self.deployment,
            61000.0,
            [61000.0, 61002.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(13, 61001.0, 110.0)

        inside = comparison(date(2025, 11, 20), date(2025, 11, 20))
        outside = comparison(date(2025, 11, 21), date(2025, 11, 22))

        self.assertEqual(len(rows_of(inside, 13)), 1)
        self.assertEqual(rows_of(outside, 13), [])
        self.assertEqual(inside["from_night"], "2025-11-20")

    def test_result_states_the_sample_limit(self) -> None:
        """The comparison says it covers only detections brokers delivered."""
        note = comparison()["note"]

        self.assertIn("brokers delivered", note)

    def test_a_newer_forecast_after_the_range_takes_the_measurement(self) -> None:
        """A forecast observed on the night of 20 November 2025 and a newer
        one on the night of 22 November both end before a measurement on 23
        November; the measurement is scored against the newer one, so it
        appears in a range holding 22 November and not in one ending on 20
        November."""
        make_forecast(
            14,
            141,
            self.deployment,
            61000.0,
            [61000.0, 61010.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        make_forecast(
            14,
            142,
            self.deployment,
            61002.0,
            [61002.0, 61010.0],
            [100.0, 100.0],
            [10.0, 10.0],
        )
        observe(14, 61003.0, 110.0)

        past = comparison(date(2025, 11, 20), date(2025, 11, 20))
        later = comparison(date(2025, 11, 22), date(2025, 11, 22))

        self.assertEqual(rows_of(past, 14), [])
        (row,) = rows_of(later, 14)
        self.assertEqual(row["forecast_dia_source_id"], 142)
