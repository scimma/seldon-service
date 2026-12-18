"""Tests for the nightly summary of the read module.

The coverage, latency, gaps and intake-lag figures the summary draws on are
characterized through the ``alert_report`` tests, which call the same
functions. These need the compose ``db`` service; run them with
``run/seldonctl slim_dev test``.
"""

from datetime import date, timedelta
from typing import Any
from unittest import mock

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from seldon.models import (
    Delivery,
    Detection,
    HeadRevision,
    IntakeLagCount,
    ModelDeployment,
    NightSummary,
    OutcomeClaim,
    Product,
    RubinObject,
)
from seldon.read.night_store import summarize_nights
from seldon.read.nights import coverage, live_nightly_summary, nightly_summary
from seldon.tests.test_alert_report import (
    CLASSES,
    REFERENCE,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)
from seldon.tests.test_night_store import (
    N10,
    N14,
    N22,
    NOW,
    SummaryFixture,
    ticking,
)

N12, N13, N20 = date(2026, 11, 12), date(2026, 11, 13), date(2026, 11, 20)


class NightlySummaryTests(TestCase):
    """Alerts, outcomes and latency per night."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Detections either side of 12:00 UTC on 13 November.

        One owed detection is observed at 11:59 UTC on 13 November, which is
        still the night of 12 November; Fink and Lasair deliver it, Fink
        publishing at 12:01, and its product is stored at 12:05, so on the
        night of 13 November, 4 minutes after publication. On the night of
        13 November an owed detection observed at 12:00 is refused, another
        is still due, and a missed one is delivered too. Intake counted
        three alerts on the night of 12 November and three on 13 November.
        """
        deployment = make_deployment("1.0.0")
        obj = RubinObject.objects.create(dia_object_id=7007)
        late = make_detection(obj, 71, at("2026-11-13 11:59:00"))
        make_delivery(
            late, "fink", at("2026-11-13 12:01:00"), at("2026-11-13 12:02:00")
        )
        make_delivery(
            late, "lasair", at("2026-11-13 12:01:30"), at("2026-11-13 12:03:00")
        )
        make_outcome(late, deployment, CLASSES, "product", at("2026-11-13 12:05:00"))
        received = at("2026-11-13 14:00:00")
        refused = make_detection(obj, 72, at("2026-11-13 12:00:00"))
        due = make_detection(obj, 73, at("2026-11-13 13:00:00"))
        missed = make_detection(
            obj, 74, at("2026-11-13 13:30:00"), Detection.State.MISSED
        )
        for detection in (refused, due, missed):
            make_delivery(detection, "fink", received, received)
        make_outcome(refused, deployment, CLASSES, "refusal", received)
        make_outcome(due, deployment, CLASSES, "due")
        for broker, night, lag, count in (
            ("fink", N12, 4, 2),
            ("lasair", N12, None, 1),
            ("fink", N13, 5, 3),
        ):
            IntakeLagCount.objects.create(
                broker=broker, night=night, lag_seconds=lag, count=count
            )

    def test_each_night_in_order_with_its_figures(self) -> None:
        """The detection observed at 11:59 UTC counts on the night of 12
        November and the one at 12:00 on 13 November; the product's latency
        counts on the night it was stored."""
        result = live_nightly_summary(N12, N13)

        self.assertEqual(result["from_night"], "2026-11-12")
        self.assertEqual(result["to_night"], "2026-11-13")
        first, second = result["nights"]
        head = {"package_name": REFERENCE, "package_version": "1.0.0", "head": CLASSES}
        self.assertEqual(
            first,
            {
                "night": "2026-11-12",
                "alerts": {"brokers": {"fink": 2, "lasair": 1}, "all": 3},
                "detections": {"owed": 1, "missed": 0},
                "heads": [
                    {
                        **head,
                        "detections": 1,
                        "products": 1,
                        "refusals": 0,
                        "failures": 0,
                        "due": 0,
                        "share": 1.0,
                    }
                ],
                "latency": [],
            },
        )
        self.assertEqual(second["night"], "2026-11-13")
        self.assertEqual(second["alerts"], {"brokers": {"fink": 3}, "all": 3})
        self.assertEqual(second["detections"], {"owed": 2, "missed": 1})
        self.assertEqual(
            second["heads"],
            [
                {
                    **head,
                    "detections": 2,
                    "products": 0,
                    "refusals": 1,
                    "failures": 0,
                    "due": 1,
                    "share": 0.5,
                }
            ],
        )
        self.assertEqual(
            second["latency"],
            [
                {
                    **head,
                    "products": 1,
                    "measured": 1,
                    "median_minutes": 4.0,
                    "p90_minutes": 4.0,
                }
            ],
        )

    def test_night_without_alerts_gives_zero_counts(self) -> None:
        """A quiet night is listed with zeros, not left out or an error."""
        result = live_nightly_summary(N20, N20)

        self.assertEqual(
            result["nights"],
            [
                {
                    "night": "2026-11-20",
                    "alerts": {"brokers": {}, "all": 0},
                    "detections": {"owed": 0, "missed": 0},
                    "heads": [],
                    "latency": [],
                }
            ],
        )

    def test_every_night_in_the_range_is_listed(self) -> None:
        """From 12 to 20 November gives nine nights, oldest first."""
        nights = live_nightly_summary(N12, N20)["nights"]

        self.assertEqual(len(nights), 9)
        self.assertEqual(nights[0]["night"], "2026-11-12")
        self.assertEqual(nights[-1]["night"], "2026-11-20")

    def test_query_count_does_not_grow_with_the_range(self) -> None:
        """Nine nights cost the same queries as the one night with a product.

        Latency is read for the whole range at once, not night by night; a
        per-night pass put a busy DEV range over the API's time budget
        (scimma/seldon-service#32).
        """
        with CaptureQueriesContext(connection) as one_night:
            live_nightly_summary(N13, N13)
        with CaptureQueriesContext(connection) as nine_nights:
            live_nightly_summary(N12, N20)

        self.assertEqual(len(nine_nights), len(one_night))

    def test_reversed_range_is_an_error(self) -> None:
        """A first night after the last is refused."""
        with self.assertRaises(ValueError):
            live_nightly_summary(N13, N12)


