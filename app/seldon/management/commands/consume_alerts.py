"""Consume broker alerts continuously and record which detections are owed.

This is the service's intake process. It loads no model: forecasting runs in
separate worker processes, so the consumer starts without one and polls
every enabled broker in turn without waiting, and hands each broker's polled
alerts to the intake engine in batches of up to ``SELDON_INTAKE_BATCH_SIZE``
consecutive alerts, in poll order. Each batch is stored in one transaction,
and the broker is acknowledged only after the engine reports the batch
committed, with one commit per partition. A crash between the two causes a
redelivery after restart, which the engine turns into no second change.
Only after a cycle in which no broker returned an alert does the loop wait,
once, for the poll timeout before the next cycle.

On a database error the batch is rolled back, left unacknowledged and
retried, with exponential backoff, before anything later from that broker
is read: a Kafka consumer does not redeliver within a session, so skipping
ahead would lose it. Intake skips the adapters report are stored and then
acknowledged; gaps they report are stored as stream gaps. Each newly stored
alert, skips included, is counted in the intake-lag record with the
consumer's clock, read as its batch commits, as its commit time. A broker
that delivers nothing for longer than the silence period while another
broker is delivering is recorded as a suspected gap; every broker quiet at
once is Rubin not sending, not a broker's gap. Each consumer records a
heartbeat about once a minute, whether or not anything arrived, so a
consumer that has stopped can be told from a quiet night. Pending detections
are swept at start and every hour, in slices of a couple of seconds with a
pause between them, so the brokers go on being polled during a large sweep.
The wall time spent in each intake stage is logged every five minutes and
once at shutdown.

Several consumer processes may run at once, in the same consumer groups,
each reading every broker; Kafka spreads the partitions among them. A
conflict with another process's concurrent writes retries the batch at once
(see ``process_batch``) without the outage backoff. The sweep and the
silence check are housekeeping that one process at a time does: each runs in
a transaction that first tries a Postgres advisory lock, and a process that
does not get it skips that housekeeping for the cycle. The lock is taken
per transaction, never held across cycles, so a dropped connection cannot
silently keep or lose it. The forecast comparison's refresh runs every
couple of minutes under its own session lock, so one consumer refreshing
never makes another skip its sweep or silence check, and it stops at a time
cap so intake waits at most that long. Each batch records its instance's
last commit for its broker (``ConsumerLastCommit``), and the silence check reads each
broker's latest commit across every instance, so a process that holds none
of a broker's partitions records no false gap. A broker no instance has ever
committed gets the consumer's start as a baseline in that record, so the
broker-silence gauge has a series for it before its first commit. A broker
commit refused because a rebalance revoked the partition leaves the batch to
be redelivered to the partition's new reader; its work is already stored,
and the redelivery stores nothing twice.

SIGTERM or SIGINT stops the process after the batch in hand is committed
and acknowledged.
"""

import itertools
import logging
import os
import signal
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from types import FrameType
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import DatabaseError, connection, transaction
from pydantic import ValidationError

from seldon.comparison.refresh import refresh_comparison
from seldon.config.brokers import BrokerSettings, load_broker_settings
from seldon.config.intake import (
    IntakeSettings,
    get_consumer_settings,
    get_intake_settings,
)
from seldon.domain.intake.qualification import Thresholds
from seldon.infrastructure.brokers import (
    BrokerAdapter,
    GapKind,
    Polled,
    StreamGapReport,
    build_adapters,
)
from seldon.intake.engine import is_concurrency_conflict, process_batch, sweep_pending
from seldon.intake.timing import DEFAULT_TIMING_SECONDS, Stage, StageTimer
from seldon.models import ConsumerHeartbeat, ConsumerLastCommit, StreamGap

logger = logging.getLogger("seldon.consumer")

#: How long the loop waits after a cycle in which no broker returned an
#: alert, in seconds.
DEFAULT_POLL_TIMEOUT = 1.0

#: Most alerts taken from one broker in one poll.
DEFAULT_MAX_MESSAGES = 100

#: How recently a broker must have committed to count as delivering, when
#: judging whether another broker's silence is a gap.
DELIVERING_WINDOW = timedelta(minutes=10)

#: How often each consumer records its heartbeat, in seconds.
DEFAULT_HEARTBEAT_SECONDS = 60.0

#: How often pending detections are swept, in minutes.
DEFAULT_SWEEP_MINUTES = 60.0

