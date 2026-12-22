---
title: A consumer housekeeping step for derived data must not stop intake when it fails
date: 2026-12-08
last_updated: 2026-12-22
category: broker-intake
module: broker-intake
problem_type: design_pattern
component: background_job
applies_when:
  - "Adding a periodic step to IntakeConsumer._cycle that maintains derived or read-model data"
  - "Copying the error handling of _sweep_if_due or _check_silence into a new consumer step"
  - "A consumer step can raise a DatabaseError that only concerns its own tables"
tags: [intake, consumer, housekeeping, comparison, refresh, error-handling, backoff, read-model]
---

# A consumer housekeeping step for derived data must not stop intake when it fails

## Context

The forecast comparison for issue #26 moved from per-request computation to stored rows that a refresh keeps current. The refresh runs as a step of the alert consumer's loop, next to the pending sweep and the silence check (`IntakeConsumer._refresh_if_due` in `app/seldon/management/commands/consume_alerts.py`, calling `refresh_comparison` in `app/seldon/comparison/refresh.py`). The work landed in scimma/seldon-service#31 and was released in 0.2.2.

The plan told the implementer to copy `_sweep_if_due`'s scheduling and error handling. That handler returns `False` on any database error that is not a concurrency conflict, and `IntakeConsumer._cycle` treats a `False` from any of its leading steps as a failed cycle: it returns before polling a single broker, and `run` backs off from 1 s up to 60 s and tries the whole cycle again. For the sweep that is right, because the sweep writes the same intake tables the cycle is about to write, so its database error is intake's database error.

Code review (a reliability reviewer and an independent cross-model reviewer) found that the copied policy is wrong for a step that maintains derived data. A database error confined to the comparison tables, such as a constraint or data error in one object's stored rows, would fail every cycle, so the consumer would stop polling brokers while intake's own tables were perfectly usable. One broken read model would halt live alert intake.

## Guidance

Give a housekeeping step its error policy from what it writes, not from its neighbour's code:

- A step that writes intake's own state (the pending sweep, stored stream gaps) may fail the cycle: if it cannot write, intake cannot either.
- A step that maintains derived data (the comparison refresh, or any future cache kept in the loop) logs a database error, resets the connection, schedules its next attempt for the next interval, and returns `True` so the cycle goes on to poll brokers. A real outage still stops intake, because intake's own writes then fail, `_drain` fails the cycle, and `run` backs off as before.
- This applies only to derived work that belongs in the consumer loop at all. Work that cannot be split under a short time cap belongs outside it: the stored Nights summaries (scimma/seldon-service#52, release 0.6.0) are written by the `summarize_nights` command, run as a CronJob under its own advisory lock, so neither its run time nor its failures touch `_cycle`. The reasoning is recorded as KD2 in `docs/plans/2026-12-18-0449-fix-nights-summary-snapshots-plan.md`.

The comparison refresh now does this (`_refresh_if_due`, the `except DatabaseError` branch: log, `self._reset_connection()`, set `self._next_refresh`, return `True`). The test `test_database_error_in_refresh_does_not_stop_intake` in `app/seldon/tests/test_consume_alerts.py` holds it for that step: it makes the refresh raise and checks that the refresh is not retried every cycle and that the outage backoff never starts.

The same review found a second form of the same mistake: the refresh's time cap was measured from before its change-detection scan, so once the scan alone took longer than the cap no object would ever be refreshed. The cap now counts only object work (`_refresh` in `refresh.py` starts its clock after the scan and logs a scan that overran). A capped step must be able to make progress every time it runs.

## Why This Matters

The intake consumer is the one process that must keep reading brokers through the night; everything else (forecasts, reports, the comparison page) is downstream of it. A derived-data step is optional by definition: a stale comparison costs a reader some freshness, while a stopped consumer loses the night's alerts once broker retention passes. Copying a neighbour's handler is the natural move when adding a step, and the intake-state steps (baselines, the sweep, gap storage, the silence check) all fail the cycle, so a step copied from one of them inherits the wrong policy unless its author asks what the step writes. The heartbeat (scimma/seldon-service#41) is the other exception: it never fails the cycle, since intake has its own outage handling.

## When to Apply

- Adding any new step to `IntakeConsumer._cycle`.
- Changing the error handling of an existing step.
- Reviewing a step whose failure would only make some derived view stale.

## Examples

The handler the plan prescribed, copied from the sweep, failed the cycle:

```python
except DatabaseError as error:
    if is_concurrency_conflict(error):
        ...
        return True
    logger.exception("Database error refreshing the forecast comparison")
    self._reset_connection()
    return False          # _cycle returns before polling any broker
```

The handler for a derived-data step lets intake continue:

```python
except DatabaseError as error:
    if is_concurrency_conflict(error):
        ...
        return True
    logger.exception("Database error refreshing the forecast comparison")
    self._reset_connection()
self._next_refresh = now + self._refresh_interval
return True
```

Related: `consumer-tests-need-a-fixed-clock.md` in this directory covers why consumer restart tests must give `IntakeConsumer` the alerts' own clock, so the startup sweep of pending detections does not depend on the day the test runs.
