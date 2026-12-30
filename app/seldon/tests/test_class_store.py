"""Tests for the stored class scores.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import timedelta
from typing import Any
from unittest import mock

from django.db import connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from seldon.models import ClassScore, ClassScoreState, Product, RubinObject
from seldon.read import class_store
from seldon.read.class_store import (
    CLASS_SCORE_LOCK_KEY,
    RefreshResult,
    refresh_class_scores,
)
from seldon.tests.test_alert_report import (
    CLASSES,
    FLUX,
    at,
    make_deployment,
    make_detection,
    make_outcome,
)

NOW = at("2026-11-22 18:00:00")
STORED = at("2026-11-13 05:00:00")
CAP = timedelta(seconds=60)


def scores(**probabilities: float) -> dict[str, Any]:
    """Build a class product's payload.

    Args:
        **probabilities: Class name to probability.

    Returns:
        The payload.
    """
    return {"probabilities": probabilities}


class RefreshTests(TestCase):
    """What a refresh keeps, on an object with two detections."""

    def setUp(self) -> None:
        """An object detected on 12 and 13 November, and one deployment."""
        self.obj = RubinObject.objects.create(dia_object_id=3003)
        self.early = make_detection(self.obj, 31, at("2026-11-12 04:00:00"))
        self.late = make_detection(self.obj, 32, at("2026-11-13 04:00:00"))
        self.deployment = make_deployment("1.0.0")

    def store(self, detection: Any, **kwargs: Any) -> Product:
        """Store a class product.

        Args:
            detection: Its detection.
            **kwargs: Passed to ``make_outcome``.

        Returns:
            The product.
        """
        return make_outcome(
            detection, self.deployment, CLASSES, "product", STORED, **kwargs
        ).product

    def test_later_detection_replaces_a_higher_score(self) -> None:
        """Scores of 0.9 then 0.2 leave one row with 0.2, with what the
        search shows of it."""
        self.store(self.early, payload=scores(SNIIn=0.9, SNIa=0.1))
        product = self.store(
            self.late,
            payload=scores(SNIIn=0.2, SNIa=0.8),
            caveats=("sparse_light_curve",),
        )
        Product.objects.filter(pk=product.pk).update(
            light_curve={"points": [{}, {}, {}]}
        )

        refresh_class_scores(NOW, CAP)

        row = ClassScore.objects.get()
        self.assertEqual(row.probabilities, {"SNIIn": 0.2, "SNIa": 0.8})
        self.assertEqual((row.rubin_object, row.product), (self.obj, product))
        self.assertEqual((row.deployment, row.head), (self.deployment, CLASSES))
        self.assertEqual(row.dia_source_id, 32)
        self.assertEqual(row.observed_mjd, self.late.observed_mjd)
        self.assertEqual((row.predicted_class, row.n_points), ("SNIa", 3))
        self.assertEqual([c["code"] for c in row.caveats], ["sparse_light_curve"])
        self.assertTrue(row.sparse)

    def test_order_of_storage_does_not_matter(self) -> None:
        """When the later detection's product is stored and read first, the
        earlier detection's does not replace it."""
        self.store(self.late, payload=scores(SNIIn=0.2, SNIa=0.8))
        refresh_class_scores(NOW, CAP)
        self.store(self.early, payload=scores(SNIIn=0.9, SNIa=0.1))
        refresh_class_scores(NOW, CAP)

        self.assertEqual(ClassScore.objects.get().dia_source_id, 32)

    def test_running_again_changes_nothing(self) -> None:
        """A second run leaves the same row."""
        self.store(self.early)
        refresh_class_scores(NOW, CAP)
        before = ClassScore.objects.values().get()

        refresh_class_scores(NOW, CAP)

        self.assertEqual(ClassScore.objects.values().get(), before)
        self.assertFalse(ClassScore.objects.get().sparse)

    def test_products_stored_before_the_rule_are_marked(self) -> None:
        """Scores built by the first rules are read again: of products with
        only negative flux, mixed flux and no point, the first alone gets
        the caveat, on the product and its scores, and only once."""
        products = {}
        for number, fluxes in ((1, [-5.0, -0.1]), (2, [-5.0, 0.0]), (3, [])):
            obj = RubinObject.objects.create(dia_object_id=number)
            product = self.store(
                make_detection(obj, number, at("2026-11-12 04:00:00")),
                caveats=("sparse_light_curve",),
            )
            Product.objects.filter(pk=product.pk).update(
                light_curve={"points": [{"flux": f} for f in fluxes]}
            )
            products[number] = product
        with mock.patch.object(class_store, "_mark_negative_flux"):
            refresh_class_scores(NOW, CAP)
        ClassScoreState.objects.update(rules_version=1)
        self.assertGreater(ClassScoreState.objects.get().watermark, 0)

        refresh_class_scores(NOW, CAP)
        ClassScoreState.objects.update(watermark=0)
        refresh_class_scores(NOW, CAP)

        sparse = {"code": "sparse_light_curve", "detail": {}}
        negative = {"code": "negative_flux_only", "detail": {"n_points": 2}}
        for number, caveats in (
            (1, [sparse, negative]),
            (2, [sparse]),
            (3, [sparse]),
        ):
            with self.subTest(number=number):
                products[number].refresh_from_db()
                self.assertEqual(products[number].caveats, caveats)
                row = ClassScore.objects.get(product=products[number])
                self.assertEqual(row.caveats, caveats)
        self.assertEqual(ClassScoreState.objects.get().rules_version, 2)

    def test_reading_again_continues_over_several_runs(self) -> None:
        """A run stopped by its cap while reading again does not start over
        the next time, and searches stay possible."""
        self.store(self.early)
        self.store(self.late)
        refresh_class_scores(NOW, CAP)
        ClassScoreState.objects.update(rules_version=1)

        with mock.patch.object(class_store, "BATCH_PRODUCTS", 1):
            first = refresh_class_scores(NOW, timedelta(0))
            self.assertTrue(ClassScoreState.objects.get().complete)
            second = refresh_class_scores(NOW, CAP)

        self.assertEqual(first, RefreshResult(read=1, caught_up=False))
        self.assertEqual(second, RefreshResult(read=1, caught_up=True))

    def test_each_deployment_has_its_own_row(self) -> None:
        """Two deployments' scores for one object are two rows."""
        self.store(self.early)
        make_outcome(self.early, make_deployment("2.0.0"), CLASSES, "product", STORED)

        refresh_class_scores(NOW, CAP)

        self.assertEqual(ClassScore.objects.count(), 2)

    def test_other_outcomes_are_ignored(self) -> None:
        """Flux products, refusals and failures give no scores."""
        make_outcome(
            self.early,
            self.deployment,
            FLUX,
            "product",
            STORED,
            payload={"times": [], "bands": [], "flux": [], "flux_err": []},
        )
        make_outcome(self.early, self.deployment, CLASSES, "refusal", STORED)
        make_outcome(self.late, self.deployment, CLASSES, "failure", STORED)

        result = refresh_class_scores(NOW, CAP)

        self.assertEqual(result, RefreshResult(read=1, caught_up=True))
        self.assertFalse(ClassScore.objects.exists())

    def test_empty_database_is_complete(self) -> None:
        """With no products there is nothing left to build."""
        self.assertTrue(refresh_class_scores(NOW, CAP).caught_up)

        state = ClassScoreState.objects.get()
        self.assertEqual((state.complete, state.refreshed_at), (True, NOW))

    def test_time_cap_leaves_the_build_incomplete_until_the_next_run(self) -> None:
        """A run stopped after one batch says so and records no refresh
        time; the next run reads the rest."""
        self.store(self.early)
        self.store(self.late)
        with mock.patch.object(class_store, "BATCH_PRODUCTS", 1):
            first = refresh_class_scores(NOW, timedelta(0))
            state = ClassScoreState.objects.get()
            self.assertEqual(first, RefreshResult(read=1, caught_up=False))
            self.assertEqual((state.complete, state.refreshed_at), (False, None))
            self.assertEqual(ClassScore.objects.get().dia_source_id, 31)

            second = refresh_class_scores(NOW, CAP)

        self.assertEqual(second, RefreshResult(read=1, caught_up=True))
        self.assertEqual(ClassScore.objects.get().dia_source_id, 32)
        self.assertEqual(ClassScoreState.objects.get().refreshed_at, NOW)

    def test_watermark_stays_below_the_first_unsettled_product(self) -> None:
        """A later batch that looks settled does not carry the watermark
        past a product that is not."""
        first = self.store(self.early)
        recent = self.store(self.late)
        Product.objects.filter(pk=recent.pk).update(stored_at=timezone.now())
        self.store(make_detection(self.obj, 33, at("2026-11-14 04:00:00")))

        with mock.patch.object(class_store, "BATCH_PRODUCTS", 1):
            refresh_class_scores(NOW, CAP)

        self.assertEqual(ClassScore.objects.get().dia_source_id, 33)
        self.assertEqual(ClassScoreState.objects.get().watermark, first.pk)

    def test_later_backlog_does_not_look_current(self) -> None:
        """After a complete build, a run stopped by its cap keeps the
        earlier refresh time."""
        refresh_class_scores(NOW, CAP)
        self.store(self.early)
        self.store(self.late)
        with mock.patch.object(class_store, "BATCH_PRODUCTS", 1):
            refresh_class_scores(NOW + timedelta(hours=1), timedelta(0))

        state = ClassScoreState.objects.get()
        self.assertEqual((state.complete, state.refreshed_at), (True, NOW))


