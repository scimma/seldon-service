"""Prometheus gauges for whether intake and forecasting are keeping up.

The service has no long-running web process that sees alerts arrive or
outcomes being stored, so every gauge is read from the database when
Prometheus scrapes. Each one answers a question an alert rule asks:

- Has a broker gone quiet? Seconds since each broker's latest consumer
  commit, or, before its first, since a consumer started reading it (the
  consumer records that baseline). It grows whenever a broker sends nothing,
  including when Rubin is not sending at all, so the alert compares it
  across brokers: one broker quiet while another still delivers.
- Is the consumer running? Seconds since the newest consumer heartbeat. The
  consumer writes it about once a minute whether or not alerts arrive, so
  it tells a stopped consumer from a quiet night, which neither the broker
  ages nor a stream-gap record can: the consumer writes a gap only when it
  notices silence, and nothing at all once it has died.
- Is it night? Whether now falls in the configured Rubin observing window,
  so an owed detection left unclaimed is alarming only when alerts are
  expected.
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

from django.db import DatabaseError, connection
from django.db.models import Exists, Max, Min, OuterRef
from django.utils import timezone
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from seldon.config.brokers import BabamulSettings, FinkSettings, LasairSettings
from seldon.config.intake import get_intake_settings
from seldon.deployments import revision_in_effect
from seldon.management.commands.consume_alerts import night_window
from seldon.models import (
    ConsumerHeartbeat,
    ConsumerLastCommit,
    Delivery,
    Detection,
    ModelDeployment,
    OutcomeClaim,
)

logger = logging.getLogger("seldon.metrics")

#: The brokers the service can consume from.
BROKER_NAMES = (FinkSettings.name, LasairSettings.name, BabamulSettings.name)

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
        up = GaugeMetricFamily("seldon_up", "1 when the database answered.")
        try:
            families = list(self._families(now))
        except DatabaseError as error:
            logger.warning("Metrics could not read the database: %s", error)
            up.add_metric([], 0)
            yield up
            return
        finally:
            # Each scrape runs on a fresh server thread; without this its
            # connection stays open until the garbage collector finds it. A
            # caller inside a transaction (a test) keeps its connection.
            if not connection.in_atomic_block:
                connection.close()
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

        yield _broker_ages(
            "seldon_broker_last_commit_age_seconds",
            "Seconds since the latest consumer commit from each broker.",
            now,
            {
                row["broker"]: row["latest"]
                for row in ConsumerLastCommit.objects.values("broker").annotate(
                    latest=Max("committed_at")
                )
            },
        )
        consumer = GaugeMetricFamily(
            "seldon_consumer_heartbeat_age_seconds",
            "Seconds since the newest heartbeat from any consumer instance.",
        )
        beat = ConsumerHeartbeat.objects.aggregate(latest=Max("beat_at"))["latest"]
        if beat is not None:
            consumer.add_metric([], (now - beat).total_seconds())
        yield consumer

        # Every broker the service knows, plus any a commit names: listing
        # them lets each lookup use the (broker, received_at) index.
        brokers = set(BROKER_NAMES) | set(
            ConsumerLastCommit.objects.values_list("broker", flat=True)
        )
        yield _broker_ages(
            "seldon_broker_last_delivery_age_seconds",
            "Seconds since the newest delivery received from each broker.",
            now,
            {
                broker: Delivery.objects.filter(broker=broker)
                .order_by("-received_at")
                .values_list("received_at", flat=True)
                .first()
                for broker in sorted(brokers)
            },
        )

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
            deployment = by_id[row["deployment"]]
            revision = revision_in_effect(deployment, row["head"], now)
            if row["oldest"] is None or revision is None or not revision.enabled:
                continue
            family.add_metric(
                [deployment.package_name, deployment.package_version, row["head"]],
                (now - row["oldest"]).total_seconds(),
            )
        return family

    @staticmethod
    def _oldest_unclaimed(now: datetime) -> GaugeMetricFamily:
        """The age of the oldest recent owed detection no live deployment claimed.

        A detection whose light curve was released is never claimed, so it
        is not counted.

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
                light_curve_released_at__isnull=True,
            )
            .exclude(Exists(live_claim))
            .aggregate(oldest=Min("owed_at"))["oldest"]
        )
        family.add_metric([], 0 if oldest is None else (now - oldest).total_seconds())
        return family


def _broker_ages(
    name: str, documentation: str, now: datetime, latest: dict[str, datetime | None]
) -> GaugeMetricFamily:
    """A per-broker gauge of seconds since a timestamp.

    Args:
        name: The metric's name.
        documentation: Its help text.
        now: The time the scrape is taken at.
        latest: Each broker's latest timestamp; a broker with ``None`` has no
            series.

    Returns:
        The gauge family.
    """
    family = GaugeMetricFamily(name, documentation, labels=["broker"])
    for broker, moment in latest.items():
        if moment is not None:
            family.add_metric([broker], (now - moment).total_seconds())
    return family