class RetiredDeploymentSummaryTests(TestCase):
    """Nights whose outcomes belong to a deployment retired since."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Release 2.0.0 forecast the night of 13 November, then was retired.

        2.0.0 stored a product for detection 81 and a refusal for 82 and was
        retired on 20 November, when 2.0.1's head was enabled. Detection 83,
        observed the same night, became owed only on 21 November, so it is
        due from 2.0.1 and not from the retired 2.0.0.
        """
        retired = make_deployment("2.0.0")
        current = make_deployment("2.0.1")
        obj = RubinObject.objects.create(dia_object_id=8008)
        received = at("2026-11-13 14:00:00")
        forecast = make_detection(obj, 81, at("2026-11-13 13:00:00"))
        refused = make_detection(obj, 82, at("2026-11-13 13:10:00"))
        late = make_detection(obj, 83, at("2026-11-13 13:20:00"))
        Detection.objects.filter(pk=late.pk).update(owed_at=at("2026-11-21 00:00:00"))
        for detection in (forecast, refused, late):
            make_delivery(detection, "fink", received, received)
        make_outcome(forecast, retired, CLASSES, "product", received)
        make_outcome(refused, retired, CLASSES, "refusal", received)
        cutover = at("2026-11-20 00:00:00")
        HeadRevision.objects.create(
            deployment=current, head=CLASSES, effective_at=cutover, enabled=True
        )
        ModelDeployment.objects.filter(pk=retired.pk).update(retired_at=cutover)

    def test_retired_deployment_outcomes_are_counted_under_its_label(self) -> None:
        """The night shows 2.0.0's product and refusal, labeled 2.0.0, and
        the detection owed after its retirement as due from 2.0.1 only."""
        (night,) = live_nightly_summary(N13, N13)["nights"]

        self.assertEqual(
            night["heads"],
            [
                {
                    "package_name": REFERENCE,
                    "package_version": "2.0.0",
                    "head": CLASSES,
                    "detections": 2,
                    "products": 1,
                    "refusals": 1,
                    "failures": 0,
                    "due": 0,
                    "share": 1.0,
                },
                {
                    "package_name": REFERENCE,
                    "package_version": "2.0.1",
                    "head": CLASSES,
                    "detections": 1,
                    "products": 0,
                    "refusals": 0,
                    "failures": 0,
                    "due": 1,
                    "share": 0.0,
                },
            ],
        )

    def test_coverage_report_still_leaves_retired_deployments_out(self) -> None:
        """The coverage report lists only the live 2.0.1 head."""
        (night,) = coverage(N13, N13)["nights"]

        self.assertEqual(
            [(head["package_version"], head["head"]) for head in night["heads"]],
            [("2.0.1", CLASSES)],
        )


