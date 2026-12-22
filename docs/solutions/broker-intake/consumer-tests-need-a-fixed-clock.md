---
title: Consumer tests with fixed alert times must give IntakeConsumer the same clock
date: 2026-12-06
last_updated: 2026-12-22
category: broker-intake
module: broker-intake
problem_type: test_failure
component: testing_framework
symptoms:
  - "A consumer test that passed when written fails every day from about a week later, with no code change"
  - "test_redelivered_skips_are_stored_and_counted_once: lag_count_total() is 4, expected 3, after the redelivery"
root_cause: test_isolation
resolution_type: test_fix
severity: low
tags: [intake, consumer, sweep, pending, clock, fakeclock, time-bomb, intake-lag]
---

# Consumer tests with fixed alert times must give IntakeConsumer the same clock

## Problem
`BatchIntakeTests.test_redelivered_skips_are_stored_and_counted_once` in
`app/seldon/tests/test_consume_alerts.py` was added on 2026-11-15 and began
failing on its own once the date passed 2026-11-20. The test stamps its alerts
with the fixed time `RECEIVED` (2026-11-13 01:00 UTC) but built both of its
`IntakeConsumer`s without a `clock`, so they ran on the wall clock.

## Symptoms
- The intake-lag record counts four alerts for a three-alert batch after a
  crash and redelivery (`AssertionError: 4 != 3`).
- The skip table is unchanged (two rows) and the batch commits once, so the
  extra count looks like a double-counted skip, but it is not.
- It fails alone, in the full suite, and on every image built after the date
  passed, including the released 0.1.0.

## What Didn't Work
- The first hypothesis was that the delivery the database refuses (band name
  longer than the column) was counted twice, once as a delivery and once as a
  skip. The engine rules that out: `_process_one` in
  `app/seldon/intake/engine.py` counts a delivery only when `_process` reports
  it newly stored, and a skip only when `record_intake_skip` stores a new row,
  and the refused delivery's savepoint takes the delivery path out.
- Test-order leakage: the test fails identically when run alone.

What settled it was a probe: at the start of the redelivery the Babamul
delivery stored in the first pass was gone, while both skip rows remained.

## Solution
Give both consumers a clock at the alerts' own time, and assert that the
delivery row stored before the crash is the one still there afterwards:

```python
clock = FakeClock(RECEIVED)
...
IntakeConsumer([crashing], THRESHOLDS, intake(), poll_timeout=0.0, clock=clock).run()
stored = list(StoredDelivery.objects.values_list("pk", flat=True))
...
restarted = IntakeConsumer([adapter], THRESHOLDS, intake(), poll_timeout=0.0, clock=clock)
...
self.assertEqual(list(StoredDelivery.objects.values_list("pk", flat=True)), stored)
```

The primary-key comparison matters: a count of deliveries stays 1 even when
the row was deleted and stored again, so only the key shows the loss.
The fix landed in scimma/seldon-service#21.

## Why This Works
- `IntakeConsumer.__init__` in
  `app/seldon/management/commands/consume_alerts.py` defaults `clock` to
  `utc_now`, the wall clock.
- Each loop of `IntakeConsumer.run()` runs `_cycle`, which calls `_sweep_if_due`
  before polling any broker. The first call always sweeps once it takes the
  housekeeping lock, which a lone test consumer always gets: it runs
  `sweep_pending(now)` with `now = self._clock()`.
- `sweep_pending` in `app/seldon/intake/engine.py` discards every pending
  detection first delivered at or before `now - PENDING_HOLD` (seven days),
  together with its deliveries.
- A Babamul delivery has the full-stream role, so it never qualifies its
  object and its detection stays pending.

So once the wall clock is seven days past the test's fixed `received_at`, the
restarted consumer's startup sweep deletes the delivery the crashed run
stored; the redelivery stores it again, `_record_delivery` reports it newly
stored, and the lag record counts it a second time. With the consumers'
clock at `RECEIVED`, the sweep's cutoff is a week before the alerts and keeps
them, whatever day the test runs.

The production behavior is correct: a redelivery that arrives after the sweep
discarded the alert really is new work. Kafka redelivers seconds after a
crash, not days.

## Prevention
- A consumer test whose alerts carry fixed times passes `clock=FakeClock(...)`
  at those times to every `IntakeConsumer` it builds, as the restart tests
  later in `test_consume_alerts.py` already do. This matters most when the
  test restarts a consumer after storing a pending (non-qualifying) delivery,
  because the restart sweeps first. A single-run consumer sweeps before it
  stores anything, and owed detections are never swept, which is why the
  sibling restart test with Lasair alerts never failed.
- A test that passes now is not evidence for this class: it fails only after
  the fixed date ages past the seven-day hold. When reviewing a consumer test,
  check every `IntakeConsumer(...)` for a `clock` argument.
- Recommended check, not written: a test that fails when any `IntakeConsumer`
  is built in `app/seldon/tests/` without `clock=`. It would first need the
  existing single-run constructions to pass a clock (or an exemption list),
  which this fix did not take on.

## Related Issues
- `docs/solutions/broker-intake/lsst-broker-alert-fields.md` covers the
  brokers' roles and why Babamul is read as a full stream.
