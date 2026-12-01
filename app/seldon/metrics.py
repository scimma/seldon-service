"""Prometheus gauges for whether intake and forecasting are keeping up.

The service has no long-running web process that sees alerts arrive or
outcomes being stored, so every gauge is read from the database when
Prometheus scrapes. Each one answers a question an alert rule asks:

- Has a broker gone quiet? Seconds since each broker's latest consumer
  commit. It keeps growing whether the broker stopped sending or the consumer
  stopped running, which a stream-gap record cannot show: the consumer writes
  one only when it notices silence, and nothing at all once it has died.
- Is it night? Whether now falls in the configured Rubin observing window,
  so a quiet broker is alarming only when alerts are expected.
- Is forecasting keeping up? The age of the oldest due outcome per live
  deployment and enabled head, and the age of the oldest recently owed
  detection that no live deployment has claimed at all (a deployment retired
  with no successor enabled leaves detections like that, and no due outcome
  ever shows it).
- Are the workers alive? Seconds since each live deployment's heartbeat.

The collector never raises on a database error: it reports ``seldon_up`` as 0
so the scrape still succeeds and the alert rules see the outage.
"""

import logging
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta

from django.db import DatabaseError
from django.db.models import Exists, Max, Min, OuterRef
from django.utils import timezone
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from seldon.config.intake import get_intake_settings
from seldon.management.commands.consume_alerts import night_window
from seldon.models import (
    ConsumerLastCommit,
    Delivery,
    Detection,
    HeadRevision,
    ModelDeployment,
    OutcomeClaim,
)

logger = logging.getLogger("seldon.metrics")

#: How far back an owed detection counts when looking for ones no live
#: deployment has claimed. Older ones belong to history, not to a stall.
UNCLAIMED_LOOKBACK = timedelta(hours=24)


