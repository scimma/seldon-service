"""Tests for the health gauges Prometheus scrapes.

Each gauge backs an alert rule, so the tests check the values the rules read:
how stale a broker is, whether it is night, how old the oldest outcome still
due is, and whether recent owed detections are claimed by a live deployment.
"""

from datetime import UTC, datetime, timedelta
from unittest import mock

from django.db import OperationalError
from django.test import TestCase
from prometheus_client.registry import CollectorRegistry

from seldon.metrics import SeldonCollector
from seldon.models import (
    ConsumerHeartbeat,
    ConsumerLastCommit,
    Delivery,
    Detection,
    HeadRevision,
    ModelDeployment,
    OutcomeClaim,
    RubinObject,
)

NOW = datetime(2026, 12, 2, 3, 0, tzinfo=UTC)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def scrape(now: datetime = NOW) -> CollectorRegistry:
    """Collect every gauge as of a fixed time.

    Args:
        now: The time the scrape is taken at.

    Returns:
        A registry holding the collector, to read samples from.
    """
    registry = CollectorRegistry()
    registry.register(SeldonCollector(clock=lambda: now))
    return registry


def deployment(version: str, retired: bool = False) -> ModelDeployment:
    """Register a reference deployment.

    Args:
        version: Its package version.
        retired: Whether it is retired.

    Returns:
        The deployment.
    """
    return ModelDeployment.objects.create(
        package_name="seldon-reference",
        package_version=version,
        contract_version="1.0",
        artifact_digest="sha256:" + version,
        declaration={},
        retired_at=NOW - timedelta(days=1) if retired else None,
    )


def revision(target: ModelDeployment, head: str, enabled: bool) -> HeadRevision:
    """Add a head revision effective from the epoch.

    Args:
        target: The deployment.
        head: The head's name.
        enabled: Whether the head is enabled.

    Returns:
        The revision.
    """
    return HeadRevision.objects.create(
        deployment=target, head=head, enabled=enabled, effective_at=EPOCH
    )


class DetectionFactory:
    """Makes owed detections on one object with increasing source ids."""

    def __init__(self) -> None:
        """Create the object the detections belong to."""
        self.rubin_object = RubinObject.objects.create(dia_object_id=7007)
        self.next_id = 1

    def owed(self, minutes_ago: float) -> Detection:
        """Store a detection that became owed some minutes before ``NOW``.

        Args:
            minutes_ago: How long ago it became owed.

        Returns:
            The detection.
        """
        self.next_id += 1
        return Detection.objects.create(
            dia_source_id=self.next_id,
            rubin_object=self.rubin_object,
            state=Detection.State.OWED,
            observed_mjd=61000.0,
            owed_at=NOW - timedelta(minutes=minutes_ago),
        )


def claim(
    detection: Detection, target: ModelDeployment, head: str, rev: HeadRevision
) -> OutcomeClaim:
    """Store a due claim.

    Args:
        detection: The detection owed the outcome.
        target: The deployment that owes it.
        head: The head's name.
        rev: The revision it is owed under.

    Returns:
        The claim.
    """
    return OutcomeClaim.objects.create(
        detection=detection, deployment=target, head=head, revision=rev
    )


class OutcomeGaugeTests(TestCase):
    """The gauges that show whether forecasting keeps up."""

    def setUp(self) -> None:
        """Make the detection factory."""
        self.detections = DetectionFactory()

    def test_oldest_due_age_per_enabled_head(self) -> None:
        """The oldest of two due claims gives the head's age."""
        live = deployment("2.0.1")
        rev = revision(live, "flux_forecast", enabled=True)
        claim(self.detections.owed(40), live, "flux_forecast", rev)
        claim(self.detections.owed(5), live, "flux_forecast", rev)
        age = scrape().get_sample_value(
            "seldon_oldest_due_outcome_age_seconds",
            {
                "package": "seldon-reference",
                "version": "2.0.1",
                "head": "flux_forecast",
            },
        )
        self.assertEqual(age, 2400.0)

    def test_disabled_head_is_not_reported(self) -> None:
        """A due claim under a head now disabled has no series."""
        live = deployment("2.0.1")
        rev = revision(live, "classification", enabled=True)
        claim(self.detections.owed(40), live, "classification", rev)
        HeadRevision.objects.create(
            deployment=live,
            head="classification",
            enabled=False,
            effective_at=NOW - timedelta(hours=1),
        )
        age = scrape().get_sample_value(
            "seldon_oldest_due_outcome_age_seconds",
            {
                "package": "seldon-reference",
                "version": "2.0.1",
                "head": "classification",
            },
        )
        self.assertIsNone(age)

    def test_unclaimed_owed_detection_sets_gauge(self) -> None:
        """An owed detection claimed only by a retired deployment counts."""
        old = deployment("2.0.0", retired=True)
        rev = revision(old, "flux_forecast", enabled=True)
        claim(self.detections.owed(45), old, "flux_forecast", rev)
        self.detections.owed(20)
        value = scrape().get_sample_value("seldon_oldest_unclaimed_owed_age_seconds")
        self.assertEqual(value, 2700.0)

    def test_detection_claimed_by_live_deployment_is_not_unclaimed(self) -> None:
        """A live deployment's claim, due or not, clears the gauge."""
        live = deployment("2.0.1")
        rev = revision(live, "flux_forecast", enabled=True)
        claim(self.detections.owed(45), live, "flux_forecast", rev)
        value = scrape().get_sample_value("seldon_oldest_unclaimed_owed_age_seconds")
        self.assertEqual(value, 0.0)

    def test_owed_detection_with_no_claim_counts(self) -> None:
        """An owed detection nobody has claimed gives its own age."""
        self.detections.owed(20)
        value = scrape().get_sample_value("seldon_oldest_unclaimed_owed_age_seconds")
        self.assertEqual(value, 1200.0)

    def test_old_unclaimed_detection_is_history(self) -> None:
        """A detection owed more than a day ago does not count."""
        self.detections.owed(25 * 60)
        value = scrape().get_sample_value("seldon_oldest_unclaimed_owed_age_seconds")
        self.assertEqual(value, 0.0)

    def test_retired_deployment_has_no_heartbeat(self) -> None:
        """Only live deployments report a heartbeat age."""
        live = deployment("2.0.1")
        ModelDeployment.objects.filter(pk=live.pk).update(
            last_heartbeat_at=NOW - timedelta(seconds=90)
        )
        old = deployment("2.0.0", retired=True)
        ModelDeployment.objects.filter(pk=old.pk).update(last_heartbeat_at=NOW)
        registry = scrape()
        self.assertEqual(
            registry.get_sample_value(
                "seldon_deployment_heartbeat_age_seconds",
                {"package": "seldon-reference", "version": "2.0.1"},
            ),
            90.0,
        )
        self.assertIsNone(
            registry.get_sample_value(
                "seldon_deployment_heartbeat_age_seconds",
                {"package": "seldon-reference", "version": "2.0.0"},
            )
        )