class StoredNightlySummaryTests(SummaryFixture):
    """The summary a request reads, from stored nights."""

    def read(self, from_night: date, to_night: date) -> dict[str, Any]:
        """Read the stored summary on 22 November.

        Args:
            from_night: The first night.
            to_night: The last night, inclusive.

        Returns:
            The summary.
        """
        with mock.patch("seldon.read.nights.timezone.now", return_value=NOW):
            return nightly_summary(from_night, to_night)

    def test_summarized_nights_carry_the_live_figures_and_times(self) -> None:
        """After a run, 13 November reads as the live summary gives it,
        alerts included, not pending, with its compute time; the summary
        carries the check time."""
        IntakeLagCount.objects.create(broker="fink", night=N13, lag_seconds=4, count=2)
        IntakeLagCount.objects.create(
            broker="fink", night=N13, lag_seconds=None, count=1
        )
        summarize_nights(NOW, timedelta.max)

        result = self.read(N12, N14)

        self.assertEqual(result["checked_at"], NOW.isoformat())
        (live_n13,) = live_nightly_summary(N13, N13)["nights"]
        n13 = result["nights"][1]
        self.assertEqual(n13["alerts"], {"brokers": {"fink": 3}, "all": 3})
        self.assertEqual(
            {k: v for k, v in n13.items() if k not in ("pending", "summarized_at")},
            live_n13,
        )
        self.assertFalse(n13["pending"])
        self.assertEqual(n13["summarized_at"], NOW.isoformat())

    def test_unstored_nights_are_pending_and_keep_their_alerts(self) -> None:
        """With a run cut off after two nights, the stored ones show their
        figures and 13 November is pending with only its alerts."""
        IntakeLagCount.objects.create(
            broker="lasair", night=N13, lag_seconds=4, count=1
        )
        summarize_nights(NOW, timedelta(seconds=1.5), monotonic=ticking())

        result = self.read(N13, N22)

        self.assertIsNone(result["checked_at"])
        self.assertEqual(
            result["nights"][0],
            {
                "night": "2026-11-13",
                "alerts": {"brokers": {"lasair": 1}, "all": 1},
                "pending": True,
            },
        )
        self.assertFalse(result["nights"][-1]["pending"])
        self.assertIn("heads", result["nights"][-1])

    def test_nights_outside_the_data_are_quiet_not_pending(self) -> None:
        """After a full run, 10 November (before the first night with data),
        14 November (no data) and 24 November (after the current night)
        read as quiet zeros."""
        summarize_nights(NOW, timedelta.max)

        result = self.read(N10, date(2026, 11, 24))

        by_night = {n["night"]: n for n in result["nights"]}
        for name in ("2026-11-10", "2026-11-14", "2026-11-24"):
            with self.subTest(night=name):
                night = by_night[name]
                self.assertFalse(night["pending"])
                self.assertEqual(night["detections"], {"owed": 0, "missed": 0})
                self.assertEqual((night["heads"], night["latency"]), ([], []))
        self.assertIsNone(by_night["2026-11-10"]["summarized_at"])
        self.assertIsNotNone(by_night["2026-11-14"]["summarized_at"])

    def test_night_stored_under_old_rules_is_pending(self) -> None:
        """A stored night whose rules version is older reads as pending."""
        summarize_nights(NOW, timedelta.max)
        NightSummary.objects.filter(night=N13).update(rules_version=0)

        (night,) = self.read(N13, N13)["nights"]

        self.assertTrue(night["pending"])

    def test_query_count_is_the_same_for_one_fourteen_and_thirty_one_nights(
        self,
    ) -> None:
        """The stored summary reads a fixed number of queries, however many
        nights and products the range holds."""
        summarize_nights(NOW, timedelta.max)
        counts = []
        for days in (1, 14, 31):
            with CaptureQueriesContext(connection) as queries:
                self.read(N22 - timedelta(days=days - 1), N22)
            counts.append(len(queries))

        self.assertEqual(counts, [counts[0]] * 3)

    def test_reading_never_touches_raw_rows(self) -> None:
        """No query of the stored summary reads products, deliveries,
        detections or claims."""
        summarize_nights(NOW, timedelta.max)
        raw = [
            model._meta.db_table
            for model in (Product, Delivery, Detection, OutcomeClaim)
        ]

        with CaptureQueriesContext(connection) as queries:
            self.read(N12, N22)

        for query in queries:
            for table in raw:
                self.assertNotIn(f'"{table}"', query["sql"])

    def test_reversed_range_is_an_error(self) -> None:
        """A first night after the last is refused."""
        with self.assertRaises(ValueError):
            self.read(N13, N12)
