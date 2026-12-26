"""Tests for replaying recordings through the real Kafka adapter and consumer.

Recordings are written here with ``seldon.replay.recording``'s writer from
the recorded alerts in ``seldon.tests.fixtures.broker_alerts``, re-encoded to
the raw bytes each broker sends: Lasair as JSON, Fink as schemaless Avro with
its schema in the key, Babamul as an Avro container. The schemas are inferred
from the decoded alerts, and every encoding is checked to decode back to the
alert it came from.

Wall time is a fake the tests move: waiting advances it, so a paced replay
runs instantly. Expected release and receipt times are worked out here from
the recorded publication times, the replay's start and its speed-up, never
from the code under test. The replay target is the test database itself;
the database guard is tested on its own.
"""

import contextlib
import copy
import io
import json
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import fastavro
from confluent_kafka import TIMESTAMP_CREATE_TIME, TopicPartition
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import SimpleTestCase, TestCase

from seldon import deployments
from seldon.domain.intake.delivery import BrokerRole
from seldon.domain.intake.qualification import Thresholds
from seldon.infrastructure.brokers.base import ParseContext
from seldon.infrastructure.brokers.parsers import parse_alert
from seldon.intake.engine import process_delivery, sweep_pending
from seldon.management.commands.capture_alerts import parse_utc
from seldon.management.commands.replay_alerts import (
    ReplaySummary,
    run_replay,
    wait_for_database,
)
from seldon.models import Delivery as StoredDelivery
from seldon.models import Detection, HeadRevision, ModelDeployment
from seldon.replay.recording import RecordedMessage, RecordingWriter
from seldon.replay.source import Replay, ReplayMode, load_recording
from seldon.tests.fixtures.broker_alerts import babamul, fink, lasair
from seldon.tests.test_forecast_worker import (
    CLASSES,
    DIGEST,
    FLUX,
    OTHER_DIGEST,
    StubPackage,
)

#: The recorded alerts' publication night, as a replay start.
T0 = datetime(2026, 11, 13, 1, 0, tzinfo=UTC)

#: The cuts these tests configure, as the environment gives them.
THRESHOLDS = {
    "fink": Thresholds(reliability_cut=0.6, sn_like_threshold=0.5),
    "lasair": Thresholds(reliability_cut=0.6, sn_like_threshold=1.0),
}

#: Every broker disabled, as in a test environment, with these tests' cuts.
REPLAY_ENV = {
    "SELDON_FINK_ENABLED": "false",
    "SELDON_FINK_RELIABILITY_CUT": "0.6",
    "SELDON_FINK_SN_LIKE_THRESHOLD": "0.5",
    "SELDON_LASAIR_ENABLED": "false",
    "SELDON_LASAIR_RELIABILITY_CUT": "0.6",
    "SELDON_LASAIR_SN_LIKE_THRESHOLD": "1.0",
    "SELDON_BABAMUL_ENABLED": "false",
    "SELDON_INTAKE_SILENCE_MINUTES": "60",
    "SELDON_INTAKE_NIGHT_START_UTC_HOUR": "23",
    "SELDON_INTAKE_NIGHT_END_UTC_HOUR": "11",
}

ROLES = {
    "fink": BrokerRole.QUALIFYING,
    "lasair": BrokerRole.QUALIFYING,
    "babamul": BrokerRole.FULL_STREAM,
}

_SCALAR = ["null", "boolean", "long", "double", "string"]


def _ms(moment: datetime) -> int:
    """Milliseconds since the epoch.

    Args:
        moment: An aware datetime.

    Returns:
        Its Kafka timestamp.
    """
    return int(moment.timestamp() * 1000)


def _utc(ms: int) -> datetime:
    """An aware datetime from a Kafka timestamp.

    Args:
        ms: Milliseconds since the epoch.

    Returns:
        The moment.
    """
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def _avro_type(examples: list[Any], names: list[str]) -> Any:
    """An Avro type that holds every example value, null included.

    Args:
        examples: Values the type must hold.
        names: Record names used so far; a new record's name is appended.

    Returns:
        The type: a nullable record, array, or scalar union.

    Raises:
        ValueError: If the examples mix records, arrays and scalars.
    """
    present = [value for value in examples if value is not None]
    if present and all(isinstance(value, dict) for value in present):
        name = f"r{len(names)}"
        names.append(name)
        keys = list(dict.fromkeys(key for value in present for key in value))
        fields = [
            {"name": key, "type": _avro_type([v.get(key) for v in present], names)}
            for key in keys
        ]
        return ["null", {"type": "record", "name": name, "fields": fields}]
    if present and all(isinstance(value, list) for value in present):
        items = [item for value in present for item in value]
        return ["null", {"type": "array", "items": _avro_type(items, names)}]
    if any(isinstance(value, (dict, list)) for value in present):
        raise ValueError("examples mix records, arrays and scalars")
    return _SCALAR


def avro_schema(alert: dict[str, Any]) -> dict[str, Any]:
    """A record schema inferred from one decoded alert.

    Args:
        alert: The decoded alert.

    Returns:
        A schema whose records match the alert's dicts field for field.
    """
    return _avro_type([alert], [])[1]


