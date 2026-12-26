"""Tests for the alert consumer: the long-running intake process.

The consumer reads recorded broker alerts from ``seldon.tests.fixtures.
broker_alerts`` through an in-memory fake adapter that behaves like a Kafka
partition: a log of messages and a committed position that only moves when
an alert is acknowledged. The engine and the database (the compose ``db``
service) are used as they are. Database outages are injected with a query
wrapper.

Expected owed detections are worked out here from the recorded alerts and
the thresholds these tests configure, never from the consumer or the engine.
"""

import dataclasses
import copy
import os
import signal
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest import mock

from confluent_kafka import KafkaError, KafkaException
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import TestCase

from seldon import services
from seldon.config.intake import IntakeSettings
from seldon.domain.intake.delivery import BrokerRole, Delivery, Point
from seldon.domain.intake.qualification import Thresholds
from seldon.infrastructure.brokers.base import (
    BrokerAdapter,
    GapKind,
    IntakeSkipReport,
    ParseContext,
    Polled,
    StreamGapReport,
)
from seldon.infrastructure.brokers.kafka import KafkaBrokerAdapter
from seldon.infrastructure.brokers.parsers import parse_alert
from seldon.management.commands.consume_alerts import IntakeConsumer
from seldon.intake.engine import process_delivery, sweep_pending
from seldon.models import Delivery as StoredDelivery
from seldon.models import (
    ConsumerHeartbeat,
    ConsumerLastCommit,
    Detection,
    IntakeLagCount,
    IntakeSkip,
    OutcomeClaim,
    StreamGap,
)
from seldon.tests.fixtures.broker_alerts import babamul, fink, lasair
from seldon.tests.test_broker_adapters import (
    FakeConsumer,
    _lasair_messages,
    _lasair_settings,
    _ms,
)

#: When the fake brokers' alerts are received.
RECEIVED = datetime(2026, 11, 13, 1, 0, tzinfo=UTC)

#: The cuts these tests configure: Fink 0.6 / 0.5, Lasair 0.6 / 1.0.
FINK_CUT, FINK_SN_LIKE = 0.6, 0.5
LASAIR_CUT, LASAIR_SN_LIKE = 0.6, 1.0
THRESHOLDS = {
    "fink": Thresholds(reliability_cut=FINK_CUT, sn_like_threshold=FINK_SN_LIKE),
    "lasair": Thresholds(reliability_cut=LASAIR_CUT, sn_like_threshold=LASAIR_SN_LIKE),
}

#: The environment the command reads: every broker enabled, with stand-in
#: connection values (the fake adapters never use them).
BROKER_ENV = {
    "SELDON_FINK_ENABLED": "true",
    "SELDON_FINK_BOOTSTRAP_SERVERS": "fink.invalid:9092",
    "SELDON_FINK_GROUP_ID": "test-group",
    "SELDON_FINK_RELIABILITY_CUT": str(FINK_CUT),
    "SELDON_FINK_SN_LIKE_THRESHOLD": str(FINK_SN_LIKE),
    "SELDON_LASAIR_ENABLED": "true",
    "SELDON_LASAIR_RELIABILITY_CUT": str(LASAIR_CUT),
    "SELDON_LASAIR_SN_LIKE_THRESHOLD": str(LASAIR_SN_LIKE),
    "SELDON_BABAMUL_ENABLED": "true",
    "SELDON_BABAMUL_USERNAME": "tester",
    "SELDON_BABAMUL_PASSWORD": "not-a-password",
    "SELDON_BABAMUL_GROUP_ID": "tester-group",
}

ROLES = {
    "fink": BrokerRole.QUALIFYING,
    "lasair": BrokerRole.QUALIFYING,
    "babamul": BrokerRole.FULL_STREAM,
}


def fink_source(message: dict[str, Any]) -> tuple[int, float, float | None]:
    """A recorded Fink alert's diaSourceId, reliability, and SN-like score.

    Args:
        message: One recorded Fink message.

    Returns:
        The detection's identifier and its two scores, as recorded.
    """
    alert = message["alert"]
    source = alert["diaSource"]
    return (
        source["diaSourceId"],
        source["reliability"],
        alert["clf"]["snnSnVsOthers_score"],
    )


def lasair_source(message: dict[str, Any]) -> tuple[int, float, str]:
    """A recorded Lasair alert's latest diaSourceId, reliability, and class.

    Args:
        message: One recorded Lasair message.

    Returns:
        The latest detection's identifier, its reliability, and the
        Sherlock class, as recorded.
    """
    sources = message["alert"]["alert"]["diaSourcesList"]
    latest = max(sources, key=lambda s: s["midpointMjdTai"])
    return (
        latest["diaSourceId"],
        latest["reliability"],
        message["alert"]["classification"],
    )


def expected_owed() -> set[int]:
    """The detections the recorded alerts qualify, under these tests' cuts.

    A Fink alert qualifies when its reliability and SuperNNova score meet
    Fink's cut and threshold. A Lasair alert qualifies when its reliability
    meets Lasair's cut and Sherlock calls it SN or NT. Babamul never
    qualifies. Each recorded alert is a different object, so a qualifying
    alert's detection is owed and nothing else is.

    Returns:
        The diaSourceId of each detection owed.
    """
    owed = set()
    for message in fink.ALERTS:
        source_id, reliability, sn_like = fink_source(message)
        if reliability >= FINK_CUT and sn_like is not None and sn_like >= 0.5:
            owed.add(source_id)
    for message in lasair.ALERTS:
        source_id, reliability, classification = lasair_source(message)
        if reliability >= LASAIR_CUT and classification in ("SN", "NT"):
            owed.add(source_id)
    return owed


class SimulatedCrash(Exception):
    """The process dying between storing an alert's work and acknowledging it."""


class FakeStream:
    """One broker's partition: a message log and the committed position.

    The position survives the adapter, as a Kafka group's committed offset
    does, so a new adapter on the same stream resumes where acknowledgement
    left off.
    """

    def __init__(
        self, broker: str, messages: list[dict[str, Any] | Delivery | IntakeSkipReport]
    ) -> None:
        """Hold the log.

        Args:
            broker: The configured broker name.
            messages: Recorded messages, or ready-made deliveries and
                skips, in stream order.
        """
        self.broker = broker
        self.messages = messages
        self.committed = 0


