---
title: Broker silence must count only while another broker is delivering
date: 2026-12-16
last_updated: 2026-12-19
category: broker-intake
module: broker-intake
problem_type: logic_error
component: background_job
symptoms:
  - "SeldonBrokerSilent fired for every broker on every DEV night, and all night when Rubin sent nothing"
  - "The consumer recorded suspected stream gaps for all three brokers at 23:00 UTC every night"
  - "Suspected gaps appeared after Rubin's last burst of the night and in pauses between bursts"
  - "Suspected gaps and SeldonBrokerSilent for Fink and Lasair for hours after Rubin stopped, while Babamul worked through a backlog"
root_cause: logic_error
resolution_type: code_fix
severity: high
related_components: [observability, messaging]
tags: [intake, consumer, stream-gap, broker-silence, heartbeat, alerting, night-window, rubin, backlog, throughput]
---

# Broker silence must count only while another broker is delivering

## Problem

The consumer's suspected-gap check and the `SeldonBrokerSilent` alert treated any broker that committed nothing for longer than the silence period (60 minutes by default) inside a fixed 23:00 to 11:00 UTC night window as a gap. Rubin delivers at shifting times and sometimes not at all, so every broker looked silent whenever Rubin was quiet. The alerts carried no signal, and a real outage would have looked like the nightly noise. Issue: scimma/seldon-service#29. The fix landed in scimma/seldon-service#41 and was released in 0.3.1.

## Symptoms

- On DEV, the consumer recorded 40 suspected gaps in 8 nights (2026-12-06 to 2026-12-14), none a real broker failure.
- On 2026-12-09 to 2026-12-12 the alert fired for all brokers for the whole window. The SCiMMA crossmatch service, which reads four brokers independently, counted 0 Rubin objects on those nights: Rubin sent nothing.
- Rubin's delivery hours moved by hours from night to night (02:36 to 08:21 UTC on 12-08, about 07:20 to 08:05 on 12-09 and 12-14), so no fixed window fits.

## What Didn't Work

- **Narrowing the window.** The delivery hours move too much between nights, and a window still fires in weather pauses and on nights off.
- **Measuring silence from a remembered "others began delivering" time, forgotten when no other broker committed within 10 minutes.** Rubin delivers in bursts roughly an hour apart, and filtered streams such as Lasair commit sparsely. Each lull of more than 10 minutes restarted a dead broker's 60-minute count, so the gap was never recorded.
- **Keeping that remembered time across lulls up to the silence period.** Lulls of 60 to 70 minutes, seen on DEV on 2026-12-08, still restarted it. And a short all-quiet pause, under the silence period, counted as silence, so a broker that woke 30 minutes after another following a pause was recorded as a gap.
- **Using deliveries as a stand-in for commits when checking a design against history.** Lasair commits for alerts it skips as well as ones it stores. A replay on delivery times showed Lasair gaps that its commit times disprove.

## Solution

`_silent_brokers` in `app/seldon/management/commands/consume_alerts.py` keeps, per broker and per consumer process, a stretch that starts at the broker's latest commit (across all consumer instances). At each check:

- another broker counts as delivering when it committed within `DELIVERING_WINDOW` (10 minutes);
- only then is the time since the previous check added to the stretch's silence, capped at `DELIVERING_WINDOW`, so one long wait between checks (a database outage, a stalled batch, a replay clock jump) cannot count as an hour;
- the broker's own new commit starts a new stretch;
- a gap is recorded when the summed silence passes the silence period, starting at the stretch's first delivering check.

All brokers quiet at once adds nothing, which is what removes the nightly noise. Because the old rule was also the only dead-consumer detector, the change adds a `ConsumerHeartbeat` row per consumer instance and the `seldon_consumer_heartbeat_age_seconds` gauge. `_cycle` writes the heartbeat only after every broker's batches in the cycle have committed, so a batch that fails on every retry lets it age instead of reporting a live consumer.