def fink_bytes(alert: dict[str, Any]) -> tuple[bytes, bytes]:
    """A Fink message: the schema as JSON in the key, schemaless Avro value.

    Args:
        alert: The decoded alert.

    Returns:
        The key and value.
    """
    schema = avro_schema(alert)
    buffer = io.BytesIO()
    fastavro.schemaless_writer(buffer, fastavro.parse_schema(schema), alert)
    return json.dumps(schema).encode(), buffer.getvalue()


def babamul_bytes(alert: dict[str, Any]) -> bytes:
    """A Babamul message: an Avro container holding the alert.

    Args:
        alert: The decoded alert.

    Returns:
        The value.
    """
    buffer = io.BytesIO()
    fastavro.writer(buffer, fastavro.parse_schema(avro_schema(alert)), [alert])
    return buffer.getvalue()


def lasair_bytes(alert: dict[str, Any]) -> bytes:
    """A Lasair message: the alert as JSON.

    Args:
        alert: The decoded alert.

    Returns:
        The value.
    """
    return json.dumps(alert).encode()


def babamul_alert(index: int) -> dict[str, Any]:
    """A recorded Babamul alert made a distinct detection of its own object.

    Args:
        index: Added to the recorded diaSourceId and diaObjectId.

    Returns:
        The decoded alert.
    """
    alert = copy.deepcopy(babamul.ALERTS[0]["alert"])
    candidate = alert["candidate"]
    candidate["diaSourceId"] += index
    candidate["diaObjectId"] += index
    return alert


def message(
    topic: str,
    partition: int,
    offset: int,
    published: datetime,
    value: bytes = b"{}",
    key: bytes | None = None,
) -> RecordedMessage:
    """A recorded message with a create-time timestamp.

    Args:
        topic: Its topic.
        partition: Its partition.
        offset: Its offset.
        published: Its publication time.
        value: Its value.
        key: Its key.

    Returns:
        The message.
    """
    return RecordedMessage(
        topic=topic,
        partition=partition,
        offset=offset,
        timestamp_type=TIMESTAMP_CREATE_TIME,
        timestamp_ms=_ms(published),
        key=key,
        value=value,
    )


def write_recording(
    root: Path,
    by_broker: dict[str, list[RecordedMessage]],
    start: datetime = T0,
    empty_topics: dict[str, str] | None = None,
) -> None:
    """Write a recording with ``recording.py``'s writer.

    Args:
        root: The recording directory.
        by_broker: Each broker's messages, in offset order per partition.
        start: The capture window's start, which is the replay's start.
        empty_topics: Brokers recorded with nothing, each with one empty
            partition of the topic given.
    """
    writer = RecordingWriter(root, start, start + timedelta(days=30))
    for broker, messages in by_broker.items():
        files = {}
        for recorded in messages:
            place = (recorded.topic, recorded.partition)
            if place not in files:
                files[place] = writer.partition(broker, *place)
            files[place].write(recorded)
        writer.broker_done(broker, list(files.values()), 1.0, None)
    for broker, topic in (empty_topics or {}).items():
        writer.broker_done(broker, [writer.partition(broker, topic, 0)], 1.0, None)
    writer.finish()


def write_fixture_recording(root: Path) -> None:
    """Record the Babamul, Fink and Lasair fixture alerts as each broker sends
    them, starting at the earliest Babamul publication time.

    Args:
        root: The recording directory.
    """
    encoded: dict[str, list[RecordedMessage]] = {}
    for broker, module in (("babamul", babamul), ("fink", fink), ("lasair", lasair)):
        encoded[broker] = []
        for offset, recorded in enumerate(module.ALERTS):
            alert = recorded["alert"]
            key = None
            if broker == "fink":
                key, value = fink_bytes(alert)
            elif broker == "babamul":
                value = babamul_bytes(alert)
            else:
                value = lasair_bytes(alert)
            published = _utc(recorded["kafka_timestamp_ms"])
            encoded[broker].append(
                message(recorded["topic"], 0, offset, published, value, key)
            )
    start = min(_utc(m["kafka_timestamp_ms"]) for m in babamul.ALERTS)
    write_recording(root, encoded, start=start)


class FakeWall:
    """Wall time that moves only when the replay waits."""

    def __init__(self) -> None:
        """Start at zero with no waits."""
        self.now = 0.0
        self.waits: list[float] = []

    def monotonic(self) -> float:
        """The current wall time.

        Returns:
            Seconds since the fake started.
        """
        return self.now

    def wait(self, seconds: float) -> None:
        """Wait, moving the time on.

        Args:
            seconds: How long.
        """
        self.waits.append(seconds)
        self.now += seconds


def replay_of(
    root: Path,
    mode: ReplayMode,
    wall: FakeWall,
    speed: float = 1.0,
    brokers: Iterable[str] | None = None,
) -> Replay:
    """A replay of a recording on fake wall time.

    Args:
        root: The recording directory.
        mode: The replay mode.
        wall: The fake wall time.
        speed: The speed-up, for a paced replay.
        brokers: The brokers to replay; all recorded when omitted.

    Returns:
        The replay.
    """
    return Replay(
        load_recording(root, brokers),
        mode,
        speed=speed,
        run_size=100,
        monotonic=wall.monotonic,
        wait=wall.wait,
    )