class IntakeGaugeTests(TestCase):
    """The gauges that show whether brokers are still delivering."""

    def test_last_commit_age_takes_newest_instance(self) -> None:
        """A broker's age is from its newest commit across instances."""
        ConsumerLastCommit.objects.create(
            broker="lasair", instance="a", committed_at=NOW - timedelta(minutes=50)
        )
        ConsumerLastCommit.objects.create(
            broker="lasair", instance="b", committed_at=NOW - timedelta(minutes=10)
        )
        value = scrape().get_sample_value(
            "seldon_broker_last_commit_age_seconds", {"broker": "lasair"}
        )
        self.assertEqual(value, 600.0)

    def test_last_delivery_age_per_broker(self) -> None:
        """A broker with deliveries reports its newest; one without has none."""
        detections = DetectionFactory()
        for minutes in (30, 3):
            Delivery.objects.create(
                detection=detections.owed(minutes),
                broker="fink",
                role=Delivery.Role.QUALIFYING,
                received_at=NOW - timedelta(minutes=minutes),
            )
        registry = scrape()
        self.assertEqual(
            registry.get_sample_value(
                "seldon_broker_last_delivery_age_seconds", {"broker": "fink"}
            ),
            180.0,
        )
        self.assertIsNone(
            registry.get_sample_value(
                "seldon_broker_last_delivery_age_seconds", {"broker": "babamul"}
            )
        )

    def test_consumer_heartbeat_age_takes_newest_instance(self) -> None:
        """The consumer's heartbeat age is from its newest instance, so a
        stopped replica's old row does not make a live consumer look
        stalled."""
        ConsumerHeartbeat.objects.create(
            instance="a", beat_at=NOW - timedelta(minutes=50)
        )
        ConsumerHeartbeat.objects.create(
            instance="b", beat_at=NOW - timedelta(seconds=90)
        )
        value = scrape().get_sample_value("seldon_consumer_heartbeat_age_seconds")
        self.assertEqual(value, 90.0)

    def test_no_consumer_heartbeat_has_no_series(self) -> None:
        """Before any consumer has run there is no heartbeat age."""
        self.assertIsNone(
            scrape().get_sample_value("seldon_consumer_heartbeat_age_seconds")
        )

    @mock.patch.dict(
        "os.environ",
        {
            "SELDON_INTAKE_NIGHT_START_UTC_HOUR": "23",
            "SELDON_INTAKE_NIGHT_END_UTC_HOUR": "11",
        },
    )
    def test_night_window_follows_intake_hours(self) -> None:
        """With night hours 23 to 11 UTC, 03:00 is night and 15:00 is not."""
        self.assertEqual(scrape(NOW).get_sample_value("seldon_night_window"), 1.0)
        self.assertEqual(
            scrape(NOW.replace(hour=15)).get_sample_value("seldon_night_window"), 0.0
        )


class DatabaseOutageTests(TestCase):
    """The scrape still answers when the database does not."""

    def test_database_error_reports_down(self) -> None:
        """A failing query yields ``seldon_up`` 0 and no other gauge."""
        registry = scrape()
        with mock.patch(
            "seldon.metrics.ConsumerLastCommit.objects.values",
            side_effect=OperationalError("gone"),
        ):
            up = registry.get_sample_value("seldon_up")
            night = registry.get_sample_value("seldon_night_window")
        self.assertEqual(up, 0.0)
        self.assertIsNone(night)