class FakeAdapter(BrokerAdapter):
    """A broker adapter over a ``FakeStream`` that records what it is told.

    Like a Kafka consumer, polling advances a session position past what it
    returns whether or not it is acknowledged; only a new adapter starts
    again from the committed position.
    """

    def __init__(
        self,
        stream: FakeStream,
        on_exhausted: Callable[[], None] | None = None,
        on_ack: Callable[[Polled], None] | None = None,
        on_poll: Callable[[], None] | None = None,
        gap_reports: list[StreamGapReport] | None = None,
        received_at: Callable[[], datetime] = lambda: RECEIVED,
        batch: int = 1,
    ) -> None:
        """Attach to the stream at its committed position.

        Args:
            stream: The partition to read.
            on_exhausted: Called on each poll that finds nothing left.
            on_ack: Called with each alert of an acknowledged batch before
                the batch's commit is recorded; whatever it raises stops the
                commit.
            on_poll: Called at the start of each poll.
            gap_reports: Gaps to report on the first ``gaps`` call.
            received_at: When alerts are received.
            batch: Most messages one poll returns.
        """
        self.name = stream.broker
        self.role = ROLES[stream.broker]
        self.stream = stream
        self.position = stream.committed
        self.on_exhausted = on_exhausted
        self.on_ack = on_ack
        self.on_poll = on_poll
        self.received_at = received_at
        self.batch = batch
        self.polls = 0
        self.timeouts: list[float] = []
        self.acked: list[int] = []
        self.commits: list[int] = []
        self.stored_at_ack: list[bool] = []
        self.closed = False
        self._gaps = list(gap_reports or [])

    def poll(self, timeout: float, max_messages: int = 100) -> list[Polled]:
        """Parse the next messages after the session position.

        Args:
            timeout: Recorded; the fake never waits.
            max_messages: Most messages to take.

        Returns:
            The parsed alerts, each with its offset as the receipt.
        """
        self.polls += 1
        self.timeouts.append(timeout)
        if self.on_poll is not None:
            self.on_poll()
        end = min(len(self.stream.messages), self.position + self.batch)
        end = min(end, self.position + max_messages)
        polled = []
        for offset in range(self.position, end):
            message = self.stream.messages[offset]
            if isinstance(message, (Delivery, IntakeSkipReport)):
                polled.append(Polled(outcome=message, receipt=offset))
                continue
            context = ParseContext(
                broker=self.name,
                role=self.role,
                topic=message["topic"],
                published_at=datetime.fromtimestamp(
                    message["kafka_timestamp_ms"] / 1000, tz=UTC
                ),
                received_at=self.received_at(),
            )
            outcome = parse_alert(self.name, message["alert"], context)
            polled.append(Polled(outcome=outcome, receipt=offset))
        self.position = end
        if not polled and self.on_exhausted is not None:
            self.on_exhausted()
        return polled

    def ack(self, batch: Sequence[Polled]) -> None:
        """Commit past a batch, noting whether each alert's result was stored.

        The fake stream is one partition, so a batch is one commit, past its
        last alert.

        Args:
            batch: Consecutive alerts from ``poll``.

        Raises:
            AssertionError: If acknowledged out of stream order.
        """
        expected = list(
            range(self.stream.committed, self.stream.committed + len(batch))
        )
        receipts = [polled.receipt for polled in batch]
        if receipts != expected:
            raise AssertionError(
                f"acknowledged offsets {receipts}, expected {expected}"
            )
        for polled in batch:
            if self.on_ack is not None:
                self.on_ack(polled)
            self.stored_at_ack.append(stored(polled.outcome))
        self.acked.extend(receipts)
        self.stream.committed = receipts[-1] + 1
        self.commits.append(self.stream.committed)

    def gaps(self) -> list[StreamGapReport]:
        """Report the configured gaps once.

        Returns:
            The gaps not yet reported.
        """
        found, self._gaps = self._gaps, []
        return found

    def close(self) -> None:
        """Note the close."""
        self.closed = True


def stored(outcome: Delivery | IntakeSkipReport) -> bool:
    """Whether what an alert caused is in the database.

    Args:
        outcome: A polled delivery or skip.

    Returns:
        For a delivery, whether its detection and this broker's delivery of
        it are stored; for a skip, whether the skip is.
    """
    if isinstance(outcome, IntakeSkipReport):
        return IntakeSkip.objects.filter(
            broker=outcome.broker, raw_identifier=outcome.raw_identifier
        ).exists()
    return Detection.objects.filter(
        dia_source_id=outcome.dia_source_id, deliveries__broker=outcome.broker
    ).exists()


def send_sigterm() -> None:
    """Deliver SIGTERM to this process, as ``docker stop`` does.

    Raises:
        AssertionError: If nothing handles SIGTERM, which would otherwise
            kill the test run.
    """
    if signal.getsignal(signal.SIGTERM) in (signal.SIG_DFL, None):
        raise AssertionError("no SIGTERM handler installed")
    signal.raise_signal(signal.SIGTERM)


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self, now: datetime) -> None:
        """Start the clock.

        Args:
            now: The starting time.
        """
        self.now = now

    def __call__(self) -> datetime:
        """The current time.

        Returns:
            The clock's time.
        """
        return self.now


def intake(silence_minutes: float = 60.0, batch_size: int = 100) -> IntakeSettings:
    """Intake settings for a night from 23:00 to 11:00 UTC.

    Args:
        silence_minutes: The silence period.
        batch_size: Most alerts in one batch.

    Returns:
        The settings.
    """
    return IntakeSettings(
        silence_minutes=silence_minutes,
        night_start_utc_hour=23,
        night_end_utc_hour=11,
        batch_size=batch_size,
    )


def streams() -> dict[str, FakeStream]:
    """A fresh stream per broker, holding its recorded alerts.

    Returns:
        Broker name to stream.
    """
    return {
        "fink": FakeStream("fink", fink.ALERTS),
        "lasair": FakeStream("lasair", lasair.ALERTS),
        "babamul": FakeStream("babamul", babamul.ALERTS),
    }


def owed_times() -> dict[int, datetime]:
    """When each owed detection became owed, checking intake stored no outcome.

    Returns:
        diaSourceId to the owed time of each detection in the owed state.

    Raises:
        AssertionError: If any outcome claim is stored; intake owes, and
            outcomes are left to the forecast workers.
    """
    if OutcomeClaim.objects.exists():
        raise AssertionError("intake stored an outcome claim")
    return dict(
        Detection.objects.filter(state=Detection.State.OWED).values_list(
            "dia_source_id", "owed_at"
        )
    )


#: diaObjectId of the first made-up object; each made-up delivery has its own.
MADE_UP_OBJECT = 515151515100


def made_up_delivery(index: int, broker: str = "lasair", band: str = "r") -> Delivery:
    """A one-point delivery of a made-up object of its own.

    A Lasair delivery scores 0.9 reliability and 2.0 SN-like, above Lasair's
    cut and threshold here, so its detection is owed; a Babamul
    delivery is full-stream and leaves its detection pending. Each is
    published 30 s before it is received.

    Args:
        index: Which made-up object; its detection's ``diaSourceId`` is
            ``(MADE_UP_OBJECT + index) * 100``.
        broker: ``lasair`` or ``babamul``.
        band: The band name as sent.

    Returns:
        The delivery.
    """
    object_id = MADE_UP_OBJECT + index
    qualifying = ROLES[broker] is BrokerRole.QUALIFYING
    return Delivery(
        dia_object_id=object_id,
        detection=Point(
            observed_mjd=61000.25,
            band=band,
            flux=1000.0,
            flux_err=50.0,
            dia_source_id=object_id * 100,
        ),
        previous=(),
        broker=broker,
        role=ROLES[broker],
        reliability=0.9 if qualifying else None,
        sn_like_score=2.0 if qualifying else None,
        published_at=RECEIVED - timedelta(seconds=30),
        received_at=RECEIVED,
        schema_version="test-1",
    )


def lag_count_total() -> int:
    """How many alerts the intake-lag record has counted.

    Returns:
        The sum of every stored count.
    """
    return sum(IntakeLagCount.objects.values_list("count", flat=True))