def subscribe_all(replay: Replay) -> dict[str, Any]:
    """Each broker's file-backed consumer, subscribed and assigned.

    Args:
        replay: The replay.

    Returns:
        Broker name to consumer.
    """
    consumers = {}
    for broker in replay.brokers:
        consumer = replay.consumer(broker)
        consumer.subscribe(
            ["any"], on_assign=lambda c, partitions: c.assign(partitions)
        )
        consumers[broker] = consumer
    return consumers


def commit_all(consumer: Any, messages: list[Any]) -> None:
    """Commit past each message, as the adapter does.

    Args:
        consumer: The file-backed consumer.
        messages: Messages it returned.
    """
    for handed in messages:
        consumer.commit(
            offsets=[
                TopicPartition(handed.topic(), handed.partition(), handed.offset() + 1)
            ],
            asynchronous=False,
        )


def place(handed: Any, broker: str) -> tuple[str, int, int]:
    """A returned message's broker, partition and offset.

    Args:
        handed: A message a consumer returned.
        broker: Its broker.

    Returns:
        The triple.
    """
    return broker, handed.partition(), handed.offset()


def drain_ordered(replay: Replay) -> list[list[tuple[str, int, int]]]:
    """Drive an ordered replay to the end, committing every message.

    Args:
        replay: An ordered replay.

    Returns:
        The runs released, each as its messages' broker, partition, offset.
    """
    consumers = subscribe_all(replay)
    runs = []
    while not replay.finished():
        replay.before_cycle()
        run = []
        for broker, consumer in consumers.items():
            handed = consumer.consume(100, 0.0)
            commit_all(consumer, handed)
            run += [place(m, broker) for m in handed]
        runs.append(run)
    return runs


