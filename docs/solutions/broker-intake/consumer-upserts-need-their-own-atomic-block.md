---
title: A consumer step's upsert needs its own atomic block, or outage tests hang
date: 2026-12-16
category: broker-intake
module: broker-intake
problem_type: test_failure
component: testing_framework
symptoms:
  - "A consumer test that injects a database outage never finishes; the runner prints nothing and no test fails"
  - "pg_stat_activity shows the test connection idle in transaction while Python spins"
  - "A stack dump shows the loop retrying the same step and logging DatabaseError on every cycle"
root_cause: test_isolation
resolution_type: code_fix
severity: medium
framework_version: django 5.2.6
tags: [consumer, tests, database-outage, transaction, savepoint, bulk-create, upsert, hang]
---

# A consumer step's upsert needs its own atomic block, or outage tests hang

## Problem

Adding the consumer heartbeat (scimma/seldon-service#41) made `test_baseline_is_retried_after_a_database_error` in `app/seldon/tests/test_consume_alerts.py` hang forever. The heartbeat write was a `ConsumerHeartbeat.beat(...)` upsert, called with a `try`/`except DatabaseError` but no `transaction.atomic()` of its own.

## Symptoms

- The test run printed nothing and never ended. It looked like a deadlock, but Postgres showed the test connection `idle in transaction` and waiting on the client.
- `timeout -s ABRT` with `python -X faulthandler` showed the stack inside the step's `logger.exception(...)`, called again on every loop cycle.

## What Didn't Work

- Reading the test's outage switch for the bug. The injected outage was turned off on the first backoff as designed; queries kept failing for a different reason.

## Solution

Wrap the upsert in its own `transaction.atomic()` inside the `try`, as `_beat_if_due` in `app/seldon/management/commands/consume_alerts.py` now does:

```python
try:
    with transaction.atomic():
        ConsumerHeartbeat.beat(self._instance, now)
except DatabaseError:
    logger.exception("Database error recording the consumer heartbeat")
    self._reset_connection()
    return
```

## Why This Works

`QuerySet.bulk_create` opens `transaction.atomic(using=self.db, savepoint=False)` (Django 5.2.6). The model upserts here (`ConsumerHeartbeat.beat`, `ConsumerLastCommit.record`, `ConsumerLastCommit.baseline`) all use `bulk_create`. Under Django's `TestCase` every test already runs inside an outer atomic block, so that inner block has no savepoint to roll back to. When the injected failure raises inside it, Django marks the whole test transaction as needing rollback, and every later query raises `TransactionManagementError`, a `DatabaseError` subclass. The consumer's outage handling catches that and retries, which fails the same way, so the loop never ends.

In production the consumer runs in autocommit, the inner block is the outermost transaction and simply rolls back, so the missing wrapper is invisible there. Giving the step its own `transaction.atomic()` creates a savepoint under a test (and a real transaction in production), so a failure rolls back only that step and the connection stays usable.

## Prevention

- Any consumer step that writes and catches `DatabaseError` itself (housekeeping, heartbeats, baselines) runs its writes inside its own `transaction.atomic()`, the way `_sweep_if_due` and `_check_silence` already do.
- If a consumer test hangs with no output, get a stack with `timeout -s ABRT <secs> python -X faulthandler -u manage.py test ...` before reading code; the dump names the looping step. Delete the core file it leaves in `app/`.

## Related Issues

- scimma/seldon-service#41
- `docs/solutions/broker-intake/consumer-housekeeping-for-derived-data-must-not-stop-intake.md` (the error policy such a step follows)