@mock.patch.dict(os.environ, BROKER_ENV)
class ConsumeAlertsCommandTests(TestCase):
    """The ``consume_alerts`` command against recorded alerts."""

    def run_command(self, adapters: list[FakeAdapter]) -> None:
        """Run the command with these adapters in place of Kafka.

        Args:
            adapters: The adapters the command reads.
        """
        with mock.patch(
            "seldon.management.commands.consume_alerts.build_adapters",
            return_value=adapters,
        ):
            call_command("consume_alerts", poll_timeout=0.01)

    def test_recorded_alerts_are_owed_and_acknowledged_after_commit(
        self,
    ) -> None:
        """Replaying every broker's recorded alerts owes each detection the
        alerts qualify (the Lasair alerts above Lasair's
        cut, the Fink alert above Fink's) and nothing for the rest, and every
        alert is acknowledged, in order, only once its delivery is stored.
        SIGTERM, sent once every stream is read, stops the command cleanly.
        """
        by_broker = streams()
        read: set[str] = set()

        def exhausted(name: str) -> Callable[[], None]:
            def note() -> None:
                read.add(name)
                if read == set(by_broker):
                    send_sigterm()

            return note

        adapters = [
            FakeAdapter(stream, on_exhausted=exhausted(name))
            for name, stream in by_broker.items()
        ]
        previous = signal.getsignal(signal.SIGTERM)

        self.run_command(adapters)

        owed = expected_owed()
        self.assertTrue(owed)
        self.assertEqual(set(owed_times()), owed)
        for adapter in adapters:
            with self.subTest(broker=adapter.name):
                count = len(adapter.stream.messages)
                self.assertEqual(adapter.acked, list(range(count)))
                self.assertEqual(adapter.stored_at_ack, [True] * count)
                self.assertTrue(adapter.closed)
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)

    def test_crash_after_commit_before_ack_then_restart_owes_once(
        self,
    ) -> None:
        """The process dies after the first Lasair alert's detection is
        stored as owed but before its alert is acknowledged. On restart the
        alert is delivered again, from the committed position, and the
        detection keeps the time it first became owed; then it is
        acknowledged."""
        stream = FakeStream("lasair", lasair.ALERTS[:1])
        source_id, _, _ = lasair_source(lasair.ALERTS[0])

        def crash(polled: Polled) -> None:
            raise SimulatedCrash()

        with self.assertRaises(SimulatedCrash):
            self.run_command([FakeAdapter(stream, on_ack=crash)])
        first = owed_times()
        self.assertEqual(set(first), {source_id})
        self.assertEqual(stream.committed, 0)

        restarted = FakeAdapter(stream, on_exhausted=send_sigterm)
        self.run_command([restarted])

        self.assertEqual(restarted.acked, [0])
        self.assertEqual(owed_times(), first)

    def test_sigterm_mid_batch_stops_after_that_batch_is_acknowledged(
        self,
    ) -> None:
        """Three Babamul alerts wait on the stream, two to a poll. SIGTERM
        arrives with the first query of the first batch. That batch of two
        is stored and acknowledged in one commit; the broker is not polled
        again, the third alert is not stored, and the adapter is closed."""
        outcomes = [made_up_delivery(i, "babamul") for i in range(3)]
        armed = {"on": False}

        def arm() -> None:
            armed["on"] = True

        def sigterm_on_first_query(execute, sql, params, many, context):  # noqa: ANN001
            if armed["on"]:
                armed["on"] = False
                send_sigterm()
            return execute(sql, params, many, context)

        adapter = FakeAdapter(FakeStream("babamul", outcomes), on_poll=arm, batch=2)

        with connection.execute_wrapper(sigterm_on_first_query):
            self.run_command([adapter])

        self.assertEqual(adapter.acked, [0, 1])
        self.assertEqual(adapter.commits, [2])
        self.assertEqual(adapter.stored_at_ack, [True, True])
        self.assertEqual(adapter.polls, 1)
        self.assertFalse(stored(outcomes[2]))
        self.assertTrue(adapter.closed)

    def test_command_consumes_without_loading_a_model(self) -> None:
        """Loading a model or forecasting fails if asked for. The command
        still reads the recorded Lasair alerts and owes the detections they
        qualify, so intake never needs a model."""
        stream = FakeStream("lasair", lasair.ALERTS)
        no_model = AssertionError("intake must not reach a model")

        with (
            mock.patch.object(services, "installed_package", side_effect=no_model),
            mock.patch.object(services, "request_products", side_effect=no_model),
        ):
            self.run_command([FakeAdapter(stream, on_exhausted=send_sigterm)])

        self.assertEqual(stream.committed, len(lasair.ALERTS))
        owed = {
            lasair_source(m)[0]
            for m in lasair.ALERTS
            if lasair_source(m)[1] >= LASAIR_CUT and lasair_source(m)[2] in ("SN", "NT")
        }
        self.assertTrue(owed)
        self.assertEqual(set(owed_times()), owed)


class BatchIntakeTests(TestCase):
    """Polled alerts are stored and acknowledged in batches."""

    def test_two_alert_batch_is_one_commit_after_both_are_stored(self) -> None:
        """Two Babamul alerts polled together are one batch: the broker is
        committed once, past the second alert, and only once both alerts'
        deliveries are stored."""
        outcomes = [made_up_delivery(i, "babamul") for i in range(2)]
        both_stored_at_ack: list[bool] = []
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("babamul", outcomes),
            batch=2,
            on_ack=lambda polled: both_stored_at_ack.append(
                all(stored(outcome) for outcome in outcomes)
            ),
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer([adapter], THRESHOLDS, intake(), poll_timeout=0.0)

        consumer.run()

        self.assertEqual(adapter.commits, [2])
        self.assertEqual(adapter.acked, [0, 1])
        self.assertEqual(both_stored_at_ack, [True, True])

    def test_five_alert_batch_commits_once_after_all_five_are_stored(self) -> None:
        """Five Lasair alerts polled together, each owed, are one batch: one
        commit past the fifth, made when all five deliveries are stored and
        their detections owed; each alert is counted once in the lag record."""
        outcomes = [made_up_delivery(i) for i in range(5)]
        all_stored_at_ack: list[bool] = []

        def check(polled: Polled) -> None:
            all_stored_at_ack.append(
                all(stored(outcome) for outcome in outcomes) and len(owed_times()) == 5
            )

        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("lasair", outcomes),
            batch=5,
            on_ack=check,
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer([adapter], THRESHOLDS, intake(), poll_timeout=0.0)

        consumer.run()

        self.assertEqual(adapter.commits, [5])
        self.assertEqual(all_stored_at_ack, [True] * 5)
        self.assertEqual(set(owed_times()), {o.dia_source_id for o in outcomes})
        self.assertEqual(lag_count_total(), 5)

    def test_batch_size_setting_splits_the_polled_alerts(self) -> None:
        """With a batch size of two, five Babamul alerts polled together are
        three batches, committed past the second, fourth and fifth."""
        outcomes = [made_up_delivery(i, "babamul") for i in range(5)]
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("babamul", outcomes),
            batch=5,
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer(
            [adapter], THRESHOLDS, intake(batch_size=2), poll_timeout=0.0
        )

        consumer.run()

        self.assertEqual(adapter.commits, [2, 4, 5])
        self.assertEqual(adapter.acked, list(range(5)))

    def test_outage_at_the_fourth_alert_rolls_back_the_whole_batch(self) -> None:
        """The database goes down as the fourth of five polled Lasair alerts
        is stored, after the first three were stored and owed in the batch's
        transaction, and stays down for the first retry. Nothing of the
        batch is left stored and nothing is acknowledged while it is down;
        once it is back, all five are stored, owed, and acknowledged in one
        commit, with five lag counts."""
        outcomes = [made_up_delivery(i) for i in range(5)]
        fourth = outcomes[3].dia_object_id
        outage = {"armed": True, "on": False}
        sleeps: list[float] = []
        during_outage: list[tuple[int, int, list[int]]] = []

        def fail_queries(execute, sql, params, many, context):  # noqa: ANN001
            if outage["armed"] and not many and fourth in (params or ()):
                outage["armed"] = False
                outage["on"] = True
            # Savepoint statements pass so the transactions roll back.
            if outage["on"] and "SAVEPOINT" not in sql.upper():
                raise OperationalError("database is down")
            return execute(sql, params, many, context)

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            outage["on"] = False
            during_outage.append(
                (
                    Detection.objects.count(),
                    len(owed_times()),
                    list(adapter.acked),
                )
            )
            outage["on"] = len(sleeps) < 2

        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("lasair", outcomes),
            batch=5,
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer(
            [adapter], THRESHOLDS, intake(), poll_timeout=0.0, sleep=sleep
        )
        with (
            connection.execute_wrapper(fail_queries),
            self.assertLogs("seldon", level="WARNING"),
        ):
            consumer.run()

        self.assertFalse(outage["armed"])
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(during_outage, [(0, 0, []), (0, 0, [])])
        self.assertEqual(adapter.commits, [5])
        self.assertEqual(adapter.acked, list(range(5)))
        self.assertEqual(set(owed_times()), {o.dia_source_id for o in outcomes})
        self.assertEqual(lag_count_total(), 5)

    def test_crash_after_the_batch_commits_redelivers_without_duplicates(
        self,
    ) -> None:
        """The process dies after a batch of five Lasair alerts is committed
        but before the broker is acknowledged. On restart all five are
        delivered again from the committed position: no detection's owed
        time changes and no alert gets a second lag count."""
        outcomes = [made_up_delivery(i) for i in range(5)]
        stream = FakeStream("lasair", outcomes)

        def crash(polled: Polled) -> None:
            raise SimulatedCrash()

        crashing = FakeAdapter(stream, batch=5, on_ack=crash)
        with self.assertRaises(SimulatedCrash):
            IntakeConsumer([crashing], THRESHOLDS, intake(), poll_timeout=0.0).run()
        self.assertEqual(stream.committed, 0)
        first = owed_times()
        self.assertEqual(set(first), {o.dia_source_id for o in outcomes})
        self.assertEqual(lag_count_total(), 5)

        restarted: IntakeConsumer
        adapter = FakeAdapter(stream, batch=5, on_exhausted=lambda: restarted.stop())
        restarted = IntakeConsumer([adapter], THRESHOLDS, intake(), poll_timeout=0.0)
        restarted.run()

        self.assertEqual(adapter.acked, list(range(5)))
        self.assertEqual(adapter.commits, [5])
        self.assertEqual(owed_times(), first)
        self.assertEqual(lag_count_total(), 5)

    def test_redelivered_skips_are_stored_and_counted_once(self) -> None:
        """A batch holding an adapter-reported skip and a delivery the
        database refuses is stored, then the process dies before the broker
        is acknowledged. On redelivery neither skip is stored again and no
        alert is counted twice in the lag record."""
        outcomes: list[Delivery | IntakeSkipReport] = [
            made_up_delivery(0, "babamul"),
            IntakeSkipReport(
                broker="babamul",
                reason="missing field",
                occurred_at=RECEIVED,
                raw_identifier="babamul.topic[0]@1",
                published_at=RECEIVED - timedelta(seconds=30),
            ),
            made_up_delivery(2, "babamul", band="verylongband"),
        ]
        stream = FakeStream("babamul", outcomes)

        def crash(polled: Polled) -> None:
            raise SimulatedCrash()

        # The Babamul delivery stays pending, and each start sweeps pending
        # detections held seven days. The consumers' clock is the alerts' own
        # time, so the sweep keeps it whatever day the test runs.
        clock = FakeClock(RECEIVED)
        crashing = FakeAdapter(stream, batch=3, on_ack=crash)
        with self.assertLogs("seldon", level="WARNING"):
            with self.assertRaises(SimulatedCrash):
                IntakeConsumer(
                    [crashing], THRESHOLDS, intake(), poll_timeout=0.0, clock=clock
                ).run()
        self.assertEqual(IntakeSkip.objects.count(), 2)
        self.assertEqual(lag_count_total(), 3)
        stored = list(StoredDelivery.objects.values_list("pk", flat=True))
        self.assertEqual(len(stored), 1)

        restarted: IntakeConsumer
        adapter = FakeAdapter(stream, batch=3, on_exhausted=lambda: restarted.stop())
        restarted = IntakeConsumer(
            [adapter], THRESHOLDS, intake(), poll_timeout=0.0, clock=clock
        )
        restarted.run()

        self.assertEqual(adapter.commits, [3])
        self.assertEqual(IntakeSkip.objects.count(), 2)
        self.assertEqual(
            list(StoredDelivery.objects.values_list("pk", flat=True)),
            stored,
            "the delivery stored before the crash must be the one kept; one "
            "lost in between is stored and counted again",
        )
        self.assertEqual(lag_count_total(), 3)

    def test_unstorable_value_in_the_third_alert_is_a_skip_inside_the_batch(
        self,
    ) -> None:
        """The third of five Babamul alerts in a batch names a band longer
        than the database stores. It becomes an acknowledged intake skip;
        alerts one, two, four and five are stored, and all five are
        acknowledged in one commit."""
        outcomes = [
            made_up_delivery(i, "babamul", band="verylongband" if i == 2 else "r")
            for i in range(5)
        ]
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("babamul", outcomes),
            batch=5,
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer([adapter], THRESHOLDS, intake(), poll_timeout=0.0)

        with self.assertLogs("seldon", level="WARNING"):
            consumer.run()

        self.assertEqual(adapter.commits, [5])
        self.assertEqual(adapter.acked, list(range(5)))
        self.assertEqual([stored(o) for o in outcomes], [True, True, False, True, True])
        skip = IntakeSkip.objects.get()
        self.assertEqual(
            (skip.broker, skip.reason, skip.raw_identifier),
            ("babamul", "unstorable_value", str(outcomes[2].dia_source_id)),
        )
        self.assertEqual(lag_count_total(), 5)