class OrderedReleaseTests(SimpleTestCase):
    """Ordered mode releases runs in publication order, one run at a time."""

    def test_runs_follow_publication_order_and_wait_for_acknowledgement(
        self,
    ) -> None:
        """Fink at T0, Babamul at T0+1 s and T0+2 s, Lasair at T0+3 s release
        as three runs: Fink, both Babamul, Lasair. Babamul's run is held while
        Fink's message is unacknowledged and released once it is."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "fink": [message("f", 0, 0, T0)],
                    "babamul": [
                        message("b", 0, 0, T0 + timedelta(seconds=1)),
                        message("b", 0, 1, T0 + timedelta(seconds=2)),
                    ],
                    "lasair": [message("l", 0, 0, T0 + timedelta(seconds=3))],
                },
            )
            replay = replay_of(root, ReplayMode.ORDERED, FakeWall())
            consumers = subscribe_all(replay)

            replay.before_cycle()
            first = consumers["fink"].consume(100, 0.0)
            self.assertEqual([place(m, "fink") for m in first], [("fink", 0, 0)])
            self.assertEqual(consumers["babamul"].consume(100, 0.0), [])
            replay.before_cycle()
            self.assertEqual(consumers["babamul"].consume(100, 0.0), [])

            commit_all(consumers["fink"], first)
            replay.before_cycle()
            second = consumers["babamul"].consume(100, 0.0)
            self.assertEqual(
                [place(m, "babamul") for m in second],
                [("babamul", 0, 0), ("babamul", 0, 1)],
            )
            commit_all(consumers["babamul"], second)
            replay.before_cycle()
            third = consumers["lasair"].consume(100, 0.0)
            self.assertEqual([place(m, "lasair") for m in third], [("lasair", 0, 0)])
            self.assertFalse(replay.finished())
            commit_all(consumers["lasair"], third)
            self.assertTrue(replay.finished())

    def test_equal_publication_times_order_by_broker_partition_offset(
        self,
    ) -> None:
        """Four messages published at the same moment release Babamul's
        before Lasair's, and Babamul's partition 0 (offsets 2, 7) before its
        partition 1 (offset 3), as one Babamul run and one Lasair run."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "lasair": [message("t", 0, 5, T0)],
                    "babamul": [
                        message("t", 1, 3, T0),
                        message("t", 0, 2, T0),
                        message("t", 0, 7, T0),
                    ],
                },
            )
            runs = drain_ordered(replay_of(root, ReplayMode.ORDERED, FakeWall()))

        self.assertEqual(
            runs,
            [
                [("babamul", 0, 2), ("babamul", 0, 7), ("babamul", 1, 3)],
                [("lasair", 0, 5)],
            ],
        )

    def test_run_is_capped_at_one_poll(self) -> None:
        """101 consecutive Babamul messages release as a run of 100 and a run
        of one."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "babamul": [
                        message("b", 0, i, T0 + timedelta(seconds=i))
                        for i in range(101)
                    ]
                },
            )
            runs = drain_ordered(replay_of(root, ReplayMode.ORDERED, FakeWall()))

        self.assertEqual([len(run) for run in runs], [100, 1])


class StreamingTests(SimpleTestCase):
    """A replay reads each partition file lazily, never the whole recording."""

    #: Brokers, each with partitions of one topic, each this many messages.
    LAYOUT = {"babamul": 3, "fink": 2, "lasair": 2}
    PER_PARTITION = 150

    def recorded(self) -> dict[str, list[RecordedMessage]]:
        """Messages whose publication times interleave across partitions.

        Each partition's times step by a different stride, and every fifth
        message is stamped a little earlier than the one before it, so it is
        held back to that earlier time.

        Returns:
            Each broker's messages, in offset order per partition.
        """
        by_broker: dict[str, list[RecordedMessage]] = {}
        for b, (broker, partitions) in enumerate(self.LAYOUT.items()):
            by_broker[broker] = []
            for partition in range(partitions):
                stride = 1.0 + 0.37 * (b * 3 + partition)
                for i in range(self.PER_PARTITION):
                    seconds = i * stride - (0.5 if i % 5 == 4 else 0.0)
                    by_broker[broker].append(
                        message(
                            broker[0],
                            partition,
                            1000 + i,
                            T0 + timedelta(seconds=seconds),
                        )
                    )
        return by_broker

    @staticmethod
    def fully_sorted(
        by_broker: dict[str, list[RecordedMessage]],
    ) -> list[tuple[str, int, int]]:
        """Every message in global publication order, worked out here.

        A message's order time is its publication time, held back to the
        latest time before it in its partition; ties go by broker, topic,
        partition and offset.

        Args:
            by_broker: Each broker's messages, in offset order per partition.

        Returns:
            Broker, partition and offset of each, in order.
        """
        keyed = []
        for broker, messages in by_broker.items():
            latest: dict[tuple[str, int], int] = {}
            for m in messages:
                held = max(m.timestamp_ms, latest.get((m.topic, m.partition), 0))
                latest[(m.topic, m.partition)] = held
                keyed.append((held, broker, m.topic, m.partition, m.offset))
        return [(k[1], k[3], k[4]) for k in sorted(keyed)]

    def spy_on_reads(self) -> tuple[Any, dict[tuple[str, int], int]]:
        """Count, per partition, the messages its file reader has yielded.

        Returns:
            A patcher for the replay's partition reader, and the counts.
        """
        from seldon.replay import source

        real = source.read_partition
        read: dict[tuple[str, int], int] = {}

        def counting(root: Path, entry: dict[str, Any]) -> Any:
            for recorded in real(root, entry):
                key = (entry["topic"], entry["partition"])
                read[key] = read.get(key, 0) + 1
                yield recorded

        return mock.patch.object(source, "read_partition", counting), read

    def assert_bounded(
        self,
        read: dict[tuple[str, int], int],
        handed: dict[tuple[str, int], int],
        bound: int,
        peaks: dict[tuple[str, int], int],
    ) -> None:
        """Note each partition's read-but-not-handed count against a bound.

        Args:
            read: Messages read per partition.
            handed: Messages handed out per partition.
            bound: Most a partition may hold.
            peaks: Each partition's largest count so far, updated.
        """
        for key, count in read.items():
            held = count - handed.get(key, 0)
            peaks[key] = max(peaks.get(key, 0), held)
            self.assertLessEqual(held, bound, key)

    def test_max_replay_holds_a_bounded_number_per_partition(self) -> None:
        """A maximum-rate replay of 1,050 messages over seven partitions,
        polled ten at a time, releases them in fully sorted order per broker,
        and no partition ever has more than the ten of one poll plus one
        read ahead of what the consumers have handed out."""
        by_broker = self.recorded()
        expected = self.fully_sorted(by_broker)
        patcher, read = self.spy_on_reads()
        handed: dict[tuple[str, int], int] = {}
        peaks: dict[tuple[str, int], int] = {}
        released: dict[str, list[tuple[str, int, int]]] = {}
        with tempfile.TemporaryDirectory() as tmp, patcher:
            root = Path(tmp)
            write_recording(root, by_broker)
            replay = replay_of(root, ReplayMode.MAX, FakeWall())
            consumers = subscribe_all(replay)
            while not replay.finished():
                for broker, consumer in consumers.items():
                    out = consumer.consume(10, 0.0)
                    self.assert_bounded(read, handed, 11, peaks)
                    for m in out:
                        key = (m.topic(), m.partition())
                        handed[key] = handed.get(key, 0) + 1
                    commit_all(consumer, out)
                    released.setdefault(broker, []).extend(
                        place(m, broker) for m in out
                    )

        for broker in self.LAYOUT:
            self.assertEqual(released[broker], [p for p in expected if p[0] == broker])
        self.assertEqual(len(peaks), sum(self.LAYOUT.values()))
        self.assertEqual(sum(handed.values()), len(expected))

    def test_ordered_replay_releases_in_fully_sorted_order_with_bounded_reads(
        self,
    ) -> None:
        """An ordered replay of the same recording with runs of at most ten
        releases every message in fully sorted order, and no partition ever
        has more than one run plus one read ahead of what is handed out."""
        by_broker = self.recorded()
        expected = self.fully_sorted(by_broker)
        patcher, read = self.spy_on_reads()
        handed: dict[tuple[str, int], int] = {}
        peaks: dict[tuple[str, int], int] = {}
        released: list[tuple[str, int, int]] = []
        with tempfile.TemporaryDirectory() as tmp, patcher:
            root = Path(tmp)
            write_recording(root, by_broker)
            replay = Replay(
                load_recording(root),
                ReplayMode.ORDERED,
                run_size=10,
                monotonic=FakeWall().monotonic,
                wait=FakeWall().wait,
            )
            consumers = subscribe_all(replay)
            while not replay.finished():
                replay.before_cycle()
                self.assert_bounded(read, handed, 11, peaks)
                for broker, consumer in consumers.items():
                    out = consumer.consume(10, 0.0)
                    for m in out:
                        key = (m.topic(), m.partition())
                        handed[key] = handed.get(key, 0) + 1
                    commit_all(consumer, out)
                    released += [place(m, broker) for m in out]

        self.assertEqual(released, expected)
        self.assertEqual(len(peaks), sum(self.LAYOUT.values()))


def stored_snapshot() -> dict[int, dict[str, Any]]:
    """Every stored detection's state, qualification and deliveries.

    The owed time is wall-clock time, so only whether it is set is kept.

    Returns:
        diaSourceId to its state, whether it has an owed time, its
        qualification snapshot, and its deliveries.
    """
    snapshot = {}
    for detection in Detection.objects.order_by("dia_source_id"):
        snapshot[detection.dia_source_id] = {
            "state": detection.state,
            "owed": detection.owed_at is not None,
            "qualification": detection.qualification,
            "deliveries": sorted(
                StoredDelivery.objects.filter(detection=detection).values_list(
                    "broker",
                    "reliability_score",
                    "sn_like_score",
                    "published_at",
                    "received_at",
                )
            ),
        }
    return snapshot


class _RollBack(Exception):
    """Undo a transaction after reading what it stored."""


@mock.patch.dict(os.environ, REPLAY_ENV)
class ReplayIntakeTests(TestCase):
    """Replays through the real adapter and consumer into the test database."""

    def test_paced_replay_releases_on_the_sped_up_clock(self) -> None:
        """Three Babamul messages one second apart, replayed at 2x, release
        at T0, T0+0.5 s and T0+1 s; each delivery is received, and stamped
        published, at its release time. Between them the consumer waits the
        0.5 s until the next is due."""
        published = [T0 + timedelta(seconds=i) for i in range(3)]
        wall = FakeWall()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "babamul": [
                        message("b", 0, i, moment, babamul_bytes(babamul_alert(i)))
                        for i, moment in enumerate(published)
                    ]
                },
            )
            summary = run_replay(
                replay_of(root, ReplayMode.PACED, wall, speed=2.0),
                poll_timeout=1.0,
            )

        released = [T0 + (moment - T0) / 2 for moment in published]
        base = babamul.ALERTS[0]["alert"]["candidate"]["diaSourceId"]
        received = [
            StoredDelivery.objects.get(detection__dia_source_id=base + i)
            for i in range(3)
        ]
        self.assertEqual([d.received_at for d in received], released)
        self.assertEqual([d.published_at for d in received], released)
        self.assertEqual(wall.waits, [0.5, 0.5])
        self.assertEqual(summary.alerts, {"babamul": 3})

    def test_commits_stay_in_memory_and_no_kafka_client_is_made(self) -> None:
        """Replaying two Lasair messages, taken as one batch, commits offset
        2 of partition 0 in the file-backed consumer, carrying the second
        message's replay publication time, and never builds a network Kafka
        consumer."""
        published = [T0, T0 + timedelta(seconds=1)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "lasair": [
                        message(
                            lasair.ALERTS[i]["topic"],
                            0,
                            i,
                            moment,
                            lasair_bytes(lasair.ALERTS[i]["alert"]),
                        )
                        for i, moment in enumerate(published)
                    ]
                },
            )
            replay = replay_of(root, ReplayMode.MAX, FakeWall())
            with mock.patch(
                "seldon.infrastructure.brokers.kafka.Consumer",
                side_effect=AssertionError("network consumer built"),
            ) as network:
                run_replay(replay, poll_timeout=0.01)

        network.assert_not_called()
        commits = replay.consumer("lasair").commits
        self.assertEqual(
            [(tp.topic, tp.partition, tp.offset, tp.metadata) for tp in commits],
            [(lasair.ALERTS[1]["topic"], 0, 2, str(_ms(T0)))],
        )

    def test_quiet_brokers_are_polled_without_waiting(self) -> None:
        """A maximum-rate replay of two Babamul messages beside empty Fink
        and Lasair recordings takes both Babamul messages in one poll, and no
        empty broker's poll waits."""
        wall = FakeWall()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "babamul": [
                        message("b", 0, i, T0 + timedelta(seconds=i), babamul_bytes(a))
                        for i, a in enumerate([babamul_alert(0), babamul_alert(1)])
                    ]
                },
                empty_topics={"fink": "f", "lasair": "l"},
            )
            summary = run_replay(
                replay_of(root, ReplayMode.MAX, wall), poll_timeout=0.25
            )

        self.assertEqual(wall.waits, [])
        self.assertEqual(summary.alerts, {"babamul": 2, "fink": 0, "lasair": 0})

    def test_ordered_run_shares_the_held_clock_and_defers_the_sweep(self) -> None:
        """101 Babamul messages a second apart from T0 then one at T0+200 s:
        the first run of 100 is received at T0, its first message's time; the
        sweep due at T0+30 s, inside that run, fires at T0+200 s, after all
        100 are acknowledged and before the last message is released. Each
        sweep is uncapped, so its result does not depend on machine speed."""
        published = [T0 + timedelta(seconds=i) for i in range(100)]
        published.append(T0 + timedelta(seconds=200))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "babamul": [
                        message("b", 0, i, moment, babamul_bytes(babamul_alert(i)))
                        for i, moment in enumerate(published)
                    ]
                },
            )
            replay = replay_of(root, ReplayMode.ORDERED, FakeWall())
            sweeps: list[tuple[datetime, int]] = []

            def spy(
                now: datetime, left: Any, time_cap: timedelta, monotonic: Any
            ) -> Any:
                self.assertEqual(time_cap, timedelta.max)
                commits = replay.consumer("babamul").commits
                sweeps.append((now, commits[-1].offset if commits else 0))
                return sweep_pending(now, left, time_cap, monotonic)

            with mock.patch(
                "seldon.management.commands.consume_alerts.sweep_pending", spy
            ):
                run_replay(
                    replay, poll_timeout=0.01, sweep_interval=timedelta(seconds=30)
                )

        base = babamul.ALERTS[0]["alert"]["candidate"]["diaSourceId"]
        received = dict(
            StoredDelivery.objects.values_list(
                "detection__dia_source_id", "received_at"
            )
        )
        self.assertEqual([received[base + i] for i in range(100)], [T0] * 100)
        self.assertEqual(received[base + 100], T0 + timedelta(seconds=200))
        self.assertEqual(sweeps, [(T0, 0), (T0 + timedelta(seconds=200), 100)])

    def test_sweep_runs_on_replay_time(self) -> None:
        """Babamul alerts published at T0 and T0+8 days, replayed in real
        time with a 12-hour poll timeout: the seven-day sweep on the replay
        clock discards the first detection before the second arrives, which
        stays pending."""
        base = babamul.ALERTS[0]["alert"]["candidate"]["diaSourceId"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root,
                {
                    "babamul": [
                        message("b", 0, 0, T0, babamul_bytes(babamul_alert(0))),
                        message(
                            "b",
                            0,
                            1,
                            T0 + timedelta(days=8),
                            babamul_bytes(babamul_alert(1)),
                        ),
                    ]
                },
            )
            with self.assertLogs("seldon", level="INFO"):
                run_replay(
                    replay_of(root, ReplayMode.PACED, FakeWall()),
                    poll_timeout=12 * 3600.0,
                )

        self.assertFalse(Detection.objects.filter(dia_source_id=base).exists())
        self.assertEqual(
            Detection.objects.get(dia_source_id=base + 1).state,
            Detection.State.PENDING,
        )

    def test_recorded_fixtures_replay_to_the_same_outcomes_as_direct_intake(
        self,
    ) -> None:
        """The recorded Babamul, Fink and Lasair alerts, re-encoded to the
        bytes each broker sends and replayed in ordered mode, store the same
        detections, states, qualification snapshots and deliveries as handing the same
        alerts to ``process_delivery`` in publication order, each received at
        the publication time of the first message of its broker's run."""
        encoded: dict[str, list[RecordedMessage]] = {}
        direct: list[tuple[str, dict[str, Any], datetime, datetime]] = []
        for broker, module in (
            ("babamul", babamul),
            ("fink", fink),
            ("lasair", lasair),
        ):
            first_ms = module.ALERTS[0]["kafka_timestamp_ms"]
            encoded[broker] = []
            for offset, recorded in enumerate(module.ALERTS):
                alert = recorded["alert"]
                if broker == "fink":
                    key, value = fink_bytes(alert)
                    decoded = fastavro.schemaless_reader(
                        io.BytesIO(value), fastavro.parse_schema(json.loads(key))
                    )
                elif broker == "babamul":
                    key, value = None, babamul_bytes(alert)
                    decoded = next(fastavro.reader(io.BytesIO(value)))
                else:
                    key, value = None, lasair_bytes(alert)
                    decoded = json.loads(value)
                # As JSON, so the NaN some alerts carry compares equal.
                self.assertEqual(json.dumps(decoded), json.dumps(alert))
                ms = recorded["kafka_timestamp_ms"]
                encoded[broker].append(
                    message(recorded["topic"], 0, offset, _utc(ms), value, key)
                )
                # Each broker's two alerts are consecutive in publication
                # order, so they form one run received at the first's time.
                direct.append((broker, recorded, _utc(ms), _utc(first_ms)))

        with self.assertRaises(_RollBack), transaction.atomic():
            for broker, recorded, published, received in direct:
                context = ParseContext(
                    broker=broker,
                    role=ROLES[broker],
                    topic=recorded["topic"],
                    published_at=published,
                    received_at=received,
                )
                delivery = parse_alert(broker, recorded["alert"], context)
                result = process_delivery(delivery, THRESHOLDS, clock=lambda: received)
                self.assertTrue(result.acknowledge)
            expected = stored_snapshot()
            raise _RollBack()

        start = min(_utc(m["kafka_timestamp_ms"]) for m in babamul.ALERTS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, encoded, start=start)
            run_replay(
                replay_of(root, ReplayMode.ORDERED, FakeWall()), poll_timeout=0.01
            )

        self.assertEqual(len(expected), 6)
        self.assertTrue(any(entry["owed"] for entry in expected.values()))
        self.assertEqual(stored_snapshot(), expected)


