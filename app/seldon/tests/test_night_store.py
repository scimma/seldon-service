"""Tests for keeping the stored Nights summaries up to date.

A run recomputes the current night, every night with no stored summary,
and every night whose fingerprint changed, and leaves the rest alone. These
need the compose ``db`` service; run them with ``run/seldonctl slim_dev
test``.
"""

from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from itertools import count
from typing import Any
from unittest import mock

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase

from seldon.models import (
    Detection,
    HeadRefusal,
    HeadRevision,
    NightSummary,
    NightSummaryState,
    OutcomeClaim,
    RubinObject,
)
from seldon.read import night_store
from seldon.read.night_store import SUMMARY_LOCK_KEY, summarize_nights
from seldon.read.nights import live_nightly_summary
from seldon.tests.test_alert_report import (
    CLASSES,
    FLUX,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)

N10, N12, N13, N14, N22 = (
    date(2026, 11, 10),
    date(2026, 11, 12),
    date(2026, 11, 13),
    date(2026, 11, 14),
    date(2026, 11, 22),
)
NOW = at("2026-11-22 18:00:00")
NO_CAP = timedelta.max


def summarized_at() -> dict[date, datetime]:
    """Read when each stored night was last computed.

    Returns:
        Per stored night, its compute time.
    """
    return dict(NightSummary.objects.values_list("night", "summarized_at"))


def stored(night: date) -> dict[str, Any]:
    """Read one night's stored figures.

    Args:
        night: The night.

    Returns:
        Its figures, as read back from the database.
    """
    return NightSummary.objects.get(night=night).figures


def live(night: date) -> dict[str, Any]:
    """Compute one night's figures from raw rows, as a request once did.

    Args:
        night: The night.

    Returns:
        The night's entry without its name and alerts.
    """
    (entry,) = live_nightly_summary(night, night)["nights"]
    del entry["night"], entry["alerts"]
    return entry


def ticking() -> Callable[[], float]:
    """Make a clock that advances one second each time it is read.

    Returns:
        The clock.
    """
    seconds: Iterator[int] = count()
    return lambda: float(next(seconds))


class SummaryFixture(TestCase):
    """Outcomes on 12 and 13 November, read on 22 November."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Two heads of one deployment on 13 November, one on 12 November.

        On 13 November detection 31 has a class product and a flux product,
        both 4 minutes after Fink published it; detection 32 was delivered
        two hours after publication (a replay) and has a class product;
        detection 33 has no publication time and a class product; detection
        34 was refused by the class head at 14:00 and then got a flux
        product from a claim made at 15:00 (a re-forecast); detection 35 is
        still due a class outcome. On 12 November detection 21 has a class
        product. 14 November has no data.
        """
        cls.deployment = make_deployment("1.0.0")
        obj = RubinObject.objects.create(dia_object_id=3003)
        published = at("2026-11-13 13:00:00")
        stored_at = at("2026-11-13 13:04:00")

        quick = make_detection(obj, 31, at("2026-11-13 12:30:00"))
        make_delivery(quick, "fink", published, at("2026-11-13 13:00:30"))
        make_outcome(quick, cls.deployment, CLASSES, "product", stored_at)
        make_outcome(quick, cls.deployment, FLUX, "product", stored_at)

        replay = make_detection(obj, 32, at("2026-11-13 12:35:00"))
        make_delivery(replay, "fink", published, at("2026-11-13 15:00:00"))
        make_outcome(replay, cls.deployment, CLASSES, "product", stored_at)

        unpublished = make_detection(obj, 33, at("2026-11-13 12:40:00"))
        make_delivery(unpublished, "lasair", None, at("2026-11-13 13:00:00"))
        make_outcome(unpublished, cls.deployment, CLASSES, "product", stored_at)

        again = make_detection(obj, 34, at("2026-11-13 12:45:00"))
        make_delivery(again, "fink", published, at("2026-11-13 13:00:30"))
        make_outcome(
            again, cls.deployment, CLASSES, "refusal", at("2026-11-13 14:00:00")
        )
        make_outcome(
            again,
            cls.deployment,
            FLUX,
            "product",
            at("2026-11-13 15:10:00"),
            created=at("2026-11-13 15:00:00"),
        )

        due = make_detection(obj, 35, at("2026-11-13 12:50:00"))
        make_delivery(due, "fink", published, at("2026-11-13 13:00:30"))
        cls.due_claim = make_outcome(due, cls.deployment, CLASSES, "due")

        earlier = make_detection(obj, 21, at("2026-11-12 20:00:00"))
        make_delivery(
            earlier, "fink", at("2026-11-12 20:10:00"), at("2026-11-12 20:10:30")
        )
        make_outcome(
            earlier, cls.deployment, CLASSES, "product", at("2026-11-12 20:12:00")
        )
        cls.obj = obj