class PollSchedulingTests(TestCase):
    """Brokers are polled without waiting; the loop waits only when idle."""

    def test_quiet_brokers_never_hold_up_a_busy_one(self) -> None:
        """Fink and Lasair are empty and Babamul holds 300 alerts. Every
        poll of every broker is made with a zero timeout, Babamul's alerts
        are taken in three batches of 100, and the loop waits for the poll
        timeout only once, after the cycle that found nothing anywhere."""
        outcomes = [made_up_delivery(i, "babamul") for i in range(300)]
        busy = FakeAdapter(FakeStream("babamul", outcomes), batch=100)
        quiet = [FakeAdapter(FakeStream(name, [])) for name in ("fink", "lasair")]
        consumer: IntakeConsumer
        sleeps: list[tuple[float, int]] = []

        def stop_on_second_empty_poll() -> None:
            if busy.polls == 5:
                consumer.stop()

        busy.on_exhausted = stop_on_second_empty_poll
        consumer = IntakeConsumer(
            [*quiet, busy],
            THRESHOLDS,
            intake(),
            poll_timeout=0.5,
            sleep=lambda seconds: sleeps.append((seconds, len(busy.acked))),
        )

        consumer.run()

        for adapter in (*quiet, busy):
            with self.subTest(broker=adapter.name):
                self.assertEqual(adapter.polls, 5)
                self.assertEqual(adapter.timeouts, [0.0] * 5)
        self.assertEqual(busy.commits, [100, 200, 300])
        self.assertEqual(sleeps, [(0.5, 300)])

    def test_idle_cycle_waits_once_for_the_poll_timeout(self) -> None:
        """Every broker is empty. After each cycle the loop waits once for
        the 0.5 s poll timeout; the cycle in which it is stopped is not
        followed by a wait."""
        adapters = [
            FakeAdapter(FakeStream(name, [])) for name in ("fink", "lasair", "babamul")
        ]
        consumer: IntakeConsumer
        sleeps: list[float] = []
        adapters[-1].on_exhausted = lambda: (
            consumer.stop() if adapters[-1].polls == 3 else None
        )
        consumer = IntakeConsumer(
            adapters, THRESHOLDS, intake(), poll_timeout=0.5, sleep=sleeps.append
        )

        consumer.run()

        self.assertEqual(sleeps, [0.5, 0.5])
        for adapter in adapters:
            self.assertEqual(adapter.timeouts, [0.0] * 3)