class DatabaseGuardTests(TestCase):
    """The command refuses the live database and existing databases."""

    def test_configured_database_is_refused_before_reading_the_recording(
        self,
    ) -> None:
        """Naming the configured database stops the command before the
        recording is read or any database is created."""
        live = connection.settings_dict["NAME"]
        with (
            mock.patch(
                "seldon.management.commands.replay_alerts.read_manifest"
            ) as read,
            mock.patch(
                "seldon.management.commands.replay_alerts.create_database"
            ) as create,
            self.assertRaises(CommandError) as refused,
        ):
            call_command("replay_alerts", recording="/nonexistent", database=live)

        self.assertIn("configured", str(refused.exception))
        read.assert_not_called()
        create.assert_not_called()

    def test_existing_database_is_refused_without_replace(self) -> None:
        """A replay database that already exists (here ``postgres``, which
        always does) is refused, and nothing is replayed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": [message("l", 0, 0, T0)]})
            with (
                mock.patch(
                    "seldon.management.commands.replay_alerts.run_replay"
                ) as replay,
                self.assertRaises(CommandError) as refused,
            ):
                call_command("replay_alerts", recording=str(root), database="postgres")

        self.assertIn("exists", str(refused.exception))
        replay.assert_not_called()


class ReplaySplitTests(SimpleTestCase):
    """Several replay processes split a recording's partitions."""

    def test_two_processes_release_every_message_once_and_only_their_share(
        self,
    ) -> None:
        """Lasair is recorded on partitions 0, 1 and 2 of one topic and
        Babamul on partitions 0 and 1 of another. Two max-rate replays with a
        process count of 2 together release every message exactly once.
        Process 0 releases only the partitions at even positions of each
        broker's sorted list (Lasair 0 and 2, Babamul 0), process 1 only the
        odd ones (Lasair 1, Babamul 1)."""
        by_broker = {
            "lasair": [
                message("l", p, o, T0 + timedelta(seconds=o))
                for p in range(3)
                for o in range(2)
            ],
            "babamul": [
                message("b", p, o, T0 + timedelta(seconds=o))
                for p in range(2)
                for o in range(3)
            ],
        }
        released: dict[int, list[tuple[str, int, int]]] = {}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, by_broker)
            for index in (0, 1):
                wall = FakeWall()
                replay = Replay(
                    load_recording(root).share(index, 2),
                    ReplayMode.MAX,
                    run_size=100,
                    monotonic=wall.monotonic,
                    wait=wall.wait,
                )
                consumers = subscribe_all(replay)
                places: list[tuple[str, int, int]] = []
                for _ in range(100):
                    if replay.finished():
                        break
                    for broker, consumer in consumers.items():
                        handed = consumer.consume(100, 0.0)
                        commit_all(consumer, handed)
                        places += [place(m, broker) for m in handed]
                self.assertTrue(replay.finished())
                released[index] = places

        everything = [
            (broker, m.partition, m.offset)
            for broker, messages in by_broker.items()
            for m in messages
        ]
        self.assertEqual(sorted(released[0] + released[1]), sorted(everything))
        self.assertEqual(
            {(b, p) for b, p, _ in released[0]},
            {("lasair", 0), ("lasair", 2), ("babamul", 0)},
        )
        self.assertEqual(
            {(b, p) for b, p, _ in released[1]}, {("lasair", 1), ("babamul", 1)}
        )

    def test_single_process_keeps_the_whole_recording(self) -> None:
        """A process count of 1 replays the recording unchanged, and an
        index outside the count is refused."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": [message("l", 1, 0, T0)]})
            recording = load_recording(root)

            self.assertIs(recording.share(0, 1), recording)
            for index, count in ((2, 2), (-1, 2), (0, 0)):
                with self.subTest(index=index, count=count):
                    with self.assertRaises(ValueError):
                        recording.share(index, count)


class ReplayWindowTests(SimpleTestCase):
    """A replay can be narrowed to messages published in a time window."""

    def test_window_replays_only_its_messages_from_its_start(self) -> None:
        """Lasair messages published at T0, T0+10 s, T0+20 s and T0+30 s,
        replayed paced at 1x over the window T0+10 s to T0+30 s, release only
        the two inside it (offsets 1 and 2). The replay starts at T0+10 s, so
        the first is released after no wait and the second ten seconds later,
        and the replay finishes once both are committed."""
        recorded = [
            message("l", 0, offset, T0 + timedelta(seconds=10 * offset))
            for offset in range(4)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": recorded})
            wall = FakeWall()
            replay = Replay(
                load_recording(root).window(
                    T0 + timedelta(seconds=10), T0 + timedelta(seconds=30)
                ),
                ReplayMode.PACED,
                run_size=100,
                monotonic=wall.monotonic,
                wait=wall.wait,
            )
            consumer = subscribe_all(replay)["lasair"]
            released = []
            for _ in range(10):
                if replay.finished():
                    break
                handed = consumer.consume(100, 60.0)
                commit_all(consumer, handed)
                released += [(m.offset(), wall.now) for m in handed]

        self.assertTrue(replay.finished())
        self.assertEqual(released, [(1, 0.0), (2, 10.0)])

    def test_window_time_without_an_offset_is_utc(self) -> None:
        """The replay command reads a window time given without an offset
        as UTC, so it can be compared with the recording's start."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": [message("l", 0, 0, T0)]})
            narrowed = load_recording(root).window(
                parse_utc("2026-11-13T01:00:10"), None
            )

        self.assertEqual(narrowed.start, T0 + timedelta(seconds=10))

    def test_empty_or_early_window_is_refused(self) -> None:
        """A window ending at or before its start, or starting before the
        recording, is refused."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": [message("l", 0, 0, T0)]})
            recording = load_recording(root)
            for start, end in (
                (T0 + timedelta(seconds=5), T0 + timedelta(seconds=5)),
                (T0 - timedelta(seconds=1), None),
            ):
                with self.subTest(start=start, end=end):
                    with self.assertRaises(ValueError):
                        recording.window(start, end)


class ReplayProcessOptionTests(TestCase):
    """The command's --process-index and --process-count options."""

    def test_second_process_waits_for_the_database_and_takes_its_share(
        self,
    ) -> None:
        """Process 1 of 2 neither creates nor migrates the database: it waits
        for process 0 to, then replays only Lasair partition 1 of 0, 1, 2."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(
                root, {"lasair": [message("l", p, 0, T0) for p in range(3)]}
            )
            target = "seldon.management.commands.replay_alerts"
            with (
                mock.patch(f"{target}.create_database") as create,
                mock.patch(f"{target}.use_database") as use,
                mock.patch(f"{target}.wait_for_database") as wait,
                mock.patch(
                    f"{target}.run_replay",
                    return_value=ReplaySummary(alerts={}, elapsed_seconds=0.0),
                ) as replay,
            ):
                call_command(
                    "replay_alerts",
                    recording=str(root),
                    database="replay_split",
                    process_index=1,
                    process_count=2,
                    stdout=io.StringIO(),
                )

        create.assert_not_called()
        use.assert_not_called()
        wait.assert_called_once_with("replay_split")
        (handed,), _ = replay.call_args
        self.assertEqual(handed.partitions("lasair"), [("l", 1)])

    def test_index_outside_the_count_is_refused(self) -> None:
        """--process-index 2 with --process-count 2 is refused before any
        database is touched."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": [message("l", 0, 0, T0)]})
            with (
                mock.patch(
                    "seldon.management.commands.replay_alerts.create_database"
                ) as create,
                self.assertRaises(CommandError),
            ):
                call_command(
                    "replay_alerts",
                    recording=str(root),
                    database="replay_split",
                    process_index=2,
                    process_count=2,
                )
        create.assert_not_called()

    def test_wait_ends_once_the_database_is_migrated(self) -> None:
        """The test database exists and is fully migrated, so waiting for it
        returns at once; a database that does not exist times out."""
        wait_for_database(connection.settings_dict["NAME"], timeout=0.0)

        with self.assertRaises(CommandError):
            wait_for_database("seldon_replay_never_created", timeout=0.0)