class SeldonCollector(Collector):
    """Reads the service's health gauges from the database on each scrape."""

    def __init__(self, clock: Callable[[], datetime] = timezone.now) -> None:
        """Create the collector.

        Args:
            clock: Returns the current aware time; tests pass a fixed one.
        """
        self._clock = clock

    def collect(self) -> Iterator[GaugeMetricFamily]:
        """Yield every gauge, or only ``seldon_up`` at 0 when the database fails.

        Yields:
            The gauge families described in the module docstring.
        """
        now = self._clock()
        try:
            families = list(self._families(now))
        except DatabaseError as error:
            # A warning, not a traceback: a database held empty or down for
            # hours is scraped every few seconds.
            logger.warning("Metrics could not read the database: %s", error)
            up = GaugeMetricFamily("seldon_up", "1 when the database answered.")
            up.add_metric([], 0)
            yield up
            return
        up = GaugeMetricFamily("seldon_up", "1 when the database answered.")
        up.add_metric([], 1)
        yield up
        yield from families

    def _families(self, now: datetime) -> Iterator[GaugeMetricFamily]:
        """Build every gauge from the database.

        Args:
            now: The time the scrape is taken at.

        Yields:
            The gauge families.

        Raises:
            DatabaseError: When a query fails.
        """
        intake = get_intake_settings()
        night = GaugeMetricFamily(
            "seldon_night_window",
            "1 while now falls in the configured Rubin observing window.",
        )
        in_night = night_window(
            now, intake.night_start_utc_hour, intake.night_end_utc_hour
        )
        night.add_metric([], 0 if in_night is None else 1)
        yield night

        commit_age = GaugeMetricFamily(
            "seldon_broker_last_commit_age_seconds",
            "Seconds since the latest consumer commit from each broker.",
            labels=["broker"],
        )
        for row in ConsumerLastCommit.objects.values("broker").annotate(
            latest=Max("committed_at")
        ):
            commit_age.add_metric(
                [row["broker"]], (now - row["latest"]).total_seconds()
            )
        yield commit_age

        delivery_age = GaugeMetricFamily(
            "seldon_broker_last_delivery_age_seconds",
            "Seconds since the newest delivery received from each broker.",
            labels=["broker"],
        )
        for row in Delivery.objects.values("broker").annotate(
            latest=Max("received_at")
        ):
            delivery_age.add_metric(
                [row["broker"]], (now - row["latest"]).total_seconds()
            )
        yield delivery_age

        live = list(ModelDeployment.objects.filter(retired_at__isnull=True))
        heartbeat = GaugeMetricFamily(
            "seldon_deployment_heartbeat_age_seconds",
            "Seconds since a live deployment's worker last reported in.",
            labels=["package", "version"],
        )
        for deployment in live:
            if deployment.last_heartbeat_at is not None:
                heartbeat.add_metric(
                    [deployment.package_name, deployment.package_version],
                    (now - deployment.last_heartbeat_at).total_seconds(),
                )
        yield heartbeat

        yield self._oldest_due(now, live)
        yield self._oldest_unclaimed(now)

    def _oldest_due(
        self, now: datetime, live: list[ModelDeployment]
    ) -> GaugeMetricFamily:
        """The age of the oldest due outcome per live deployment and enabled head.

        Age runs from when the detection became owed. A head whose latest
        revision in effect is disabled is left out: its due outcomes are not
        expected to be worked.

        Args:
            now: The time the scrape is taken at.
            live: The deployments that are not retired.

        Returns:
            The gauge family.
        """
        family = GaugeMetricFamily(
            "seldon_oldest_due_outcome_age_seconds",
            "Age of the oldest detection still due an outcome, per live "
            "deployment and enabled head.",
            labels=["package", "version", "head"],
        )
        by_id = {deployment.pk: deployment for deployment in live}
        rows = (
            OutcomeClaim.objects.filter(
                state=OutcomeClaim.State.DUE, deployment__in=by_id
            )
            .values("deployment", "head")
            .annotate(oldest=Min("detection__owed_at"))
        )
        for row in rows:
            if row["oldest"] is None or not self._head_enabled(
                row["deployment"], row["head"], now
            ):
                continue
            deployment = by_id[row["deployment"]]
            family.add_metric(
                [deployment.package_name, deployment.package_version, row["head"]],
                (now - row["oldest"]).total_seconds(),
            )
        return family

    @staticmethod
    def _head_enabled(deployment_id: int, head: str, now: datetime) -> bool:
        """Whether a head's revision in effect now is enabled.

        Args:
            deployment_id: The deployment's primary key.
            head: The head's name.
            now: The time the scrape is taken at.

        Returns:
            ``True`` when the latest revision effective at or before now is
            enabled.
        """
        revision = (
            HeadRevision.objects.filter(
                deployment_id=deployment_id, head=head, effective_at__lte=now
            )
            .order_by("-effective_at", "-created_at")
            .values_list("enabled", flat=True)
            .first()
        )
        return bool(revision)

    @staticmethod
    def _oldest_unclaimed(now: datetime) -> GaugeMetricFamily:
        """The age of the oldest recent owed detection no live deployment claimed.

        Args:
            now: The time the scrape is taken at.

        Returns:
            The gauge family, at 0 when every recent owed detection is claimed.
        """
        family = GaugeMetricFamily(
            "seldon_oldest_unclaimed_owed_age_seconds",
            "Age of the oldest detection owed in the last day that no live "
            "deployment has claimed; 0 when there is none.",
        )
        live_claim = OutcomeClaim.objects.filter(
            detection=OuterRef("pk"), deployment__retired_at__isnull=True
        )
        oldest = (
            Detection.objects.filter(
                state=Detection.State.OWED,
                owed_at__gte=now - UNCLAIMED_LOOKBACK,
            )
            .exclude(Exists(live_claim))
            .aggregate(oldest=Min("owed_at"))["oldest"]
        )
        family.add_metric([], 0 if oldest is None else (now - oldest).total_seconds())
        return family