class IntakeConsumerTests(TestCase):
    """The consumer loop with an injected clock, sleep, and database outage."""

    def test_database_outage_leaves_deliveries_unacknowledged_until_recovery(
        self,
    ) -> None:
        """The database goes down as the first Lasair alert is polled and
        stays down for three attempts at it. The consumer backs off longer
        each time, acknowledges nothing, and polls nothing new; once the
        database is back, both alerts are stored, their detections owed, and
        acknowledged in order."""
        outage = {"on": False}
        sleeps: list[float] = []
        stream = FakeStream("lasair", lasair.ALERTS[:2])
        consumer: IntakeConsumer

        def acked_during_outage(polled: Polled) -> None:
            if outage["on"]:
                raise AssertionError("acknowledged during the outage")

        def first_poll_starts_outage() -> None:
            if adapter.polls == 1:
                outage["on"] = True

        adapter = FakeAdapter(
            stream,
            on_ack=acked_during_outage,
            on_poll=first_poll_starts_outage,
            on_exhausted=lambda: consumer.stop(),
        )

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            self.assertEqual(adapter.acked, [])
            self.assertEqual(adapter.polls, 1)
            if len(sleeps) == 3:
                outage["on"] = False

        def fail_queries(execute, sql, params, many, context):  # noqa: ANN001
            # Savepoint statements pass so the test's own transaction
            # survives; everything the engine asks of the database fails.
            if outage["on"] and "SAVEPOINT" not in sql.upper():
                raise OperationalError("database is down")
            return execute(sql, params, many, context)

        consumer = IntakeConsumer(
            [adapter], THRESHOLDS, intake(), poll_timeout=0.0, sleep=sleep
        )
        with (
            connection.execute_wrapper(fail_queries),
            self.assertLogs("seldon", level="WARNING"),
        ):
            consumer.run()

        self.assertEqual(len(sleeps), 3)
        self.assertEqual(sleeps, sorted(sleeps))
        self.assertGreater(sleeps[-1], sleeps[0])
        self.assertEqual(adapter.acked, [0, 1])
        owed = {lasair_source(m)[0] for m in lasair.ALERTS[:2]}
        self.assertEqual(set(owed_times()), owed)

    def test_intake_skip_is_recorded_then_acknowledged(self) -> None:
        """A Lasair alert without its Sherlock class cannot be parsed: the
        skip is stored with the broker's name and then acknowledged."""
        broken = copy.deepcopy(lasair.ALERTS[0])
        del broken["alert"]["classification"]
        stream = FakeStream("lasair", [broken])
        consumer: IntakeConsumer
        adapter = FakeAdapter(stream, on_exhausted=lambda: consumer.stop())
        consumer = IntakeConsumer([adapter], THRESHOLDS, intake(), poll_timeout=0.0)

        with self.assertLogs("seldon", level="WARNING"):
            consumer.run()

        self.assertEqual(adapter.acked, [0])
        self.assertEqual(adapter.stored_at_ack, [True])
        skip = IntakeSkip.objects.get()
        self.assertEqual(skip.broker, "lasair")
        self.assertIn("classification", skip.reason)
        self.assertFalse(Detection.objects.exists())

    def test_reported_gaps_are_stored(self) -> None:
        """A confirmed gap the adapter reports is stored as a stream gap
        with its broker, bounds, and kind."""
        started = datetime(2026, 11, 12, 23, 0, tzinfo=UTC)
        ended = datetime(2026, 11, 13, 2, 30, tzinfo=UTC)
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("babamul", []),
            on_exhausted=lambda: consumer.stop(),
            gap_reports=[StreamGapReport("babamul", started, ended, GapKind.CONFIRMED)],
        )
        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=FakeClock(datetime(2026, 11, 13, 12, 0, tzinfo=UTC)),
        )

        consumer.run()

        gap = StreamGap.objects.get()
        self.assertEqual(
            (gap.broker, gap.started_at, gap.ended_at, gap.kind),
            ("babamul", started, ended, StreamGap.Kind.CONFIRMED),
        )

    def silent_run(self, start: datetime, polls: int, step: timedelta) -> None:
        """Run a consumer whose only broker delivers nothing.

        Args:
            start: When the consumer starts.
            polls: How many polls to make before stopping.
            step: How far the clock moves on each poll.
        """
        clock = FakeClock(start)
        consumer: IntakeConsumer

        def tick() -> None:
            clock.now += step
            if adapter.polls >= polls:
                consumer.stop()

        adapter = FakeAdapter(FakeStream("fink", []), on_exhausted=tick)
        consumer = IntakeConsumer(
            [adapter], THRESHOLDS, intake(), poll_timeout=0.0, clock=clock
        )
        consumer.run()

    def scheduled_run(
        self,
        start: datetime,
        end: datetime,
        delivering: dict[str, list[tuple[datetime, datetime]]],
        moves: list[timedelta] | None = None,
    ) -> None:
        """Run a consumer over brokers that another instance commits on a schedule.

        This consumer's own streams are empty: another consumer instance
        holds the partitions, as when several share a broker, and its commits
        are what the silence check reads. Every broker last committed a day
        before ``start``. The clock moves ten minutes on each cycle, and a
        broker delivering at the new time gets a commit then, before the
        cycle's silence check.

        Args:
            start: When the consumer starts.
            end: The clock time after which it stops.
            delivering: Each broker read, with the spans in which it delivers.
            moves: How far the clock moves on each cycle, in order; ten
                minutes each when omitted.
        """
        clock = FakeClock(start)
        consumer: IntakeConsumer
        for broker in delivering:
            ConsumerLastCommit.record(broker, "host-b-1", start - timedelta(days=1))

        steps = iter(moves) if moves is not None else None

        def tick() -> None:
            clock.now += timedelta(minutes=10) if steps is None else next(steps)
            for broker, spans in delivering.items():
                if any(begin <= clock.now <= until for begin, until in spans):
                    ConsumerLastCommit.record(broker, "host-b-1", clock.now)
            if clock.now >= end:
                consumer.stop()

        adapters = [FakeAdapter(FakeStream(broker, [])) for broker in delivering]
        adapters[-1].on_exhausted = tick
        consumer = IntakeConsumer(
            adapters, THRESHOLDS, intake(), poll_timeout=0.0, clock=clock
        )
        consumer.run()

    def test_silence_while_no_broker_delivers_records_no_gap(self) -> None:
        """Neither Fink nor Babamul delivers all night, as when Rubin is not
        sending: every broker quiet at once is not a broker's gap, so none
        is recorded."""
        self.scheduled_run(
            datetime(2026, 11, 12, 23, 0, tzinfo=UTC),
            datetime(2026, 11, 13, 11, 0, tzinfo=UTC),
            {"fink": [], "babamul": []},
        )

        self.assertFalse(StreamGap.objects.exists())

    def test_broker_silent_while_another_delivers_records_one_gap(self) -> None:
        """Babamul delivers from 07:00 to 09:00 UTC and Fink never does. Fink's
        silence counts from 07:00, when Babamul began, not from the
        consumer's 06:00 start: one suspected gap is recorded from 07:00 to
        08:10, the first check more than 60 minutes later, and no second
        one for the rest of the stretch."""
        with self.assertLogs("seldon", level="WARNING"):
            self.scheduled_run(
                datetime(2026, 11, 13, 6, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 10, 0, tzinfo=UTC),
                {
                    "fink": [],
                    "babamul": [
                        (
                            datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                            datetime(2026, 11, 13, 9, 0, tzinfo=UTC),
                        )
                    ],
                },
            )

        gap = StreamGap.objects.get()
        self.assertEqual(
            (gap.broker, gap.started_at, gap.ended_at, gap.kind),
            (
                "fink",
                datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 8, 10, tzinfo=UTC),
                StreamGap.Kind.SUSPECTED,
            ),
        )

    def test_broker_starting_after_another_records_no_gap(self) -> None:
        """Babamul starts delivering at 07:00 UTC and Fink at 07:40, inside
        the 60-minute period: the first broker to wake does not make the
        later one a gap, although Fink had been quiet since the consumer
        started at 06:00."""
        self.scheduled_run(
            datetime(2026, 11, 13, 6, 0, tzinfo=UTC),
            datetime(2026, 11, 13, 10, 0, tzinfo=UTC),
            {
                "fink": [
                    (
                        datetime(2026, 11, 13, 7, 40, tzinfo=UTC),
                        datetime(2026, 11, 13, 9, 0, tzinfo=UTC),
                    )
                ],
                "babamul": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 9, 0, tzinfo=UTC),
                    )
                ],
            },
        )

        self.assertFalse(StreamGap.objects.exists())

    def test_broker_quiet_after_the_others_stop_records_no_gap(self) -> None:
        """Fink stops at 07:50 UTC and Babamul at 08:30, when Rubin's night
        ends. Fink is quiet for more than 60 minutes by 09:00, but no other
        broker is still delivering then, so no gap is recorded."""
        self.scheduled_run(
            datetime(2026, 11, 13, 6, 50, tzinfo=UTC),
            datetime(2026, 11, 13, 11, 0, tzinfo=UTC),
            {
                "fink": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 7, 50, tzinfo=UTC),
                    )
                ],
                "babamul": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 8, 30, tzinfo=UTC),
                    )
                ],
            },
        )

        self.assertFalse(StreamGap.objects.exists())

    def test_sparse_deliveries_keep_a_dead_brokers_silence_running(self) -> None:
        """Fink delivers every 20 minutes from 07:00 to 10:00 UTC and is quiet
        in between for longer than the 10-minute delivering window; Babamul
        never delivers. Babamul's silence counts at each check where Fink has
        just delivered and is not restarted by Fink's lulls: it passes 60
        minutes at 09:20, and one gap is recorded from 07:00 to then."""
        fink_commits = [
            (datetime(2026, 11, 13, 7, 0, tzinfo=UTC) + timedelta(minutes=20 * n),) * 2
            for n in range(10)
        ]
        with self.assertLogs("seldon", level="WARNING"):
            self.scheduled_run(
                datetime(2026, 11, 13, 6, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 10, 30, tzinfo=UTC),
                {"babamul": [], "fink": fink_commits},
            )

        gap = StreamGap.objects.get()
        self.assertEqual(
            (gap.broker, gap.started_at, gap.ended_at),
            (
                "babamul",
                datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 9, 20, tzinfo=UTC),
            ),
        )

    def test_lulls_longer_than_the_silence_period_do_not_restart_it(self) -> None:
        """Fink delivers in 20-minute bursts with 70-minute lulls between,
        longer than the 60-minute silence period, as Rubin's roughly hourly
        visits do; Babamul never delivers. Babamul's silence keeps adding up
        across the bursts: one gap is recorded from 07:00, when Fink first
        delivered, to 10:10, the check at which it passes 60 minutes."""
        bursts = [
            (
                datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 7, 20, tzinfo=UTC),
            ),
            (
                datetime(2026, 11, 13, 8, 30, tzinfo=UTC),
                datetime(2026, 11, 13, 8, 50, tzinfo=UTC),
            ),
            (
                datetime(2026, 11, 13, 10, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 10, 20, tzinfo=UTC),
            ),
        ]
        with self.assertLogs("seldon", level="WARNING"):
            self.scheduled_run(
                datetime(2026, 11, 13, 6, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 10, 30, tzinfo=UTC),
                {"babamul": [], "fink": bursts},
            )

        gap = StreamGap.objects.get()
        self.assertEqual(
            (gap.broker, gap.started_at, gap.ended_at),
            (
                "babamul",
                datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                datetime(2026, 11, 13, 10, 10, tzinfo=UTC),
            ),
        )

    def test_late_broker_after_a_pause_records_no_gap(self) -> None:
        """Both brokers deliver from 07:00 to 07:30 UTC, then Rubin pauses
        for 50 minutes. Babamul resumes at 08:20 and Fink at 08:50. Fink's
        last commit is 80 minutes old by then, but the pause, when no broker
        delivered, does not count as Fink's silence: no gap is recorded."""
        self.scheduled_run(
            datetime(2026, 11, 13, 6, 0, tzinfo=UTC),
            datetime(2026, 11, 13, 10, 0, tzinfo=UTC),
            {
                "fink": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 7, 30, tzinfo=UTC),
                    ),
                    (
                        datetime(2026, 11, 13, 8, 50, tzinfo=UTC),
                        datetime(2026, 11, 13, 10, 0, tzinfo=UTC),
                    ),
                ],
                "babamul": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 7, 30, tzinfo=UTC),
                    ),
                    (
                        datetime(2026, 11, 13, 8, 20, tzinfo=UTC),
                        datetime(2026, 11, 13, 10, 0, tzinfo=UTC),
                    ),
                ],
            },
        )

        self.assertFalse(StreamGap.objects.exists())

    def test_a_long_wait_between_checks_adds_at_most_the_window(self) -> None:
        """Babamul delivers at 07:00 UTC, then the consumer makes no check for
        two hours (a database outage or a stalled batch) and Babamul commits
        its backlog at 09:00. Fink never delivers. The two hours between
        checks add at most the 10-minute delivering window to Fink's
        silence, so no gap is recorded."""
        self.scheduled_run(
            datetime(2026, 11, 13, 6, 50, tzinfo=UTC),
            datetime(2026, 11, 13, 9, 10, tzinfo=UTC),
            {
                "fink": [],
                "babamul": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                    ),
                    (
                        datetime(2026, 11, 13, 9, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 9, 10, tzinfo=UTC),
                    ),
                ],
            },
            moves=[
                timedelta(minutes=10),
                timedelta(hours=2),
                timedelta(minutes=10),
            ],
        )

        self.assertFalse(StreamGap.objects.exists())

    def test_late_broker_on_a_second_night_records_no_gap(self) -> None:
        """Both brokers deliver on the first night, then nothing all day. On
        the second night Babamul starts at 23:00 UTC and Fink at 23:40,
        inside the 60-minute period: the quiet day does not count as Fink's
        silence, so the late Fink is not a gap."""
        self.scheduled_run(
            datetime(2026, 11, 13, 6, 0, tzinfo=UTC),
            datetime(2026, 11, 14, 1, 0, tzinfo=UTC),
            {
                "fink": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 8, 0, tzinfo=UTC),
                    ),
                    (
                        datetime(2026, 11, 13, 23, 40, tzinfo=UTC),
                        datetime(2026, 11, 14, 1, 0, tzinfo=UTC),
                    ),
                ],
                "babamul": [
                    (
                        datetime(2026, 11, 13, 7, 0, tzinfo=UTC),
                        datetime(2026, 11, 13, 8, 0, tzinfo=UTC),
                    ),
                    (
                        datetime(2026, 11, 13, 23, 0, tzinfo=UTC),
                        datetime(2026, 11, 14, 1, 0, tzinfo=UTC),
                    ),
                ],
            },
        )

        self.assertFalse(StreamGap.objects.exists())

    def idle_run(self, start: datetime, polls: int, step: timedelta) -> None:
        """Run a consumer named ``host-a-1`` whose only broker sends nothing.

        Args:
            start: When the consumer starts.
            polls: How many polls to make before stopping.
            step: How far the clock moves on each poll.
        """
        clock = FakeClock(start)
        consumer: IntakeConsumer

        def tick() -> None:
            clock.now += step
            if adapter.polls >= polls:
                consumer.stop()

        adapter = FakeAdapter(FakeStream("fink", []), on_exhausted=tick)
        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=clock,
            instance="host-a-1",
        )
        consumer.run()

    def test_idle_consumer_keeps_its_heartbeat_current(self) -> None:
        """With nothing to read, the consumer still records a heartbeat at
        the end of each completed cycle once its minute has passed: three
        cycles, each moving the clock ten minutes, leave the third cycle's
        end, 12:30."""
        start = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)

        self.idle_run(start, polls=3, step=timedelta(minutes=10))

        self.assertEqual(
            ConsumerHeartbeat.objects.get(instance="host-a-1").beat_at,
            start + timedelta(minutes=30),
        )

    def test_heartbeat_waits_for_its_interval(self) -> None:
        """Cycles ten seconds apart write the heartbeat once a minute, not
        every cycle: after three, it still holds the first cycle's end,
        12:00:10."""
        start = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)

        self.idle_run(start, polls=3, step=timedelta(seconds=10))

        self.assertEqual(
            ConsumerHeartbeat.objects.get(instance="host-a-1").beat_at,
            start + timedelta(seconds=10),
        )

    def test_heartbeat_ages_while_every_batch_fails(self) -> None:
        """A Lasair alert whose batch fails on every attempt stalls intake:
        each cycle backs off without acknowledging it. The consumer never
        records a heartbeat, so its age shows the stall instead of a
        consumer that looks alive."""
        clock = FakeClock(datetime(2026, 11, 13, 12, 0, tzinfo=UTC))
        sleeps: list[float] = []
        consumer: IntakeConsumer

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock.now += timedelta(minutes=2)
            if len(sleeps) >= 5:
                consumer.stop()

        adapter = FakeAdapter(FakeStream("lasair", lasair.ALERTS[:1]))
        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=clock,
            sleep=sleep,
            instance="host-a-1",
        )
        with (
            mock.patch(
                "seldon.management.commands.consume_alerts.process_batch",
                return_value=mock.Mock(acknowledge=False),
            ),
            self.assertLogs("seldon", level="WARNING"),
        ):
            consumer.run()

        self.assertEqual(adapter.acked, [])
        self.assertFalse(ConsumerHeartbeat.objects.exists())

    def test_broker_never_committed_gets_a_baseline_at_start(self) -> None:
        """No consumer has ever committed from Fink. Starting the consumer
        records its start as Fink's last-commit time, so the broker-silence
        gauge has a series for Fink before its first commit, and the alert
        on it can fire if Fink never delivers."""
        start = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)

        self.silent_run(start, polls=1, step=timedelta(minutes=10))

        self.assertEqual(ConsumerLastCommit.latest(["fink"]), {"fink": start})

    def test_baseline_leaves_an_earlier_commit_alone(self) -> None:
        """Another instance committed from Fink yesterday. Starting the
        consumer adds no baseline: Fink's silence still counts from that
        commit."""
        earlier = datetime(2026, 11, 12, 6, 0, tzinfo=UTC)
        ConsumerLastCommit.record("fink", "host-a-1", earlier)

        self.silent_run(
            datetime(2026, 11, 13, 12, 0, tzinfo=UTC),
            polls=1,
            step=timedelta(minutes=10),
        )

        self.assertEqual(ConsumerLastCommit.objects.count(), 1)
        self.assertEqual(ConsumerLastCommit.latest(["fink"]), {"fink": earlier})

    def test_baseline_is_retried_after_a_database_error(self) -> None:
        """The database is down when the consumer starts. It backs off once
        without polling, and records Fink's baseline once the database is
        back."""
        start = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
        outage = {"on": True}
        sleeps: list[float] = []
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("fink", []), on_exhausted=lambda: consumer.stop()
        )

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            self.assertEqual(adapter.polls, 0)
            outage["on"] = False

        def fail_queries(execute, sql, params, many, context):  # noqa: ANN001
            if outage["on"] and "SAVEPOINT" not in sql.upper():
                raise OperationalError("database is down")
            return execute(sql, params, many, context)

        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=FakeClock(start),
            sleep=sleep,
        )
        with (
            connection.execute_wrapper(fail_queries),
            self.assertLogs("seldon", level="WARNING"),
        ):
            consumer.run()

        self.assertEqual(len(sleeps), 1)
        self.assertEqual(ConsumerLastCommit.latest(["fink"]), {"fink": start})

    @staticmethod
    def fail_once(statement: str) -> Callable[..., Any]:
        """Fail the first query that starts with ``statement``, once.

        Args:
            statement: The start of the SQL to fail, such as
                ``'INSERT INTO "seldon_streamgap"'``.

        Returns:
            A query wrapper for ``connection.execute_wrapper``.
        """
        armed = {"on": True}

        def wrapper(execute, sql, params, many, context):  # noqa: ANN001
            if armed["on"] and sql.upper().startswith(statement.upper()):
                armed["on"] = False
                raise OperationalError("database is down")
            return execute(sql, params, many, context)

        return wrapper

    def run_with_failure(
        self, statement: str, adapter: FakeAdapter
    ) -> tuple[IntakeConsumer, list[float]]:
        """Run a consumer whose first matching write fails, then the rest work.

        A write that breaks the surrounding transaction makes every later
        query fail, so the consumer backs off on every cycle; the run is
        stopped after a few backoffs so such a failure ends the test instead
        of hanging it.

        Args:
            statement: The start of the SQL to fail once.
            adapter: The only broker.

        Returns:
            The consumer and the outage backoffs it slept; idle waits of the
            zero poll timeout are not counted.
        """
        sleeps: list[float] = []
        consumer: IntakeConsumer

        def sleep(seconds: float) -> None:
            if seconds:
                sleeps.append(seconds)
            if len(sleeps) > 3:
                consumer.stop()

        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=FakeClock(datetime(2026, 11, 13, 12, 0, tzinfo=UTC)),
            sleep=sleep,
        )
        empty_polls: list[None] = []

        def stop_after_one_retry_cycle() -> None:
            empty_polls.append(None)
            if len(empty_polls) > 1:
                consumer.stop()

        adapter.on_exhausted = stop_after_one_retry_cycle
        with (
            connection.execute_wrapper(self.fail_once(statement)),
            self.assertLogs("seldon", level="WARNING"),
        ):
            consumer.run()
        return consumer, sleeps

    def test_baseline_insert_failure_leaves_the_connection_usable(self) -> None:
        """The baseline's INSERT fails once, inside ``bulk_create``'s
        savepoint-less block. The consumer backs off once and records the
        baseline on the next cycle, instead of failing every later query."""
        _, sleeps = self.run_with_failure(
            'INSERT INTO "seldon_consumerlastcommit"',
            FakeAdapter(FakeStream("fink", [])),
        )

        self.assertEqual(len(sleeps), 1)
        self.assertEqual(
            ConsumerLastCommit.latest(["fink"]),
            {"fink": datetime(2026, 11, 13, 12, 0, tzinfo=UTC)},
        )

    def test_gap_insert_failure_leaves_the_connection_usable(self) -> None:
        """Storing a reported gap fails once. The consumer backs off once
        and stores the gap on the next cycle, instead of failing every later
        query."""
        started = datetime(2026, 11, 12, 23, 0, tzinfo=UTC)
        ended = datetime(2026, 11, 13, 2, 30, tzinfo=UTC)
        adapter = FakeAdapter(
            FakeStream("babamul", []),
            gap_reports=[StreamGapReport("babamul", started, ended, GapKind.CONFIRMED)],
        )

        _, sleeps = self.run_with_failure('INSERT INTO "seldon_streamgap"', adapter)

        self.assertEqual(len(sleeps), 1)
        self.assertEqual(
            list(StreamGap.objects.values_list("started_at", "ended_at")),
            [(started, ended)],
        )

    def test_comparison_state_failure_leaves_the_connection_usable(self) -> None:
        """Saving the comparison's state at the end of a refresh fails once.
        The refresh error is logged and the cycle goes on: the heartbeat is
        recorded and nothing backs off."""
        _, sleeps = self.run_with_failure(
            'UPDATE "seldon_comparisonstate"', FakeAdapter(FakeStream("fink", []))
        )

        self.assertEqual(sleeps, [])
        self.assertTrue(ConsumerHeartbeat.objects.exists())

    def test_pending_detection_past_seven_days_is_swept(self) -> None:
        """Babamul's recorded alerts leave their detections pending. A
        consumer started more than seven days after they were received
        sweeps them at start: their objects never qualified, so they are
        discarded."""
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream("babamul", babamul.ALERTS),
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=FakeClock(RECEIVED),
        )
        consumer.run()
        self.assertEqual(
            Detection.objects.filter(state=Detection.State.PENDING).count(),
            len(babamul.ALERTS),
        )

        later: IntakeConsumer
        idle = FakeAdapter(FakeStream("babamul", []), on_exhausted=lambda: later.stop())
        later = IntakeConsumer(
            [idle],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=FakeClock(RECEIVED + timedelta(days=7, hours=1)),
        )
        later.run()

        self.assertFalse(Detection.objects.exists())