The tests in `app/seldon/tests/test_consume_alerts.py` pin each part: `test_silence_while_no_broker_delivers_records_no_gap`, `test_broker_starting_after_another_records_no_gap`, `test_broker_quiet_after_the_others_stop_records_no_gap`, `test_sparse_deliveries_keep_a_dead_brokers_silence_running`, `test_lulls_longer_than_the_silence_period_do_not_restart_it`, `test_late_broker_after_a_pause_records_no_gap`, `test_a_long_wait_between_checks_adds_at_most_the_window`, and `test_heartbeat_ages_while_every_batch_fails`.

## Why This Works

"One broker quiet while others deliver" is the observable that separates a broker or partition failure from Rubin not sending. Summing silence only over delivering time makes the measure independent of when and how long Rubin pauses, and of how bursty or sparse the other streams are. A dead broker is still reported once the others have delivered for about an hour in total; sparse streams only make that slower.

This holds only while a commit means the broker is delivering now. A commit marks the consumer's progress, not the broker's: a broker the consumer is hours behind keeps committing after Rubin has stopped, and the rule then reads the others' quiet as silence (see the 2026-12-19 case below).

## Prevention

- Check a silence or gap rule against recorded history before shipping it. Rebuild each broker's commit times from Prometheus (`seldon_broker_last_commit_age_seconds` at 1-minute steps: commit time = sample time minus age) and replay the rule minute by minute. The old rule reproduced the 40 recorded gaps; the new one recorded 0 over the same 8 nights.
- Use commit times, not deliveries, for that replay: they are what the rule reads. Check the publish-to-commit lag of each broker over the same period too, because a backlogged broker's commits look like delivery to the rule.
- Known limits of the design, which the GitOps alert rules have to cover: with only one broker enabled, or when every broker fails together (a shared network or credential fault), no gap is recorded. The heartbeat gauge reports the newest heartbeat across instances, so one stalled replica among several does not show. A broker that stays dead across consumer restarts gets one more gap per restart. A broker the consumer is behind on counts as delivering until its backlog is stored, so the others get false gaps once Rubin stops (scimma/seldon-service#59).

## A backlogged broker counts as delivering (DEV, 2026-12-19)

Night 2026-12-18 on DEV produced suspected gaps for fink (08:33-09:33 UTC) and lasair (09:22-10:22), and `SeldonBrokerSilent` from 09:20 (fink) and 10:09 (lasair) until 12:33. Neither broker had failed: Rubin had stopped, and fink's newest alert was published at 08:33.

- **What it looked like.** The consumer had crashed and restarted at 06:57 UTC (an unhandled `_WAIT_COORD` commit error, a separate bug), so the gaps read as its aftermath. They were not: the restart lost nothing, and the gaps came 1.5 to 3 hours later.
- **What it was.** From about 05:10 UTC the consumer could not keep up with Babamul (intake database time per alert rose from about 8 ms to 80-160 ms as its alerts grew from about 12 to 400-800 light-curve points; scimma/seldon-service#58). Babamul's newest alert was published at 08:14, but its backlog was committed until about 12:22. `_silent_brokers` counted those commits as Babamul delivering, so fink's and lasair's quiet after Rubin stopped added up to the silence period.
- **How to tell.** The alert ended at 12:33, about `DELIVERING_WINDOW` after the last Babamul commit. Comparing each broker's newest `received_at` with its newest `published_at` in `seldon_delivery` shows the backlog directly; `IntakeLagCount` for the night showed 120,029 Babamul alerts stored an hour or more late, against minutes for fink and lasair.

Deciding "delivering" by the publish time of what a broker committed, or alerting on publish-to-commit lag, would separate the two cases; the design is open in scimma/seldon-service#59.

## Related Issues

- scimma/seldon-service#29
- scimma/seldon-service#58 (intake throughput on long light curves) and scimma/seldon-service#59 (the backlog false positive)
- `docs/solutions/broker-intake/consumer-housekeeping-for-derived-data-must-not-stop-intake.md` (error policy for consumer steps; the heartbeat follows it)
- `docs/guides/running-the-alert-consumer.md` (operator description of suspected gaps and the heartbeat)
