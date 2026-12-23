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


def forecast_same_detection(
    dia_source_id: int,
    deployment: ModelDeployment,
    flux: float,
    flux_err: float,
    band: str = "g",
) -> None:
    """Store another deployment's flat forecast of an existing detection.

    Args:
        dia_source_id: The detection, already forecast by another deployment.
        deployment: The deployment that made this forecast.
        flux: The forecast flux, nJy, from MJD 61000 to 61010.
        flux_err: Its uncertainty, nJy.
        band: The LSST band the grid is in.
    """
    detection = Detection.objects.get(dia_source_id=dia_source_id)
    claim = make_outcome(
        detection,
        deployment,
        FLUX,
        "product",
        at("2026-11-12 00:00:00"),
        payload={
            "times": [61000.0, 61010.0],
            "bands": [["lsst", band], ["lsst", band]],
            "flux": [flux, flux],
            "flux_err": [flux_err, flux_err],
            "zero_point": 31.4,
        },
    )
    Product.objects.filter(claim=claim).update(
        light_curve={"points": [{"band": "g", "time": detection.observed_mjd}]}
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
        (model,) = result["models"]
        histograms = {h["band"]: h for h in model["histograms"]}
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


class PerModelComparisonTests(TestCase):
    """Two compared models: per-model figures on the shared set, and
    head-to-head figures per band."""

    def setUp(self) -> None:
        """An older deployment forecasts 100 nJy and a newer one 104 nJy, both
        +/- 10 and from detection 201 of object 20 (night of 20 November
        2025). Measurements of 110, 108, 106, 101 and 102 nJy make the newer
        one closer three times, the older once, and one tie."""
        self.older = make_deployment("1.0.0")
        self.newer = make_deployment("1.1.0", name="seldon-modular-model")
        make_forecast(
            20, 201, self.older, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        forecast_same_detection(201, self.newer, 104.0, 10.0)
        for day, flux in enumerate([110.0, 108.0, 106.0, 101.0, 102.0], start=1):
            observe(20, 61000.0 + day, flux)

    def test_head_to_head_counts_wins_ties_and_the_median_difference(self) -> None:
        """Three newer wins, one older win, one tie; the differences (newer
        minus older) are -4, -4, -4, +2 and 0 nJy, so the median is -4."""
        result = comparison()

        head = result["head_to_head"]
        self.assertEqual(head["older"]["deployment"], f"{REFERENCE} 1.0.0")
        self.assertEqual(head["newer"]["deployment"], "seldon-modular-model 1.1.0")
        (band,) = head["bands"]
        self.assertEqual(
            (band["band"], band["shared"], band["newer_closer"], band["older_closer"]),
            ("g", 5, 3, 1),
        )
        self.assertEqual(band["ties"], 1)
        self.assertAlmostEqual(band["median_difference"], -4.0)

    def test_each_model_is_counted_on_the_shared_set(self) -> None:
        """A measurement only the older model forecast (object 21) counts
        outside the shared set, not in its histogram."""
        make_forecast(
            21, 211, self.older, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        observe(21, 61001.0, 100.0)

        result = comparison()

        older, newer = result["models"]
        self.assertEqual(older["deployment"], f"{REFERENCE} 1.0.0")
        self.assertEqual((older["shared"], older["outside_shared"]), (5, 1))
        self.assertEqual((newer["shared"], newer["outside_shared"]), (5, 0))
        (g,) = older["histograms"]
        self.assertEqual(g["count"], 5)

    def test_summary_figures_come_from_the_histogram(self) -> None:
        """The older model's residuals are 1.0, 0.8, 0.6, 0.1 and 0.2: four
        are within one sigma (1.0 falls in the 1.0 to 1.5 bin) and the
        median, 0.6, falls in the 0.5 to 1.0 bin."""
        result = comparison()

        older, _ = result["models"]
        (g,) = older["histograms"]
        self.assertAlmostEqual(g["within_one_sigma"], 4 / 5)
        self.assertEqual(g["median_bin"], {"low": 0.5, "high": 1.0})

    def test_band_with_no_shared_measurements_has_no_figures(self) -> None:
        """An r measurement only the older model forecast puts band r in the
        head-to-head block with no shared measurements and no median."""
        make_forecast(
            22,
            221,
            self.older,
            61000.0,
            [61000.0, 61010.0],
            [100.0] * 2,
            [10.0] * 2,
            band="r",
        )
        observe(22, 61001.0, 100.0, band="r")

        bands = {b["band"]: b for b in comparison()["head_to_head"]["bands"]}

        self.assertEqual(bands["r"]["shared"], 0)
        self.assertIsNone(bands["r"]["median_difference"])

    def test_night_range_narrows_the_head_to_head_figures(self) -> None:
        """A range that starts after 20 November holds no shared
        measurements."""
        later = comparison(date(2025, 11, 21), date(2025, 11, 30))

        self.assertEqual(later["head_to_head"]["bands"], [])
        self.assertEqual([m["shared"] for m in later["models"]], [0, 0])

    def test_night_range_selects_the_pairs_it_covers(self) -> None:
        """A second shared detection on the night of 22 November (object 23:
        older 100 nJy, newer 90 nJy, measured 101 nJy) is won by the older
        model by 10 nJy; a range holding only that night counts it alone."""
        make_forecast(
            23, 231, self.older, 61002.0, [61002.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        forecast_same_detection(231, self.newer, 90.0, 10.0)
        observe(23, 61003.0, 101.0)

        result = comparison(date(2025, 11, 22), date(2025, 11, 22))

        (band,) = result["head_to_head"]["bands"]
        self.assertEqual(
            (band["shared"], band["newer_closer"], band["older_closer"]), (1, 0, 1)
        )
        self.assertAlmostEqual(band["median_difference"], 10.0)

    def test_median_difference_is_interpolated_between_the_middle_pairs(
        self,
    ) -> None:
        """In band r (object 24: older 100 nJy, newer 110 nJy) measurements
        of 120, 108, 104 and 95 nJy give differences of -10, -6, +2 and +10
        nJy, so the median is -2: neither an observed difference, the
        smallest one, nor the mean (-1)."""
        make_forecast(
            24,
            241,
            self.older,
            61000.0,
            [61000.0, 61010.0],
            [100.0] * 2,
            [10.0] * 2,
            band="r",
        )
        forecast_same_detection(241, self.newer, 110.0, 10.0, band="r")
        for day, flux in enumerate([120.0, 108.0, 104.0, 95.0], start=1):
            observe(24, 61000.0 + day, flux, band="r")

        bands = {b["band"]: b for b in comparison()["head_to_head"]["bands"]}

        self.assertEqual(bands["r"]["shared"], 4)
        self.assertAlmostEqual(bands["r"]["median_difference"], -2.0)

    def test_rows_belong_to_the_compared_deployments_only(self) -> None:
        """A retired release's forecasts are not compared at all."""
        retired = make_deployment("0.9.0", retired=True)
        forecast_same_detection(201, retired, 50.0, 10.0)

        result = comparison()

        self.assertEqual(
            {row["deployment"] for row in result["rows"]},
            {f"{REFERENCE} 1.0.0", "seldon-modular-model 1.1.0"},
        )
        self.assertEqual(result["total"], 10)


class OneModelComparisonTests(TestCase):
    """With one compared model the comparison reads as before."""

    def test_one_model_has_its_figures_and_no_head_to_head(self) -> None:
        """One live flux deployment: one model block counting all its
        measurements, and no head-to-head block."""
        deployment = make_deployment("1.0.0")
        make_forecast(
            30, 301, deployment, 61000.0, [61000.0, 61010.0], [100.0] * 2, [10.0] * 2
        )
        observe(30, 61001.0, 110.0)

        result = comparison()

        (model,) = result["models"]
        self.assertEqual((model["shared"], model["outside_shared"]), (0, 1))
        (g,) = model["histograms"]
        self.assertEqual(g["count"], 1)
        self.assertIsNone(result["head_to_head"])
        self.assertEqual(result["total"], 1)