class PendingSweepSliceTests(TestCase):
    """A large sweep is done in slices, with the brokers polled in between.

    Four made-up Babamul deliveries, each of its own object, are stored and a
    consumer is started eight days later, so its sweep has four objects. A
    zero time cap makes each slice handle exactly one of them.
    """

    SWEEP = "seldon.management.commands.consume_alerts.sweep_pending"

    def setUp(self) -> None:
        """Store the expired pending detections."""
        self.objects = 4
        consumer: IntakeConsumer
        adapter = FakeAdapter(
            FakeStream(
                "babamul", [made_up_delivery(n, "babamul") for n in range(self.objects)]
            ),
            on_exhausted=lambda: consumer.stop(),
        )
        consumer = IntakeConsumer(
            [adapter], THRESHOLDS, intake(), poll_timeout=0.0, clock=FakeClock(RECEIVED)
        )
        consumer.run()
        self.assertEqual(Detection.objects.count(), self.objects)

    def left_at_each_poll(
        self,
        polls: int,
        pause: float,
        poll_seconds: float,
        clock_step: timedelta = timedelta(0),
    ) -> tuple[list[int], list[float]]:
        """Run a consumer over the expired detections and a quiet broker.

        The wall clock moves less than an hour in all, so the hourly sweep is
        never due again.

        Args:
            polls: How many polls to make before stopping.
            pause: The least seconds between slices.
            poll_seconds: How long each poll takes on the slices' clock.
            clock_step: How far the wall clock moves on each poll.

        Returns:
            How many detections were left at each poll, and the outage
            backoffs slept.
        """
        left: list[int] = []
        sleeps: list[float] = []
        elapsed = [0.0]
        clock = FakeClock(RECEIVED + timedelta(days=8))
        consumer: IntakeConsumer

        def on_poll() -> None:
            left.append(Detection.objects.count())
            elapsed[0] += poll_seconds
            clock.now += clock_step
            if len(left) >= polls:
                consumer.stop()

        def sleep(seconds: float) -> None:
            if seconds:
                sleeps.append(seconds)
            if len(sleeps) > 3:
                consumer.stop()

        consumer = IntakeConsumer(
            [FakeAdapter(FakeStream("babamul", []), on_poll=on_poll)],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            sweep_time_cap=timedelta(0),
            sweep_pause=timedelta(seconds=pause),
            clock=clock,
            monotonic=lambda: elapsed[0],
            sleep=sleep,
        )
        consumer.run()
        return left, sleeps

    def test_brokers_are_polled_between_slices_until_the_sweep_is_done(self) -> None:
        """One object goes before each poll until none is left, without
        waiting for the next hourly sweep."""
        left, sleeps = self.left_at_each_poll(self.objects, pause=0, poll_seconds=0)

        self.assertEqual(left, list(range(self.objects))[::-1])
        self.assertEqual(sleeps, [])

    def test_next_slice_waits_for_the_pause(self) -> None:
        """With 10 s between slices and polls 5 s long, every second cycle
        only reads the brokers."""
        n = self.objects
        left, _ = self.left_at_each_poll(4, pause=10, poll_seconds=5)

        self.assertEqual(left, [n - 1, n - 1, n - 2, n - 2])

    def test_detection_expiring_during_the_sweep_waits_for_the_next(self) -> None:
        """The last object has a second detection that expires ten minutes
        after the sweep starts. Its slice runs fifteen minutes in and
        discards only the first, as a sweep done in one go would."""
        first = made_up_delivery(self.objects - 1, "babamul")
        later = dataclasses.replace(
            first,
            detection=dataclasses.replace(
                first.detection,
                observed_mjd=first.detection.observed_mjd + 1,
                dia_source_id=first.detection.dia_source_id + 1,
            ),
            received_at=RECEIVED + timedelta(days=1, minutes=10),
        )
        process_delivery(later, THRESHOLDS)

        left, _ = self.left_at_each_poll(
            4, pause=0, poll_seconds=0, clock_step=timedelta(minutes=5)
        )

        self.assertEqual(left, [4, 3, 2, 1])
        self.assertEqual(
            Detection.objects.get().dia_source_id, later.detection.dia_source_id
        )

    def test_failed_slice_keeps_the_earlier_ones_and_is_retried(self) -> None:
        """The second slice deletes its object and then hits a database
        error: its deletion is undone, the first slice's is not, and after
        one backoff the sweep goes on where it stopped."""
        n = self.objects
        results: list[int] = []

        def failing_second(*args: Any) -> Any:
            result = sweep_pending(*args)
            results.append(Detection.objects.count())
            if len(results) == 2:
                raise OperationalError("connection lost")
            return result

        with (
            mock.patch(self.SWEEP, failing_second),
            self.assertLogs("seldon.consumer", "ERROR"),
        ):
            left, sleeps = self.left_at_each_poll(3, pause=0, poll_seconds=0)

        self.assertEqual(results, [n - 1, n - 2, n - 2, n - 3])
        self.assertEqual(left, [n - 1, n - 2, n - 3])
        self.assertEqual(sleeps, [1.0])