#: The most time one slice of a sweep spends before intake goes on, and the
#: least time between slices, in seconds. Together they bound the sweep's
#: share of the loop: without the pause a slice in every cycle would leave
#: intake too little time to keep up on a busy night.
DEFAULT_SWEEP_SECONDS = 2.0
DEFAULT_SWEEP_PAUSE_SECONDS = 10.0

#: How often the stored forecast comparison is refreshed, in minutes, and
#: the most time one refresh spends before leaving the rest for the next.
DEFAULT_REFRESH_MINUTES = 2.0
DEFAULT_REFRESH_SECONDS = 10.0

#: First and longest wait after a database error, in seconds.
BACKOFF_START = 1.0
BACKOFF_MAX = 60.0

#: The Postgres advisory lock key (a fixed 64-bit integer) the consumer
#: process doing housekeeping holds for the length of one sweep slice or one
#: silence check. Advisory locks are per database, so a replay database's
#: consumers never contend with the live ones.
HOUSEKEEPING_LOCK_KEY = 0x5E1D0_4005E


def consumer_instance_id() -> str:
    """Name this consumer process among the others sharing the database.

    The host name and process id: in a compose replica the host name is
    the container's, and a container restarted in place keeps both, so
    it goes on updating the same last-commit rows.

    Returns:
        ``<hostname>-<pid>``.
    """
    return f"{socket.gethostname()}-{os.getpid()}"