class SeedHeadsTests(TestCase):
    """``--seed-heads all`` enables every declared head in the replay."""

    TARGET = "seldon.management.commands.replay_alerts"

    def replay(self, *options: str) -> str:
        """Run the command with the database and replay steps stubbed.

        The replay database is the test database itself here, so the
        deployments registered in it are the ones copied and seeded.

        Args:
            *options: More command-line options.

        Returns:
            What the command printed.
        """
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recording(root, {"lasair": [message("l", 0, 0, T0)]})
            with (
                mock.patch(f"{self.TARGET}.create_database"),
                mock.patch(f"{self.TARGET}.use_database"),
                mock.patch(
                    f"{self.TARGET}.run_replay",
                    return_value=ReplaySummary(alerts={}, elapsed_seconds=0.0),
                ),
            ):
                call_command(
                    "replay_alerts",
                    "--recording",
                    str(root),
                    "--database",
                    "replay_seeded",
                    *options,
                    stdout=out,
                )
        return out.getvalue()

    def test_every_declared_head_of_each_live_deployment_from_the_epoch(
        self,
    ) -> None:
        """The live stub release gets an enabled revision for each of its
        two heads, effective at the epoch, with default inputs; the retired
        release gets none."""
        live = deployments.register(StubPackage().describe(), DIGEST)
        retired = deployments.register(
            StubPackage(version="0.9.0").describe(), OTHER_DIGEST
        )
        ModelDeployment.objects.filter(pk=retired.pk).update(retired_at=T0)

        text = self.replay("--seed-heads", "all")

        revisions = HeadRevision.objects.order_by("head")
        self.assertEqual(
            [(r.deployment_id, r.head, r.enabled, r.inputs) for r in revisions],
            [(live.pk, CLASSES, True, {}), (live.pk, FLUX, True, {})],
        )
        self.assertEqual(
            {r.effective_at for r in revisions}, {datetime(1970, 1, 1, tzinfo=UTC)}
        )
        self.assertIn("stub-model 1.0.0", text)

    def test_no_deployment_seeds_nothing_and_says_so(self) -> None:
        """With no release registered nothing is written, and the command
        says so."""
        text = self.replay("--seed-heads", "all")

        self.assertFalse(HeadRevision.objects.exists())
        self.assertIn("No registered deployment", text)

    def test_without_the_option_nothing_is_seeded(self) -> None:
        """A replay without ``--seed-heads`` writes no head revision."""
        deployments.register(StubPackage().describe(), DIGEST)

        self.replay()

        self.assertFalse(HeadRevision.objects.exists())

    def test_help_says_a_replay_is_complete_after_each_worker_drains(self) -> None:
        """The help names the worker drain that completes a replay."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            call_command("replay_alerts", "--help")

        self.assertIn("forecast_worker --until-idle", " ".join(out.getvalue().split()))