class ComparisonRefreshScheduleTests(TestCase):
    """When the consumer refreshes the stored forecast comparison."""

    REFRESH = "seldon.management.commands.consume_alerts.refresh_comparison"

    def run_idle(
        self, polls: int, step: timedelta, **options: Any
    ) -> tuple[FakeClock, list[float]]:
        """Run a consumer whose only broker delivers nothing.

        Args:
            polls: How many polls to make before stopping.
            step: How far the clock moves on each poll.
            **options: Further ``IntakeConsumer`` options.

        Returns:
            The clock and every wait the consumer made.
        """
        clock = FakeClock(datetime(2026, 11, 13, 12, 0, tzinfo=UTC))
        sleeps: list[float] = []
        consumer: IntakeConsumer

        def tick() -> None:
            clock.now += step
            if adapter.polls >= polls:
                consumer.stop()

        adapter = FakeAdapter(FakeStream("fink", []), on_exhausted=tick)
        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            clock=clock,
            sleep=sleeps.append,
            **options,
        )
        consumer.run()
        return clock, sleeps

    def test_refresh_runs_at_start_then_every_interval(self) -> None:
        """With the clock moving a minute per cycle and a two-minute
        interval, the comparison is refreshed at the start and then every
        second cycle, each time with the time cap."""
        with mock.patch(self.REFRESH) as refresh:
            self.run_idle(
                5,
                timedelta(minutes=1),
                refresh_interval=timedelta(minutes=2),
                refresh_time_cap=timedelta(seconds=7),
            )

        start = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
        self.assertEqual(
            refresh.call_args_list,
            [
                mock.call(start + timedelta(minutes=n), timedelta(seconds=7))
                for n in (0, 2, 4)
            ],
        )

    def test_database_error_in_refresh_does_not_stop_intake(self) -> None:
        """A database error refreshing the comparison is logged and the
        refresh waits for its next interval; the cycle goes on to poll the
        brokers without the outage backoff."""
        with (
            mock.patch(
                self.REFRESH, side_effect=OperationalError("comparison table broken")
            ) as refresh,
            self.assertLogs("seldon.consumer", "ERROR"),
        ):
            _, sleeps = self.run_idle(3, timedelta(seconds=1))

        self.assertEqual(refresh.call_count, 1)
        self.assertNotIn(1.0, sleeps)