def housekeeping_lock() -> bool:
    """Try to take the housekeeping lock for the current transaction.

    Call it inside ``transaction.atomic``; the lock is released when that
    transaction ends.

    Returns:
        Whether this process holds the lock; ``False`` when another one
        does.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [HOUSEKEEPING_LOCK_KEY])
        return bool(cursor.fetchone()[0])


def utc_now() -> datetime:
    """The current time.

    Returns:
        An aware UTC datetime.
    """
    return datetime.now(UTC)


def qualifying_thresholds(
    settings: Iterable[BrokerSettings],
) -> dict[str, Thresholds]:
    """The thresholds of every enabled qualifying broker.

    Args:
        settings: Every broker's settings.

    Returns:
        Broker name to its cut and threshold.
    """
    found = {}
    for broker in settings:
        limits = broker.thresholds
        if broker.enabled and limits is not None:
            found[broker.name] = limits
    return found


def night_window(
    now: datetime, start_hour: int, end_hour: int
) -> tuple[datetime, datetime] | None:
    """The Rubin night containing a moment, if it falls in one.

    Hours are UTC. When ``start_hour`` is later than ``end_hour`` the night
    crosses midnight; when they are equal every hour is night.

    Args:
        now: An aware moment.
        start_hour: The UTC hour the night starts.
        end_hour: The UTC hour it ends.

    Returns:
        The night's start and end, or ``None`` when ``now`` is daytime.
    """
    now = now.astimezone(UTC)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    one_day = timedelta(days=1)
    if start_hour < end_hour:
        if start_hour <= now.hour < end_hour:
            return day.replace(hour=start_hour), day.replace(hour=end_hour)
        return None
    if now.hour >= start_hour:
        return day.replace(hour=start_hour), (day + one_day).replace(hour=end_hour)
    if now.hour < end_hour:
        return (day - one_day).replace(hour=start_hour), day.replace(hour=end_hour)
    return None


@dataclass
class _Silence:
    """How long one broker has been silent while another delivered.

    Attributes:
        commit: The broker's latest commit when this stretch began; a newer
            commit ends the stretch.
        started: The first check in the stretch at which another broker
            was delivering, or ``None`` before there was one.
        silent: The time between checks, each capped at
            ``DELIVERING_WINDOW``, summed over the checks at which another
            broker was delivering.
        checked: When the stretch was last checked.
    """

    commit: datetime
    started: datetime | None
    silent: timedelta
    checked: datetime


class _Broker:
    """One adapter and what the consumer tracks for it.

    Attributes:
        adapter: The broker's adapter.
        queue: Polled alerts not yet acknowledged, in poll order.
        started: When the consumer started; silence never counts from
            before it.
    """

    def __init__(self, adapter: BrokerAdapter, started: datetime) -> None:
        """Track a broker from the consumer's start.

        Args:
            adapter: The broker's adapter.
            started: When the consumer started.
        """
        self.adapter = adapter
        self.queue: deque[Polled] = deque()
        self.started = started


class IntakeConsumer:
    """The intake loop over a set of broker adapters."""

    def __init__(
        self,
        adapters: Iterable[BrokerAdapter],
        thresholds: Mapping[str, Thresholds],
        intake: IntakeSettings,
        *,
        poll_timeout: float = DEFAULT_POLL_TIMEOUT,
        max_messages: int = DEFAULT_MAX_MESSAGES,
        sweep_interval: timedelta = timedelta(minutes=DEFAULT_SWEEP_MINUTES),
        sweep_time_cap: timedelta = timedelta(seconds=DEFAULT_SWEEP_SECONDS),
        sweep_pause: timedelta = timedelta(seconds=DEFAULT_SWEEP_PAUSE_SECONDS),
        refresh_interval: timedelta = timedelta(minutes=DEFAULT_REFRESH_MINUTES),
        refresh_time_cap: timedelta = timedelta(seconds=DEFAULT_REFRESH_SECONDS),
        heartbeat_interval: timedelta = timedelta(seconds=DEFAULT_HEARTBEAT_SECONDS),
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
        before_cycle: Callable[[], None] | None = None,
        finished: Callable[[], bool] | None = None,
        timer: StageTimer | None = None,
        timing_interval: float = DEFAULT_TIMING_SECONDS,
        idle_wait: Callable[[float], None] | None = None,
        instance: str | None = None,
    ) -> None:
        """Set up the loop; nothing is read until ``run``.

        Args:
            adapters: One adapter per broker to read.
            thresholds: Every enabled qualifying broker's thresholds.
            intake: The silence period and the batch size.
            poll_timeout: How long to wait after a cycle in which no broker
                returned an alert, in seconds; every poll itself is made
                without waiting.
            max_messages: Most alerts taken in one poll.
            sweep_interval: How often to sweep pending detections.
            sweep_time_cap: The most time one slice of a sweep spends.
            sweep_pause: The least time between a sweep's slices.
            refresh_interval: How often to refresh the stored forecast
                comparison.
            refresh_time_cap: The most time one comparison refresh spends.
            heartbeat_interval: How often to record the heartbeat.
            clock: Returns the current aware UTC time; also the commit time
                each alert's intake lag is measured to.
            monotonic: The clock a sweep's slices and pauses are measured on.
            sleep: Waits a number of seconds; by default a wait that
                ``stop`` cuts short.
            before_cycle: Called at the start of every cycle, before the
                sweep; a replay releases its next ordered run here.
            finished: Says whether nothing is left to read; the loop stops
                after a cycle that leaves it ``True``. Live intake never
                finishes.
            timer: Accumulates each intake stage's wall time; pass the one
                the adapters were built with so their stages are counted.
                A timer of the loop's own when omitted.
            timing_interval: Seconds between logged timing summaries, on
                the timer's clock; one is also logged at shutdown.
            idle_wait: Waits up to a number of seconds after a cycle in
                which no broker returned an alert; ``sleep`` when omitted. A
                replay passes a wait that ends when its next message is due.
            instance: This consumer's name in the shared last-commit
                record; ``consumer_instance_id()`` when omitted.
        """
        self._adapters = list(adapters)
        self._thresholds = dict(thresholds)
        self._silence = timedelta(minutes=intake.silence_minutes)
        self._poll_timeout = poll_timeout
        self._max_messages = max_messages
        self._batch_size = intake.batch_size
        self._sweep_interval = sweep_interval
        self._sweep_time_cap = sweep_time_cap
        self._sweep_pause = sweep_pause
        self._monotonic = monotonic
        self._refresh_interval = refresh_interval
        self._refresh_time_cap = refresh_time_cap
        self._heartbeat_interval = heartbeat_interval
        self._next_heartbeat: datetime | None = None
        self._silences: dict[str, _Silence] = {}
        self._clock = clock
        self._stopping = threading.Event()
        self._sleep = sleep or (lambda seconds: self._stopping.wait(seconds))
        self._idle_wait = idle_wait or self._sleep
        self._backoff = BACKOFF_START
        self._unsaved_gaps: list[StreamGapReport] = []
        self._next_sweep: datetime | None = None
        self._sweep_left: Sequence[int] = ()
        self._sweep_started = datetime.min.replace(tzinfo=UTC)
        self._next_slice = 0.0
        self._next_refresh: datetime | None = None
        self._baselined = False
        self._before_cycle = before_cycle
        self._finished = finished
        self._timer = timer or StageTimer()
        self._timing_interval = timing_interval
        self._instance = instance or consumer_instance_id()

    def stop(self) -> None:
        """Stop after the batch in hand; safe to call from a signal handler."""
        self._stopping.set()

    @property
    def stopping(self) -> bool:
        """Whether ``stop`` has been called.

        Returns:
            ``True`` once a stop was asked for.
        """
        return self._stopping.is_set()

    def run(self) -> None:
        """Consume until stopped or finished, then close every adapter.

        Raises:
            KeyError: If a qualifying broker has no thresholds.
        """
        brokers = [_Broker(adapter, self._clock()) for adapter in self._adapters]
        self._timer.restart()
        if not brokers:
            logger.warning("No broker is enabled; only sweeping pending detections")
        try:
            while not self.stopping:
                if self._before_cycle is not None:
                    self._before_cycle()
                taken = self._cycle(brokers)
                if taken is None:
                    self._back_off()
                    continue
                self._backoff = BACKOFF_START
                self._timer.log_if_due(self._timing_interval)
                if self._finished is not None and self._finished():
                    break
                if not taken and not self.stopping:
                    with self._timer.stage(Stage.POLL_WAIT):
                        self._idle_wait(self._poll_timeout)
        finally:
            for broker in brokers:
                try:
                    broker.adapter.close()
                except Exception:  # closing one must not keep others open
                    logger.exception("Closing %s failed", broker.adapter.name)
            self._timer.log_summary()
        logger.info("Consumer stopped")

    def _cycle(self, brokers: list[_Broker]) -> int | None:
        """Record baselines, sweep and refresh the comparison if due, store
        gaps, read each broker once, record the heartbeat, check silence.

        The heartbeat is recorded only once every broker's batches in the
        cycle are committed, so a batch that fails on every attempt lets its
        age grow while intake stalls.

        Each broker is polled without waiting, unless alerts it returned
        earlier are still queued (a database error left them unacknowledged):
        those are handled first, and it is not polled again until they are.

        Args:
            brokers: Every broker read.

        Returns:
            How many alerts the cycle had to handle, polled or still queued;
            ``None`` when a database error stopped the cycle.
        """
        if (
            not self._record_baselines(brokers)
            or not self._sweep_if_due()
            or not self._refresh_if_due()
            or not self._store_gaps()
        ):
            return None
        taken = 0
        for broker in brokers:
            if self.stopping:
                return taken
            if not broker.queue:
                polled = broker.adapter.poll(0.0, self._max_messages)
                self._unsaved_gaps.extend(broker.adapter.gaps())
                broker.queue.extend(polled)
            taken += len(broker.queue)
            if not self._drain(broker):
                return None
        self._beat_if_due()
        if not self._check_silence(brokers) or not self._store_gaps():
            return None
        return taken

    def _drain(self, broker: _Broker) -> bool:
        """Handle a broker's queued alerts in batches, in order.

        Each batch is up to the batch size of the queue's first alerts. It
        is acknowledged once its work is committed, and then leaves the
        queue. A stop asked for while a batch is in hand takes effect after
        that batch is acknowledged.

        Args:
            broker: The broker whose queue to work through.

        Returns:
            ``False`` when a database error rolled back the batch in hand; it
            stays queued, unacknowledged.
        """
        while broker.queue and not self.stopping:
            batch = list(itertools.islice(broker.queue, self._batch_size))
            with self._timer.stage(Stage.DATABASE):
                handled = self._handle(batch)
            if not handled:
                return False
            broker.adapter.ack(batch)
            for _ in batch:
                broker.queue.popleft()
                self._timer.count_alert()
        return True

    def _handle(self, batch: list[Polled]) -> bool:
        """Store what a batch of polled alerts causes, in one transaction.

        Args:
            batch: Consecutive polled alerts from one broker.

        Returns:
            Whether the batch is committed and may be acknowledged.
        """
        result = process_batch(
            [polled.outcome for polled in batch],
            self._thresholds,
            clock=self._clock,
            instance=self._instance,
        )
        if not result.acknowledge:
            self._reset_connection()
        return result.acknowledge

    def _record_baselines(self, brokers: list[_Broker]) -> bool:
        """Give each broker no instance has committed a last-commit time, once.

        The broker-silence gauge is read from the last-commit record, so a
        broker that has never committed would have no series and could never
        be reported silent. Its baseline is this consumer's start, the same
        floor the consumer's own silence check uses.

        Args:
            brokers: Every broker read.

        Returns:
            ``False`` when a database error kept the baselines unrecorded;
            they are tried again on the next cycle.
        """
        if self._baselined or not brokers:
            return True
        try:
            with transaction.atomic():
                ConsumerLastCommit.baseline(
                    [broker.adapter.name for broker in brokers],
                    self._instance,
                    min(broker.started for broker in brokers),
                )
        except DatabaseError:
            logger.exception("Database error recording broker baselines")
            self._reset_connection()
            return False
        self._baselined = True
        return True

    def _beat_if_due(self) -> None:
        """Record this consumer's heartbeat after its first cycle whose
        batches all committed, and every interval after that.

        A database error is logged and the heartbeat is tried again on the
        next cycle; it never stops the cycle, since intake has its own
        outage handling.
        """
        now = self._clock()
        if self._next_heartbeat is not None and now < self._next_heartbeat:
            return
        try:
            with transaction.atomic():
                ConsumerHeartbeat.beat(self._instance, now)
        except DatabaseError:
            logger.exception("Database error recording the consumer heartbeat")
            self._reset_connection()
            return
        self._next_heartbeat = now + self._heartbeat_interval

    def _sweep_if_due(self) -> bool:
        """Sweep pending detections at start and every sweep interval.

        A sweep is done in slices, at most one a cycle, each stopping at the
        time cap; the next one waits for the pause to pass while the cycles
        between go on reading brokers. Each slice runs in its own transaction
        holding the housekeeping lock, so an error undoes only that slice.
        Every slice judges expiry at the time the sweep started, so slicing
        does not change which detections a sweep closes.
        When another process holds the lock, or the slice conflicts with
        another process's writes, it is skipped and tried again on the next
        cycle. A sweep that outlasts the interval is followed at once by the
        next.

        Returns:
            ``False`` when a database error stopped the slice; it is retried
            on the next cycle.
        """
        now = self._clock()
        starting = not self._sweep_left
        if starting:
            if self._next_sweep is not None and now < self._next_sweep:
                return True
            self._sweep_started = now
        elif self._monotonic() < self._next_slice:
            return True
        try:
            with transaction.atomic():
                if not housekeeping_lock():
                    logger.debug("Another consumer holds housekeeping; no sweep")
                    return True
                result = sweep_pending(
                    self._sweep_started,
                    self._sweep_left,
                    self._sweep_time_cap,
                    self._monotonic,
                )
        except DatabaseError as error:
            if is_concurrency_conflict(error):
                logger.warning("Sweep conflicted with another consumer; retrying")
                return True
            logger.exception("Database error sweeping pending detections")
            self._reset_connection()
            return False
        self._sweep_left = result.left
        self._next_slice = self._monotonic() + self._sweep_pause.total_seconds()
        if starting:
            self._next_sweep = now + self._sweep_interval
        return True

    def _refresh_if_due(self) -> bool:
        """Refresh the stored forecast comparison at start and every interval.

        The refresh holds its own lock, so another consumer refreshing never
        delays this one's sweep or silence check; when another holds it the
        refresh is skipped until the next interval. Each refresh stops taking
        new objects at its time cap, leaving the rest for the next. A database
        error in the refresh is logged and the refresh waits for the next
        interval, so a fault in the comparison never stops intake; an outage
        that also affects intake is handled by intake's own backoff.

        Returns:
            ``True``; the refresh never stops the cycle.
        """
        now = self._clock()
        if self._next_refresh is not None and now < self._next_refresh:
            return True
        try:
            refresh_comparison(now, self._refresh_time_cap)
        except DatabaseError as error:
            if is_concurrency_conflict(error):
                logger.warning(
                    "Comparison refresh conflicted with another process; retrying"
                )
                return True
            logger.exception("Database error refreshing the forecast comparison")
            self._reset_connection()
        self._next_refresh = now + self._refresh_interval
        return True

    def _store_gaps(self) -> bool:
        """Store the gaps reported but not yet stored.

        Returns:
            ``False`` when a database error kept some unstored; they are
            retried on the next cycle.
        """
        while self._unsaved_gaps:
            report = self._unsaved_gaps[0]
            if not self._store_gap(report):
                return False
            self._unsaved_gaps.pop(0)
        return True

    def _store_gap(self, report: StreamGapReport) -> bool:
        """Store one stream gap.

        Args:
            report: The gap.

        Returns:
            Whether it was stored.
        """
        try:
            with transaction.atomic():
                self._create_gap(report)
        except DatabaseError:
            logger.exception("Database error storing a %s stream gap", report.broker)
            self._reset_connection()
            return False
        return True

    @staticmethod
    def _create_gap(report: StreamGapReport) -> None:
        """Insert one stream gap and log it.

        Args:
            report: The gap.
        """
        StreamGap.objects.create(
            broker=report.broker,
            started_at=report.started_at,
            ended_at=report.ended_at,
            kind=StreamGap.Kind(report.kind.value),
        )
        logger.warning(
            "%s: %s gap from %s to %s",
            report.broker,
            report.kind.value,
            report.started_at.isoformat(),
            report.ended_at.isoformat(),
        )

    def _check_silence(self, brokers: list[_Broker]) -> bool:
        """Record a suspected gap for each broker silent too long while
        another delivers.

        A broker's silence adds up only over checks at which another broker
        is delivering (see ``_silent_brokers``), so the first broker to wake
        does not make a later one a gap, and when every broker is quiet, as
        when Rubin is not sending, nothing is recorded. Each silent stretch
        is recorded once, ending when the silence was detected: a stretch
        that already has a suspected gap ending inside it is not recorded
        again. Gaps are written in one
        transaction holding the housekeeping lock, skipped for the cycle when
        another process holds it.

        Args:
            brokers: Every broker read.

        Returns:
            ``False`` when a database error kept a gap unstored; the check
            runs again on the next cycle.
        """
        now = self._clock()
        if not brokers:
            return True
        names = [broker.adapter.name for broker in brokers]
        try:
            silent = self._silent_brokers(
                brokers, ConsumerLastCommit.latest(names), now
            )
            if not silent:
                return True
            with transaction.atomic():
                if not housekeeping_lock():
                    return True
                for name, silent_since in silent:
                    if StreamGap.objects.filter(
                        broker=name,
                        kind=StreamGap.Kind.SUSPECTED,
                        ended_at__gt=silent_since,
                    ).exists():
                        continue
                    self._create_gap(
                        StreamGapReport(
                            broker=name,
                            started_at=silent_since,
                            ended_at=now,
                            kind=GapKind.SUSPECTED,
                        )
                    )
        except DatabaseError as error:
            if is_concurrency_conflict(error):
                logger.warning("Silence check conflicted with another consumer")
                return True
            logger.exception("Database error checking broker silence")
            self._reset_connection()
            return False
        return True

    def _silent_brokers(
        self, brokers: list[_Broker], latest: dict[str, datetime], now: datetime
    ) -> list[tuple[str, datetime]]:
        """Find the brokers silent too long while another delivers.

        Another broker is delivering at a check when it committed within
        ``DELIVERING_WINDOW``. A broker's silence is the time between checks,
        each capped at ``DELIVERING_WINDOW`` so one long wait (an outage or a
        stalled batch) cannot count as an hour, summed over the checks at
        which another broker was delivering, since
        its own latest commit (not counting from before this consumer
        started). Time when no broker delivers, as when Rubin pauses or the
        night ends, adds nothing, and a lull in a sparse stream does not
        restart the count. A new commit from the broker ends its stretch.

        Args:
            brokers: Every broker read.
            latest: Each broker's latest commit across every instance.
            now: The time of the check.

        Returns:
            Each broker silent for longer than the silence period, with the
            first check of its stretch at which another was delivering.
        """
        silent: list[tuple[str, datetime]] = []
        for broker in brokers:
            name = broker.adapter.name
            commit = max(latest.get(name, broker.started), broker.started)
            others_delivering = any(
                now - committed < DELIVERING_WINDOW
                for other, committed in latest.items()
                if other != name
            )
            stretch = self._silences.get(name)
            if stretch is None or stretch.commit != commit:
                self._silences[name] = _Silence(
                    commit=commit,
                    started=now if others_delivering else None,
                    silent=timedelta(0),
                    checked=now,
                )
                continue
            if others_delivering:
                if stretch.started is None:
                    stretch.started = now
                else:
                    stretch.silent += min(now - stretch.checked, DELIVERING_WINDOW)
            stretch.checked = now
            if stretch.silent > self._silence:
                silent.append((name, stretch.started))
        return silent

    def _back_off(self) -> None:
        """Wait after a database error, longer each time up to a limit."""
        logger.warning("Database unavailable; retrying in %.0f s", self._backoff)
        self._sleep(self._backoff)
        self._backoff = min(self._backoff * 2, BACKOFF_MAX)

    @staticmethod
    def _reset_connection() -> None:
        """Drop a broken database connection so the next query reconnects.

        Inside a transaction (as under a test case) the connection is left
        alone: closing it there would end the transaction.
        """
        if not connection.in_atomic_block:
            connection.close_if_unusable_or_obsolete()


class Command(BaseCommand):
    """Consume broker alerts until stopped."""

    help = (
        "Read every enabled broker's alerts, store them, and record each "
        "detection owed; stop cleanly on SIGTERM."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        """Add the polling and sweep options.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument(
            "--poll-timeout",
            type=float,
            default=DEFAULT_POLL_TIMEOUT,
            help=(
                "Seconds to wait after a cycle in which no broker returned "
                "an alert; brokers are always polled without waiting."
            ),
        )
        parser.add_argument(
            "--max-messages",
            type=int,
            default=DEFAULT_MAX_MESSAGES,
            help="Most alerts taken from one broker in one poll.",
        )
        parser.add_argument(
            "--sweep-minutes",
            type=float,
            default=DEFAULT_SWEEP_MINUTES,
            help="Minutes between sweeps of pending detections.",
        )
        parser.add_argument(
            "--sweep-seconds",
            type=float,
            default=DEFAULT_SWEEP_SECONDS,
            help="Most seconds one slice of a sweep spends before intake goes on.",
        )
        parser.add_argument(
            "--sweep-pause-seconds",
            type=float,
            default=DEFAULT_SWEEP_PAUSE_SECONDS,
            help="Least seconds between the slices of one sweep.",
        )
        parser.add_argument(
            "--comparison-refresh-minutes",
            type=float,
            default=DEFAULT_REFRESH_MINUTES,
            help="Minutes between refreshes of the stored forecast comparison.",
        )
        parser.add_argument(
            "--comparison-refresh-seconds",
            type=float,
            default=DEFAULT_REFRESH_SECONDS,
            help="Most seconds one comparison refresh spends.",
        )
        parser.add_argument(
            "--timing-seconds",
            type=float,
            default=DEFAULT_TIMING_SECONDS,
            help="Seconds between logged summaries of time spent per intake stage.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Connect to the brokers and consume until stopped.

        Args:
            *args: Unused.
            **options: The parsed options.

        Raises:
            CommandError: If ``SELDON_CONSUMER_PROCESSES`` is invalid; nothing
                is read.
        """
        try:
            processes = get_consumer_settings().processes
        except ValidationError as error:
            raise CommandError(f"Invalid SELDON_CONSUMER_PROCESSES: {error}")
        instance = consumer_instance_id()
        logger.info(
            "Consumer instance %s, configured for %d process(es)", instance, processes
        )

        broker_settings = load_broker_settings()
        intake = get_intake_settings()
        thresholds = qualifying_thresholds(broker_settings)
        timer = StageTimer()
        consumer = IntakeConsumer(
            build_adapters(broker_settings, timer=timer),
            thresholds,
            intake,
            poll_timeout=options["poll_timeout"],
            max_messages=options["max_messages"],
            sweep_interval=timedelta(minutes=options["sweep_minutes"]),
            sweep_time_cap=timedelta(seconds=options["sweep_seconds"]),
            sweep_pause=timedelta(seconds=options["sweep_pause_seconds"]),
            refresh_interval=timedelta(minutes=options["comparison_refresh_minutes"]),
            refresh_time_cap=timedelta(seconds=options["comparison_refresh_seconds"]),
            timer=timer,
            timing_interval=options["timing_seconds"],
            instance=instance,
        )

        def on_signal(signum: int, frame: FrameType | None) -> None:
            """Ask the consumer to stop after the batch in hand."""
            logger.info("Received %s; stopping", signal.Signals(signum).name)
            consumer.stop()

        previous = {
            signum: signal.signal(signum, on_signal)
            for signum in (signal.SIGTERM, signal.SIGINT)
        }
        try:
            consumer.run()
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