class OpenTransactionTests(TransactionTestCase):
    """Products whose transactions commit late, on two connections."""

    def setUp(self) -> None:
        """A second connection to the test database."""
        self.other = connections.create_connection("default")
        self.addCleanup(self.other.close)

    def test_product_committed_late_is_not_missed(self) -> None:
        """A product takes a lower id in a transaction that stays open while
        a higher id, stored since it began, is read. However long ago that
        was, the lower id is read once it commits.

        The margin is zero here, so only the open transaction, not the
        margin, can hold the watermark back.
        """
        deployment = make_deployment("1.0.0")
        slow, quick = (
            make_detection(
                RubinObject.objects.create(dia_object_id=n),
                n,
                at("2026-11-12 04:00:00"),
            )
            for n in (31, 41)
        )
        claim = make_outcome(slow, deployment, CLASSES, "due")
        self.other.set_autocommit(False)
        with self.other.cursor() as cursor:
            cursor.execute(
                "INSERT INTO seldon_product (claim_id, output_kind, payload, "
                "caveats, light_curve, app_version, stored_at) VALUES "
                "(%s, %s, %s, '[]', '{}', 'test', now())",
                [claim.pk, "class_probabilities", '{"probabilities": {"SNIa": 1.0}}'],
            )
        make_outcome(quick, deployment, CLASSES, "product", timezone.now())

        with mock.patch.object(class_store, "SETTLED_AFTER", timedelta(0)):
            refresh_class_scores(NOW, CAP)
            self.assertEqual(ClassScore.objects.get().dia_source_id, 41)
            self.assertEqual(ClassScoreState.objects.get().watermark, 0)

            self.other.commit()
            refresh_class_scores(NOW, CAP)

        self.assertEqual(ClassScore.objects.count(), 2)
        self.assertEqual(
            ClassScoreState.objects.get().watermark,
            Product.objects.order_by("-pk").first().pk,
        )

    def test_recent_products_are_read_again(self) -> None:
        """A product stored within the margin is scored but not passed, so a
        worker's clock running behind cannot hide a lower id."""
        detection = make_detection(
            RubinObject.objects.create(dia_object_id=31), 31, at("2026-11-12 04:00:00")
        )
        make_outcome(
            detection, make_deployment("1.0.0"), CLASSES, "product", timezone.now()
        )

        refresh_class_scores(NOW, CAP)

        self.assertEqual(ClassScore.objects.count(), 1)
        self.assertEqual(ClassScoreState.objects.get().watermark, 0)


class LockTests(TransactionTestCase):
    """A refresh while another holds the lock."""

    def test_held_lock_skips(self) -> None:
        """Nothing is read and no state is stored."""
        other = connections.create_connection("default")
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", [CLASS_SCORE_LOCK_KEY])

        self.assertEqual(refresh_class_scores(NOW, CAP), RefreshResult(skipped=True))
        self.assertFalse(ClassScoreState.objects.exists())