class OnceRefusingConsumer(FakeConsumer):
    """A fake Kafka consumer whose first commit a rebalance refuses."""

    def __init__(self, retained: list[Any]) -> None:
        """Hold the partition's messages.

        Args:
            retained: The messages on partition 0, in offset order.
        """
        super().__init__(retained)
        self.refusals = 0
        self.empty_polls = 0

    def consume(self, num_messages: int = 1, timeout: float = -1) -> list[Any]:
        """Hand out messages, counting polls that find none.

        Returns:
            The next messages.
        """
        out = super().consume(num_messages, timeout)
        if not out:
            self.empty_polls += 1
        return out

    def commit(
        self,
        message: Any = None,
        offsets: list[Any] | None = None,
        asynchronous: bool = True,
    ) -> None:
        """Refuse the first commit as a rebalance would, record the rest.

        Raises:
            KafkaException: On the first commit.
        """
        if self.refusals == 0:
            self.refusals += 1
            raise KafkaException(KafkaError(KafkaError.UNKNOWN_MEMBER_ID))
        super().commit(message, offsets, asynchronous)


class RebalanceTests(TestCase):
    """A rebalance refusing a broker commit does not stop the consumer."""

    def test_refused_commit_leaves_the_batch_unacknowledged_and_runs_on(
        self,
    ) -> None:
        """Two Lasair messages are taken one per batch through the real
        Kafka adapter. A rebalance refuses the first batch's commit
        (UNKNOWN_MEMBER_ID). The consumer keeps running: both alerts are
        stored, the first is never committed, and the second commits the
        partition past itself."""
        kafka = OnceRefusingConsumer(_lasair_messages(0, _ms(RECEIVED))[:2])
        adapter = KafkaBrokerAdapter(
            _lasair_settings(), consumer=kafka, clock=lambda: RECEIVED
        )
        consumer = IntakeConsumer(
            [adapter],
            THRESHOLDS,
            intake(),
            poll_timeout=0.0,
            max_messages=1,
            finished=lambda: kafka.empty_polls > 0,
        )

        with self.assertLogs("seldon.brokers.kafka", level="WARNING") as logs:
            consumer.run()

        self.assertEqual(kafka.refusals, 1)
        self.assertEqual([(c.partition, c.offset) for c in kafka.commits], [(0, 2)])
        self.assertTrue(any("rebalance" in line for line in logs.output))
        for message in lasair.ALERTS[:2]:
            self.assertTrue(
                Detection.objects.filter(
                    dia_source_id=lasair_source(message)[0]
                ).exists()
            )
