---
title: A time-capped step in the consumer loop also needs a pause between slices
date: 2026-12-26
category: broker-intake
module: broker-intake
problem_type: design_pattern
component: background_job
severity: medium
applies_when:
  - "Splitting long work in IntakeConsumer._cycle into time-capped slices"
  - "Choosing the time cap or the pause of a consumer housekeeping step"
  - "Intake falls behind while a housekeeping step has a backlog"
tags: [intake, consumer, housekeeping, sweep, time-cap, pause, throughput, kafka]
---

# A time-capped step in the consumer loop also needs a pause between slices

## Context

The hourly pending sweep ran to completion before any broker was polled, and a large one outlasted Kafka's 5-minute poll limit (scimma/seldon-service#63). The first proposed fix capped the sweep at a few seconds and ran the next slice on the next cycle. That keeps the consumer in its Kafka groups, but on a busy night intake would still have fallen behind.

## Guidance

Set two numbers for work that is split across cycles of `IntakeConsumer._cycle`:

- **The time cap** bounds how long one slice delays the next poll.
- **The pause** between slices bounds the step's share of the loop, which is about cap / (cap + pause) while it has a backlog.

Then check that the rest of the loop still covers the busiest hour's alert rate. A cap with no pause makes the share depend on how long a cycle's intake takes, and a cycle handles a limited number of alerts (`DEFAULT_MAX_MESSAGES` per broker).

Do work that is repeated per slice once per run instead. The sweep finds its expired objects once and carries the list between slices, because that scan alone took 1.4 s on DEV.

## Why This Matters

The estimate for the sweep, from DEV's 2026-12-25 night:

| | Intake during a sweep |
|---|---|
| Needed in the busiest hour | 53 alerts/s on average |
| 5 s slice and 1.4 s scan in every cycle | about 33 alerts/s |
| 2 s slice, then a 10 s pause | about 83% of the loop's time, so about 90 alerts/s |

A full cycle was taken as 300 alerts in about 2.7 s. The failure would have been easy to miss: no Kafka warning, only lag that grows while the backlog lasts.

The cost is a longer run. The first sweep on DEV with the pause took about 5 minutes for 53 s of work, so check that the largest backlog still finishes in time.

## When to Apply

- Adding or changing a step in `_cycle` whose backlog can last more than one slice. The sweep's values are `DEFAULT_SWEEP_SECONDS` and `DEFAULT_SWEEP_PAUSE_SECONDS` in `app/seldon/management/commands/consume_alerts.py`.
- A step that runs on an interval and leaves the rest for the next interval, like the comparison refresh, already has a pause.

## Related

- `consumer-housekeeping-for-derived-data-must-not-stop-intake.md`: which errors may stop the cycle, and why a capped step must make progress every time it runs.
- scimma/seldon-service#75: the fix.
