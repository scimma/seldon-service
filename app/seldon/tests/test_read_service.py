"""Tests for the service description.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import timedelta
from typing import Any

from django.test import TestCase, override_settings

from seldon.config.api import ApiSettings
from seldon.models import HeadRevision, ModelDeployment, RubinObject
from seldon.read.class_store import refresh_class_scores
from seldon.read.service import service_description
from seldon.tests.test_alert_report import (
    CLASSES,
    FLUX,
    REFERENCE,
    at,
    make_deployment,
    make_detection,
    make_outcome,
)


class ServiceDescriptionTests(TestCase):
    """What the description says of models, brokers and limits."""

    @override_settings(API_LIMITS=ApiSettings(described_brokers="fink,lasair,babamul"))
    def test_brokers_need_no_credentials(self) -> None:
        """With no broker variable set, each named broker has its role and
        the cuts the consumer uses; Babamul qualifies nothing."""
        found = service_description()

        self.assertEqual(
            found["brokers"],
            [
                {
                    "name": "fink",
                    "role": "qualifying",
                    "reliability_cut": 0.6,
                    "sn_like_threshold": 0.5,
                },
                {
                    "name": "lasair",
                    "role": "qualifying",
                    "reliability_cut": 0.6,
                    "sn_like_threshold": 1.0,
                },
                {
                    "name": "babamul",
                    "role": "full_stream",
                    "reliability_cut": None,
                    "sn_like_threshold": None,
                },
            ],
        )
        self.assertEqual(found["caveats"], [])

    def test_unnamed_brokers_are_not_passed_off_as_none(self) -> None:
        """A deployment that names no brokers says that it does not say."""
        found = service_description()

        self.assertEqual(found["brokers"], [])
        self.assertEqual(found["caveats"][0]["code"], "brokers_not_listed")

    def test_live_models_only_with_their_classes(self) -> None:
        """The retired release is absent; the live one lists its heads,
        whether each is enabled, and the classes of its class head."""
        make_deployment("1.0.0", retired=True)
        live = make_deployment("2.0.0")
        ModelDeployment.objects.filter(pk=live.pk).update(
            declaration={
                "heads": [
                    {"name": CLASSES, "output_kind": "class_probabilities"},
                    {"name": FLUX, "output_kind": "flux_series"},
                ]
            }
        )
        observed = at("2026-11-12 04:00:00")
        detection = make_detection(
            RubinObject.objects.create(dia_object_id=1), 10, observed
        )
        make_outcome(detection, live, CLASSES, "product", observed)
        refresh_class_scores(at("2026-11-12 18:00:00"), timedelta(seconds=60))

        (model,) = service_description()["models"]

        self.assertEqual(model["model"], {"name": REFERENCE, "version": "2.0.0"})
        self.assertEqual(
            model["heads"],
            [
                {
                    "head": CLASSES,
                    "output_kind": "class_probabilities",
                    "enabled": True,
                    "classes": ["SNII", "SNIa"],
                },
                {
                    "head": FLUX,
                    "output_kind": "flux_series",
                    "enabled": False,
                    "classes": None,
                },
            ],
        )

    def test_latest_revision_decides_whether_a_head_is_enabled(self) -> None:
        """A head enabled and later disabled is reported as disabled."""
        live = make_deployment("2.0.0")
        ModelDeployment.objects.filter(pk=live.pk).update(
            declaration={"heads": [{"name": FLUX, "output_kind": "flux_series"}]}
        )

        def enabled(*revisions: Any) -> bool:
            for when, on in revisions:
                HeadRevision.objects.create(
                    deployment=live, head=FLUX, enabled=on, effective_at=at(when)
                )
            return service_description()["models"][0]["heads"][0]["enabled"]

        self.assertTrue(enabled(("2026-11-01 00:00:00", True)))
        self.assertFalse(enabled(("2026-11-02 00:00:00", False)))

    @override_settings(
        API_LIMITS=ApiSettings(
            api_lookup_max_objects=37, mcp_class_search_max=13, api_max_nights=9
        )
    )
    def test_limits_are_the_ones_in_force(self) -> None:
        """Changed caps show, and the default period never exceeds the
        longest allowed."""
        found = service_description()

        self.assertEqual(found["limits"]["rest"]["lookup_max_objects"], 37)
        self.assertEqual(found["limits"]["chat"]["class_search_max"], 13)
        self.assertEqual(found["class_search_default_nights"], 9)

    def test_submitted_photometry_is_not_answered(self) -> None:
        """The list names what a caller may expect but will not find."""
        statements = " ".join(service_description()["does_not_answer"])

        self.assertIn("photometry you submit", statements)
        self.assertIn("Crossmatch", statements)