class SummarizeTests(SummaryFixture):
    """What a run stores and what it recomputes."""

    def test_stored_figures_equal_the_live_summary(self) -> None:
        """Each stored night, read back from the database, equals the live
        summary for that night, replays, missing publication times and
        re-forecasts included."""
        result = summarize_nights(NOW, NO_CAP)

        self.assertTrue(result.checked)
        figures = stored(N13)
        self.assertEqual(figures, live(N13))
        class_latency = next(
            entry for entry in figures["latency"] if entry["head"] == CLASSES
        )
        self.assertEqual(class_latency["products"], 3)
        self.assertEqual(class_latency["measured"], 1)
        self.assertEqual(stored(N12), live(N12))

    def test_every_night_from_the_first_through_the_current_is_stored(self) -> None:
        """Nights 12 to 22 November each get a row, the quiet ones with zero
        figures, and the state records the first night and the check."""
        summarize_nights(NOW, NO_CAP)

        nights = sorted(summarized_at())
        self.assertEqual(nights[0], N12)
        self.assertEqual(nights[-1], N22)
        self.assertEqual(len(nights), 11)
        self.assertEqual(
            stored(N14),
            {"detections": {"owed": 0, "missed": 0}, "heads": [], "latency": []},
        )
        state = NightSummaryState.objects.get()
        self.assertEqual(state.first_night, N12)
        self.assertEqual(state.checked_at, NOW)

    def test_second_run_with_no_changes_recomputes_only_the_current_night(
        self,
    ) -> None:
        """A second run an hour later leaves every past night's compute time
        alone and recomputes the current night."""
        summarize_nights(NOW, NO_CAP)
        before = summarized_at()

        later = NOW + timedelta(hours=1)
        result = summarize_nights(later, NO_CAP)

        after = summarized_at()
        self.assertEqual(result.summarized, 1)
        self.assertEqual(after[N22], later)
        del before[N22], after[N22]
        self.assertEqual(after, before)

    def test_sweep_to_missed_recomputes_the_observation_night(self) -> None:
        """A pending detection observed on 13 November that the sweep moves
        to missed, with no timestamp written, is counted by the next run."""
        pending = make_detection(
            self.obj, 36, at("2026-11-13 13:00:00"), Detection.State.PENDING
        )
        make_delivery(
            pending, "fink", at("2026-11-13 13:01:00"), at("2026-11-13 13:01:30")
        )
        summarize_nights(NOW, NO_CAP)
        before = summarized_at()

        Detection.objects.filter(pk=pending.pk).update(state=Detection.State.MISSED)
        later = NOW + timedelta(hours=1)
        summarize_nights(later, NO_CAP)

        self.assertEqual(stored(N13)["detections"], {"owed": 5, "missed": 1})
        after = summarized_at()
        self.assertEqual(after[N13], later)
        self.assertEqual(after[N12], before[N12])

    def test_late_observation_of_an_old_night_recomputes_that_night(self) -> None:
        """A detection observed on 12 November that becomes owed after the
        nights were stored is counted on 12 November by the next run."""
        summarize_nights(NOW, NO_CAP)

        late = make_detection(self.obj, 22, at("2026-11-12 21:00:00"))
        make_delivery(late, "lasair", at("2026-11-21 10:00:00"), NOW)
        later = NOW + timedelta(hours=1)
        summarize_nights(later, NO_CAP)

        self.assertEqual(stored(N12)["detections"], {"owed": 2, "missed": 0})
        self.assertEqual(summarized_at()[N12], later)

    def test_settled_claim_recomputes_its_observation_night(self) -> None:
        """The due class claim on 13 November settling as a refusal moves
        that night from one due to two refusals."""
        summarize_nights(NOW, NO_CAP)

        OutcomeClaim.objects.filter(pk=self.due_claim.pk).update(state="refusal")
        refusal = HeadRefusal.objects.create(
            claim=self.due_claim, code="x", message="x", app_version="test"
        )
        HeadRefusal.objects.filter(pk=refusal.pk).update(stored_at=NOW)
        summarize_nights(NOW + timedelta(hours=1), NO_CAP)

        (head,) = [h for h in stored(N13)["heads"] if h["head"] == CLASSES]
        self.assertEqual((head["refusals"], head["due"]), (2, 0))

    def test_backdated_head_enable_recomputes_old_nights(self) -> None:
        """A new deployment's head enabled from 1 November makes the owed
        detections of 12 and 13 November due from it on both nights."""
        summarize_nights(NOW, NO_CAP)

        newer = make_deployment("2.0.0")
        HeadRevision.objects.create(
            deployment=newer,
            head=CLASSES,
            effective_at=at("2026-11-01 00:00:00"),
            enabled=True,
        )
        summarize_nights(NOW + timedelta(hours=1), NO_CAP)

        for night in (N12, N13):
            versions = [head["package_version"] for head in stored(night)["heads"]]
            self.assertIn("2.0.0", versions)
            self.assertEqual(stored(night), live(night))

    def test_rules_version_change_rebuilds_every_night(self) -> None:
        """Raising the rules version makes the next run recompute every
        stored night."""
        summarize_nights(NOW, NO_CAP)

        later = NOW + timedelta(hours=1)
        with mock.patch.object(
            night_store, "SUMMARY_RULES_VERSION", night_store.SUMMARY_RULES_VERSION + 1
        ):
            result = summarize_nights(later, NO_CAP)

        self.assertEqual(result.summarized, 11)
        self.assertEqual(set(summarized_at().values()), {later})

    def test_time_cap_stops_and_the_next_run_continues(self) -> None:
        """With a cap reached after two nights, the current night and the
        newest past night are stored and the check is not recorded; a
        second run finishes the rest and records it."""
        first = summarize_nights(NOW, timedelta(seconds=1.5), monotonic=ticking())

        self.assertEqual(first.summarized, 2)
        self.assertFalse(first.checked)
        self.assertEqual(sorted(summarized_at()), [N22 - timedelta(days=1), N22])
        state = NightSummaryState.objects.get()
        self.assertEqual(state.first_night, N12)
        self.assertIsNone(state.checked_at)

        second = summarize_nights(NOW, NO_CAP)

        self.assertTrue(second.checked)
        self.assertEqual(len(summarized_at()), 11)

    def test_a_failing_night_is_left_stale_and_the_rest_are_stored(self) -> None:
        """A computation that raises for 13 November stores every other
        night and leaves the check unrecorded."""
        real = night_store.night_figures

        def failing(night: date) -> dict[str, Any]:
            if night == N13:
                raise RuntimeError("boom")
            return real(night)

        with mock.patch.object(night_store, "night_figures", side_effect=failing):
            result = summarize_nights(NOW, NO_CAP)

        self.assertEqual(result.failed, 1)
        self.assertFalse(result.checked)
        self.assertNotIn(N13, summarized_at())
        self.assertEqual(len(summarized_at()), 10)

    def test_change_during_a_recompute_is_caught_by_the_next_run(self) -> None:
        """A claim on 13 November that settles while that night is being
        recomputed leaves the night stale, so the next run recomputes it."""
        real = night_store.night_figures
        settled: list[bool] = []

        def racing(night: date) -> dict[str, Any]:
            figures = real(night)
            if night == N13 and not settled:
                OutcomeClaim.objects.filter(pk=self.due_claim.pk).update(
                    state="refusal"
                )
                settled.append(True)
            return figures

        with mock.patch.object(night_store, "night_figures", side_effect=racing):
            summarize_nights(NOW, NO_CAP)
        later = NOW + timedelta(hours=1)
        summarize_nights(later, NO_CAP)

        self.assertEqual(summarized_at()[N13], later)

    def test_product_stored_after_a_run_appears_after_the_next(self) -> None:
        """A product stored on the current night after a run is in the
        stored figures once the next run finishes."""
        summarize_nights(NOW, NO_CAP)
        self.assertEqual(stored(N22)["latency"], [])

        fresh = make_detection(self.obj, 41, at("2026-11-22 13:00:00"))
        make_delivery(fresh, "fink", at("2026-11-22 13:00:00"), NOW)
        make_outcome(fresh, self.deployment, CLASSES, "product", NOW)
        summarize_nights(NOW + timedelta(minutes=5), NO_CAP)

        self.assertEqual(stored(N22)["latency"][0]["products"], 1)

    def test_product_stored_late_in_a_night_counts_after_it_ends(self) -> None:
        """A product stored at 20:00 on 22 November, after that evening's
        run, is in 22 November's latency once the next run, on 23 November,
        finds that night no longer current."""
        summarize_nights(NOW, NO_CAP)

        old = make_detection(self.obj, 37, at("2026-11-13 13:20:00"))
        make_delivery(old, "fink", at("2026-11-22 19:58:00"), NOW)
        make_outcome(old, self.deployment, FLUX, "product", at("2026-11-22 20:00:00"))
        summarize_nights(at("2026-11-23 13:00:00"), NO_CAP)

        (flux,) = [e for e in stored(N22)["latency"] if e["head"] == FLUX]
        self.assertEqual(flux["products"], 1)
        self.assertEqual(stored(N22), live(N22))


class EmptyDatabaseTests(TestCase):
    """A run before any data arrives."""

    def test_run_with_no_data_stores_the_current_night(self) -> None:
        """With no detections or products, the current night is stored as
        quiet and is the first night."""
        result = summarize_nights(NOW, NO_CAP)

        self.assertTrue(result.checked)
        self.assertEqual(list(summarized_at()), [N22])
        self.assertEqual(NightSummaryState.objects.get().first_night, N22)


class SummarizeLockTests(TransactionTestCase):
    """One run at a time."""

    def test_run_while_another_holds_the_lock_does_nothing(self) -> None:
        """With the summary lock held on another connection, a run reports
        skipped and stores nothing."""
        other = connections.create_connection("default")
        try:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(%s)", [SUMMARY_LOCK_KEY])

            result = summarize_nights(NOW, NO_CAP)

            self.assertTrue(result.skipped)
            self.assertFalse(NightSummary.objects.exists())
        finally:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [SUMMARY_LOCK_KEY])
            other.close()
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [SUMMARY_LOCK_KEY])
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute("SELECT pg_advisory_unlock(%s)", [SUMMARY_LOCK_KEY])
