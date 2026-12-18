---
title: Stored Nights Summaries - Plan
type: fix
date: 2026-12-18
topic: nights-summary-snapshots
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Stored Nights Summaries - Plan

## Goal Capsule

- **Objective:** The maintainer's morning check of how SELDON handled recent nights, made on the Nights page, loads in a short, steady time for any range up to 31 nights, however many alerts and products those nights held.
- **Means:** Each night's Nights summary is computed by a scheduled background job and stored with exact figures; a Nights request reads the stored rows instead of computing from every product and delivery (KD2, KTD1, KTD2).
- **Product authority:** This plan resolves scimma/seldon-service#36. The Nights page and API keep the content, definitions and ranges they have today; this plan changes where the figures come from and when they are computed. The Product Contract outranks the Planning Contract and the units.
- **Execution profile:** One pull request on scimma/seldon-service with U1-U6 in order, released as 0.6.0. Then one merge request on ncsa-caps-rse/seldon-k8s-gitops (U7) that adds the CronJob and bumps the DEV image tag to 0.6.0 together. That MR is a different repository, not a split of this PR.
- **Stop conditions:** Stop and report if a stored night does not equal the live summary for the same night after a database round trip (U2 tests, AE1), or if a Nights request's query count changes with the range length (U4).
- **Who finishes:** `ce-work` implements and verifies U1-U6; the branch is pushed to the `bot` remote and a ready-for-review PR opened on scimma/seldon-service; the maintainer merges and tags `v0.6.0`. U7 follows the gitops MR flow in that repository's `CLAUDE.local.md`; the maintainer merges it, and the post-deploy checks in the Verification Contract run on DEV.
- **Open blockers:** None.

---

## Product Contract

Product Contract preservation: changed: R6, R11, AE2 -- the time-window freeze is replaced by recompute-on-change, because intake has no age guard and the sweep's move to missed writes no timestamp, so no window is safe; the stall signal moves to a response-level checked time, because an untouched night's own summarized time stays old while the job is healthy (both confirmed by the maintainer before this write). Summary and AE5 reworded to match; "measured and excluded counts" corrected to the figures the API shows. R1-R5, R7-R10 and KD1-KD5 unchanged.

### Summary

The service will store each night's finished Nights summary: coverage and the latency median and 90th percentile per deployment head, exactly as the API shows them today. A scheduled background job, outside the consumer, computes these with today's rules and recomputes a night whenever anything that feeds its figures has changed. A Nights request reads about one stored row per night, so its cost no longer depends on volume.

### Problem Frame

The maintainer checks the Nights page each morning to see how the service performed: the last night, plus a few earlier nights on which alerts arrived and forecasts ran. Rubin often goes days without alerts because of weather or technical problems, so those active nights can be spread over a week or more of calendar nights.

On 2026-12-18 the default 14-night request ran 4.6-5.1 s against the 5 s API budget. Some loads succeeded and some returned 400 `query_too_expensive`. The window held about 117k products, three times the 45k measured when #36 was filed, because of Babamul bursts on 2026-12-07 (41k), 2026-12-14 (36k) and 2026-12-16 (21k). A single busy night already costs about 2 s. The summary computes product latency and coverage from raw rows on every request, so each heavier Rubin night moves the page closer to failing every time, and the 31-night maximum fails first.

### Key Decisions

- KD1. **Volume-independent cost, coverage included.** A fix for latency alone would leave coverage growing with forecast detections, at about a third of latency's rate. Governs R1, R2. (session-settled: user-approved - chosen over a stated-headroom target for latency only and over fixing only today's failure: the morning check should not break again as Rubin's volume grows.)
- KD2. **Per-night stored summaries computed by a scheduled background job outside the consumer.** Today's summary rules move off the request path into that job, and their output is kept per night. This keeps exact figures, adds no counting rules, and leaves the forecaster and intake untouched; one busy night's recompute cannot be split, so it runs where its time cannot delay broker polling. Governs R1, R3, R5, R6. (session-settled: user-approved - chosen over latency and coverage counts written at store time on the forecast and intake paths (#36's proposal), over background-built histograms, and over running the refresh as consumer housekeeping: exact figures and no cost on the intake or forecast paths, at the cost of a per-night background recompute that still grows with that night's volume.)
- KD3. **Keep the 14-calendar-night default.** No change to what the page shows by default. Governs R4. (session-settled: user-directed - chosen over a default of "the last few nights with activity": the stored summaries make the existing default cheap, so the view does not need to change.)
- KD4. **Precision tolerance if exact figures cannot be kept.** Should planning find a part of the summary that cannot be stored exactly, the maintainer accepts figures exact to the second for short latencies and within about 2% for long ones, with no upper cap. Governs R3. (session-settled: user-approved - chosen over whole minutes, which collapse quiet nights' 0.2-0.8 min figures to 0 or 1, and over requiring exact figures at any cost.)
- KD5. **A request never falls back to live computation.** A missing night shows as pending rather than costing the request a live read. Governs R8.

### Requirements

**What a Nights request reads**

- R1. The Nights page, `/api/v0/nights` and `/api/v0/nights/<night>` read stored per-night summaries; no request computes latency or coverage from product, delivery or detection rows.
- R2. A Nights request's cost does not grow with the number of alerts, detections or products in the nights it covers, for any range up to the 31-night maximum.
- R3. Each stored night carries the figures today's live summary would give for that night at its last recompute: the same latency exclusions, nearest-rank percentiles, coverage counts, and retired deployments.
- R4. The API response fields, the page's content, the 14-night default range and the 31-night maximum stay as they are today, apart from the times R11 adds and the pending marker R8 adds.

**Keeping stored nights current**

- R5. A scheduled background job outside the consumer computes and refreshes the stored summaries, so neither its run time nor its failures delay or stop broker intake.
- R6. A night is recomputed whenever anything that feeds its figures has changed since its last recompute, at any age: a newly owed or missed detection observed that night, a forecast outcome settled for one, a product stored that night, or a head revision (including one enabled with a past start time). A night with no such change keeps its stored figures.
- R7. The current night's stored figures lag the newest stored products by at most one refresh interval.
- R8. A night in the requested range that has no stored summary yet is shown as pending, distinct from a quiet night with zero alerts.
- R11. The API and page show when the job last confirmed the stored summaries were up to date, so a stalled refresh shows as an old time; each stored night also carries the time it was last recomputed.

**Rollout and rule changes**

- R9. When this ships, a backfill gives every existing night a stored summary; a night shows as pending until the backfill reaches it, and 14- and 31-night views are complete once it finishes.
- R10. When the summary rules change in code, the stored nights can be rebuilt as a step of that change's deploy; the service does not have to detect the change by itself.

### Acceptance Examples

- AE1. **Covers R3.** Given the night of 2026-12-07 is summarized, when the stored figures are compared with today's live summary for that night, then each head's latency median (24.5 min), 90th percentile (68.05 min), measured count and coverage counts match exactly.
- AE2. **Covers R6.** Given night N was summarized weeks ago, when a pending detection observed on night N turns missed in the sweep, or a broker delivers a new observation from night N that becomes owed, then the next run recomputes night N and its coverage shows the change.
- AE3. **Covers R2.** Given a night holding ten times the 2026-12-07 volume, when the maintainer opens the default 14-night view or asks for a 31-night range, then the request answers in about the same time as for quiet nights.
- AE4. **Covers R8, R9.** Given the backfill has not yet reached some nights in a requested range, when the range is requested, then summarized nights show their figures, the rest show as pending, and the request stays within budget.
- AE5. **Covers R6.** Given nights from two weeks ago are summarized, when an operator enables a head with a start time two weeks back, then the following runs recompute those nights and the new head's due and product counts appear on them.

### Success Criteria

- On DEV, the default 14-night request and a 31-night request each answer in well under 1 s, against 4.6-5.1 s or a 400 today, and stay there as nights get busier.
- The stored figures for the nights already on DEV match the live summary's output at the time they are computed (AE1).

### Scope Boundaries

- `alert_report`'s `latency()` keeps computing from raw rows for any since/until. It shares the latency code with the summary, and a past night's products never change, so its latency figures agree with the stored ones.
- No change to the default view, such as showing the last few nights with activity instead of calendar nights (KD3).
- Deferred for later: an alert, or a Prometheus age gauge, for a refresh that falls behind or keeps failing. A stalled refresh shows at the next morning check as an old checked time (R11).
- Separate loose end, not in this plan: on 2026-12-18 two browser loads of `/nights` showed "The service could not be reached", which `fetchApi` produces only when `fetch()` itself throws, while the web log showed those requests answering 200 in about 4.7 s. The cause is unconfirmed.

**Considered and not built**

- The job does not join the deploy env contract (`deploy-contract.yaml`) as its own component: the gitops env-contract check reads only Deployments and StatefulSets, and the job needs nothing beyond the web pod's database and core settings. Revisit if the job gains settings of its own.
- No per-night freeze or recompute window: recompute-on-change (KTD2) covers every case a window would, including the ones a window misses.

### Sources

- scimma/seldon-service#36, and the grounding dossier `docs/grounding/nights-latency-counts.md`.
- Live summary: `app/seldon/read/nights.py` (`nightly_summary` at about :741-801, coverage at :123-292, `_latency_groups` at :355-440); views and ranges in `app/seldon/api/views.py:42-45,155,327-345`; budget in `app/seldon_project/settings.py:157,169`.
- One night per call gives the same per-night output as a range call; `test_summary_figure_equals_the_single_night_figure` in `app/seldon/tests/test_api.py` already checks this.
- Products belong to the night they were stored (`app/seldon/read/nights.py:401-406`, `stored_at` at `app/seldon/models.py:418`); coverage groups detections by observation night (`app/seldon/read/nights.py:123-143`).
- No observation-age guard at intake; `PENDING_HOLD` is 7 days and the sweep's move to missed is an untimestamped bulk update (`app/seldon/intake/engine.py:85,451-478,733-754`).
- `set_head` refuses an effective time before the head's latest revision, so only a head's first `enable --from <past>` can reach back (`app/seldon/deployments.py:246-258`); the worker detects new revisions by `Max(pk)` (`app/seldon/forecasting/store.py:112-163`).
- Rebuild-on-rule-change precedent: `RULES_VERSION` and the clear-and-rebuild in `app/seldon/comparison/compute.py:39` and `app/seldon/comparison/refresh.py:211-229`; non-blocking advisory lock at `refresh.py:46-49,81-110`.
- Learnings: `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md` (tuple reads; old-versus-new comparison recipe), `docs/solutions/broker-intake/estimating-a-stored-comparison-rebuild.md` (estimate a rebuild from products per night), `docs/solutions/broker-intake/consumer-upserts-need-their-own-atomic-block.md`, `docs/solutions/broker-intake/consumer-tests-need-a-fixed-clock.md`, `docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md` (never load payload or light-curve columns).
- DEV measurements on 2026-12-18: per-range timings of 0.6 s (1 night), 1.4 s (3), 2.9 s (7), 3.1 s (10), and 4.6-5.1 s (14); per-night product counts as in the Problem Frame.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **One stored row per night holding the per-night summary dict verbatim.** A `NightSummary` row keyed by night stores the dict `nightly_summary(n, n)["nights"][0]` produces, minus `night` (the row key) and `alerts` (KTD4), plus `summarized_at`, `rules_version` and the fingerprint it was computed from. Storing the API's own dict, not a re-modelled schema, is what makes R3 exact and keeps R4's fields unchanged; the dict is a few heads long. Floats survive the jsonb round trip (shortest-repr JSON), and a test pins that. Governs R1, R3, R4.
- KTD2. **Recompute on change, detected by a per-night fingerprint.** Each run computes, per night, cheap grouped counts: covered detections observed that night by state; that night's detections' outcome claims by state; products stored that night per deployment and head; plus the global `HeadRevision` max pk and `RULES_VERSION`. A night whose fingerprint differs from its stored one is recomputed. Every count only grows, so any change to a night's inputs changes its fingerprint, including the sweep's untimestamped move to missed and late observations of any age. A timestamp watermark was rejected: the sweep writes no timestamp, commit order differs from timestamp order across pods, and a failed night would be skipped for good. This follows the comparison precompute's fingerprint choice. Governs R6, R7, R10.
- KTD3. **A Kubernetes CronJob runs a `summarize_nights` management command every 5 minutes.** R7's refresh interval is that schedule plus one run's duration: a product stored just after a run reads the current night appears after the next run finishes, and a run that outlasts the schedule delays the next one under `Forbid`. It takes a non-blocking advisory lock (own key in the `0x5E1D0_xxxxx` family) and exits cleanly if another run holds it; the CronJob uses `concurrencyPolicy: Forbid`, is suspended while `holdWriters` is set, and has an `activeDeadlineSeconds`. Each run recomputes the current night first, then changed nights newest first, each in its own `transaction.atomic()`, and stops starting new nights after a time cap below the deadline. The next run picks up where it stopped, because unfinished nights still have a stale or missing fingerprint. The stale set walks every calendar night from the first data night through the current night, so a quiet night with no data gets a row with zero figures like any other. This makes the backfill (R9) the same code path as a normal run. Instantiates KD2. Governs R5, R7, R9.
- KTD4. **Alert counts stay a live read, aggregated in SQL.** `alerts` comes from `IntakeLagCount`, which has no change signal to fingerprint. The request sums it per night and broker in SQL instead of today's pull of every bucket row. Its cost is bounded by nights times brokers times lag buckets, not by alert volume, so R2 holds. Governs R1, R2.
- KTD5. **Pending, quiet and checked times in the response.** Each night in the response carries `pending` (bool), its live `alerts` (KTD4) and, when summarized, `summarized_at` with the stored figures; a pending night carries `night`, `pending: true` and `alerts` only. A night is pending when it has no row at the current `RULES_VERSION` and lies between the first data night and the current night, or when the job has not yet recorded a first data night. The job records the first data night before it writes its first row, so nights already stored show their figures while the backfill runs. Nights before the first data night and future nights read as quiet zeros, as the live summary gives them today. The response's top level carries `checked_at`: when the job last finished a pass with no stale night left. The single-night endpoint carries the same fields. Governs R4, R8, R11.
- KTD6. **The job tolerates a missing table and the web pod's settings.** Only the consumer migrates on start, so a run that starts on a new image before the migration exits non-zero with a clear log line and writes nothing; the next schedule retries. The job runs with the web pod's environment (common and database settings), so `SELDON_INTAKE_SILENCE_MINUTES`, which latency uses for replays, takes the same default (60) in both; neither sets it today. Governs R5, R3.
- KTD7. **Rule changes bump `RULES_VERSION`.** A row at an older version counts as stale and is shown as pending (KTD5) until the job recomputes it; the bump rides in the release that changes the rules. Governs R10.

### High-Level Technical Design

How one job run decides what to recompute:

```mermaid
flowchart TB
  A[CronJob every 5 min] --> B{advisory lock free?}
  B -->|no| Z[exit 0: another run active]
  B -->|yes| C{night_summary table exists?}
  C -->|no| Y[exit non-zero, log: waiting for migration]
  C -->|yes| D[compute per-night fingerprints from grouped counts]
  D --> E[stale set: current night, plus nights whose fingerprint or rules version differs, plus nights with no row]
  E --> F[order: current night, then newest first]
  F --> G{time cap reached?}
  G -->|yes| X[stop; next run continues]
  G -->|no| H[compute nightly_summary for one night; upsert row in its own atomic block]
  H --> G
  F -->|stale set empty after pass| W[record checked_at]
```

How a request answers:

```mermaid
flowchart TB
  R[GET /api/v0/nights?from&to] --> S[read NightSummary rows in range: one query]
  R --> T[sum IntakeLagCount per night and broker in SQL: one query]
  R --> U[read job state: checked_at, first night, rules version]
  S --> V[per night: stored figures + alerts, or pending, or quiet zeros]
  T --> V
  U --> V
```

### Assumptions

- The fingerprint pass's cost grows slowly with total history (grouped counts over covered detections and claims), not with the request. At today's volume it is well under a run interval; if it ever approaches the interval, restricting it to nights with recent activity is a later optimisation.
- Head revisions are rare (a few per release), so recomputing every night after a revision, as the global revision mark in the fingerprint causes, costs about one backfill's worth of background time each time. Estimated from products per night, the full backfill on DEV is about a minute.

---

## Implementation Units

### U1. Stored night summary and job state models

- **Goal:** Persist per-night summaries and the job's state.
- **Requirements:** R1, R3, R9, R11 (KTD1, KTD5, KTD7)
- **Dependencies:** none
- **Files:** `app/seldon/models.py`, `app/seldon/migrations/0013_night_summaries.py`, `app/seldon/tests/test_migrations.py` (only if it enumerates tables)
- **Approach:**
  1. `NightSummary`: `night` (unique date), `figures` (JSON: the per-night dict without `night` and `alerts`), `fingerprint` (JSON), `rules_version` (int), `summarized_at` (datetime).
  2. `NightSummaryState`: a single row with `checked_at` (nullable), `first_night` (nullable date), `rules_version`.
  3. Docstrings with Attributes sections; constraint names per the `unique_<what>_per_<key>` convention.
- **Patterns to follow:** `ComparisonState`, `ComparisonFingerprint` and `IntakeLagCount` in `app/seldon/models.py`; migration `0011_forecast_comparison_store.py`.
- **Test scenarios:** Test expectation: none -- schema only; U2 and U4 exercise the models.
- **Verification:** `makemigrations --check` reports no further changes; the migration applies on the compose database.

### U2. Summarizer: fingerprints, recompute, upsert

- **Goal:** One function that brings stored nights up to date, used by the command and by tests.
- **Requirements:** R3, R6, R7, R9, R10, R11 (KTD1, KTD2, KTD3, KTD5, KTD7); covers AE1, AE2, AE5
- **Dependencies:** U1
- **Files:** `app/seldon/read/night_store.py` (new), `app/seldon/read/nights.py` (factor the per-night live computation so the job can call it without alerts), `app/seldon/tests/test_night_store.py` (new)
- **Approach:**
  1. `RULES_VERSION` constant and a lock key in `night_store.py`.
  2. Fingerprint: grouped counts per night as KTD2 lists, read as tuples (no model instances, never payload or light-curve columns).
  3. Stale set and order per KTD3; first night = earliest night with a covered detection or a product, written to the state row at the start of the run, before any night is recomputed.
  4. Each recompute calls the live per-night computation for one night and upserts the row inside its own `transaction.atomic()`; a failure on one night is logged and the run moves on, leaving that night stale.
  5. `checked_at` is written only when a pass ends with no stale night left.
  6. The function takes `now` and a time cap as parameters (fixed clock in tests).
- **Patterns to follow:** `refresh_comparison` in `app/seldon/comparison/refresh.py` (non-blocking lock, rules-version handling, time cap); test factories `make_detection`, `make_delivery`, `make_outcome`, `enable` in `app/seldon/tests/test_alert_report.py`.
- **Test scenarios:**
  - Covers AE1. A night with products from two heads, a replayed delivery, a delivery without a publication time and a re-forecast: the stored `figures` equal `nightly_summary(n, n)["nights"][0]` without `night` and `alerts`, compared after reloading the row from the database.
  - A quiet night with no detections or products, between two data nights, gets a row with zero figures during the backfill.
  - A second run with no changes recomputes nothing and leaves every `summarized_at` unchanged.
  - Covers AE2. A pending detection observed on an old night is updated to missed (as the sweep does, a bulk update with no timestamp): the next run recomputes that night only, and its missed count rises.
  - Covers AE2. A new detection observed weeks ago becomes owed: the next run recomputes its observation night.
  - A claim on an old night settles from due to product: the next run recomputes that observation night and the night the product was stored.
  - Covers AE5. A head is enabled with a start time two weeks back and a product is stored for a detection owed then: the next run recomputes every night, and the old night shows the new head.
  - A `RULES_VERSION` bump marks every row stale; the next run rebuilds all of them.
  - Backfill under a time cap: with the cap reached after two nights, the newest two are written, `first_night` is set, `checked_at` stays unset, and a second run finishes the rest and sets it.
  - The current night is recomputed on every run even when its counts look unchanged (R7).
  - A product stored for the current night after a run has read that night's fingerprint appears in the stored figures after the next run, not later.
  - A recompute that raises for one night leaves that night stale and still writes the others.
  - A run while the advisory lock is held returns without writing.
- **Verification:** All scenarios pass; the AE1 scenario compares full dicts, not selected fields.

### U3. `summarize_nights` management command

- **Goal:** The entry point the CronJob runs.
- **Requirements:** R5, R9, R10 (KTD3, KTD6)
- **Dependencies:** U2
- **Files:** `app/seldon/management/commands/summarize_nights.py` (new), `app/seldon/tests/test_summarize_nights.py` (new)
- **Approach:**
  1. Runs the summarizer with the current time and a `--time-cap` option (default under the CronJob deadline); logs how many nights it recomputed, how many remain stale, and the elapsed time.
  2. Exits non-zero with a clear message when the `NightSummary` table does not exist yet (KTD6); exits 0 when the lock is held.
  3. `--rebuild` marks every row stale before the run, for a manual rebuild (R10) without a version bump.
- **Patterns to follow:** `app/seldon/management/commands/model_heads.py` and `migrate_locked.py` (docstring, typed `add_arguments`/`handle`, `CommandError`, `seldon.<area>` logger).
- **Test scenarios:**
  - A normal run on seeded data writes rows and reports counts.
  - `--rebuild` recomputes every night even when fingerprints match.
  - With the table missing (simulated by a database error on the first query), the command exits non-zero and writes nothing.
  - A held lock gives exit 0 and a log line saying another run is active.
- **Verification:** The command runs against the compose database and populates rows for every night with data.

### U4. Nights read path from stored rows

- **Goal:** `/api/v0/nights`, `/api/v0/nights/<night>` and the page's data come from stored rows plus the SQL alert sum.
- **Requirements:** R1, R2, R4, R8, R11 (KTD4, KTD5, KD5); covers AE3, AE4
- **Dependencies:** U2
- **Files:** `app/seldon/read/nights.py`, `app/seldon/api/views.py`, `app/seldon/tests/test_read_nights.py`, `app/seldon/tests/test_api.py`
- **Approach:**
  1. `nightly_summary(from, to)` reads `NightSummary` rows in range, the job state and the SQL-summed alerts, and assembles each night as KTD5 describes; the live per-night computation from U2 stays as the job's function.
  2. The definition text adds one sentence saying figures are as of each night's `summarized_at` and the response's `checked_at`.
  3. Views keep their range parsing and limits; the single-night endpoint returns the same per-night fields.
  4. Existing summary tests move to the live computation where they test figures, and API tests seed rows by running the summarizer in `setUpTestData`.
- **Patterns to follow:** `ComparisonEndpointTests` and `ComparisonBuildingTests` in `app/seldon/tests/test_api.py` (seed with the refresh, then test the not-built state).
- **Test scenarios:**
  - Covers AE3. The query count for 1, 14 and 31 nights is the same small constant, with heavy and light nights seeded.
  - A request after a summarizer run returns, for each night, the same figures as before this change plus `pending: false`, `summarized_at`, and a top-level `checked_at`.
  - Covers AE4. With rows for some nights only and the job state showing an unfinished pass, the stored nights come back with their figures and the missing nights in range come back as `{"night", "pending": true, "alerts"}`.
  - After a full pass, a quiet night between two data nights comes back as quiet zeros, not pending.
  - A night before the first data night and a future night come back as quiet zeros, not pending.
  - A row at an older `RULES_VERSION` comes back as pending.
  - Alerts per broker equal the sum of `IntakeLagCount` rows for that night, including skips.
  - The single-night endpoint returns a pending night as pending and a summarized night with its figures.
  - No request touches the product, delivery or detection tables (assert on the executed SQL).
- **Verification:** All scenarios pass, and the full suite stays green.

### U5. Nights page: pending rows and checked time

- **Goal:** The page shows pending nights and when the summaries were last confirmed.
- **Requirements:** R8, R11, R4
- **Dependencies:** U4
- **Files:** `app/seldon/web/static/web/nights.js`
- **Approach:**
  1. A line under the definition: "Summaries checked <utc time>." from `checked_at`, or "Summaries are still being built." when it is missing.
  2. A pending night renders its date and alert cells as usual, then one subtle "Pending" cell spanning the owed, missed and head columns, where "No forecasts due" goes today.
  3. The quiet check ignores pending nights, so a fully pending range does not say "No alerts or forecasts".
  4. Import `utc` from `common.js`.
- **Patterns to follow:** the "Last updated" line and building message in `app/seldon/web/static/web/comparison.js`.
- **Test scenarios:** Test expectation: none -- the repo has no JavaScript test harness (scimma/seldon-service#48). Checked by hand in U5's verification.
- **Verification:** On the local stack (compose `db` plus the app container's dev server, after `collectstatic`), the page shows the checked line, a pending row for an unsummarized night, and unchanged rows for summarized nights.

### U6. Docs and changelog

- **Goal:** Record the new behavior where readers look for it.
- **Requirements:** R10, R11
- **Dependencies:** U3, U4
- **Files:** `CONCEPTS.md`, `README.md`, `CHANGELOG.md`
- **Approach:**
  1. `CONCEPTS.md` "Product latency": the Nights figures come from stored per-night summaries that a background job keeps current; `alert_report` still computes from stored rows on demand.
  2. `README.md`: the `summarize_nights` command next to `model_heads`, with `--rebuild`.
  3. `CHANGELOG.md` `[Unreleased]`: the Nights read path, the new response fields, and the job (#36).
- **Test scenarios:** Test expectation: none -- documentation.
- **Verification:** The entries name the command, the fields and the issue.

### U7. GitOps CronJob and DEV image bump (ncsa-caps-rse/seldon-k8s-gitops)

**Target repo:** ncsa-caps-rse/seldon-k8s-gitops; paths below are relative to it.

- **Goal:** Run the job on DEV and roll out 0.6.0 in the same change.
- **Requirements:** R5, R7, R9 (KTD3, KTD6)
- **Dependencies:** U1-U6 merged and released as `v0.6.0`, and the `service:0.6.0` image published.
- **Files:** `apps/seldon-service/templates/cronjob-nights-summary.yaml` (new), `apps/seldon-service/values.yaml`, `apps/seldon-service/values-dev.yaml`
- **Approach:**
  1. CronJob from `cronjob-backup.yaml`'s shape: gated by `nightsSummary.enabled`, schedule `*/5 * * * *` in UTC, `concurrencyPolicy: Forbid`, `suspend` tied to `holdWriters`, `startingDeadlineSeconds`, `backoffLimit: 1`, `activeDeadlineSeconds` above the command's time cap, history limits, and the scheduling helper.
  2. Container: the service image, `python manage.py summarize_nights`, env from `common.env` and `db.env` as the web pod's metrics container uses, and resources in values.
  3. `values.yaml` gets the block disabled by default; `values-dev.yaml` enables it and bumps `image.tag` to `0.6.0`.
- **Patterns to follow:** `apps/seldon-service/templates/cronjob-backup.yaml`, `deployment-web.yaml` (metrics container env), the MR flow in that repo's `CLAUDE.local.md`.
- **Test scenarios:** Test expectation: none -- chart configuration; the MR pipeline renders and lints the chart, and the post-deploy checks prove it.
- **Verification:** The MR pipeline passes; after merge and sync, the first job run succeeds, `/api/v0/nights` shows `checked_at`, and the Verification Contract's DEV checks pass.

---

## Verification Contract

| Gate | Command or check | Applies to |
|---|---|---|
| Unit and integration tests | Compose `db` up (`docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml --env-file env/.env.default --env-file env/.env.dev --profile slim_dev up -d --wait db`), then the same flags with `run --rm --no-deps app python manage.py test --noinput seldon` | U1-U4 |
| Migrations | `python manage.py makemigrations --check --dry-run` in the app container | U1 |
| Formatting | `black` on the host over changed Python files | U1-U4 |
| Page check | Local stack after `collectstatic`, page loaded in a headless browser | U5 |
| Chart | gitops MR pipeline green (fork pipeline) | U7 |
| DEV, after U7 syncs | First CronJob run completes; `/api/v0/nights` and `?from_night=<31 nights>` answer in well under 1 s; stored 2026-12-07 equals the live computation run once in a pod shell (read-only); no web or consumer restarts | Success Criteria |

Never run the workstation consumer or `run/seldonctl slim_dev up`; the compose `db` service alone plus one-off `run --rm` app containers is the allowed local setup.

---

## Definition of Done

- U1-U6 merged on scimma/seldon-service through one PR, every scenario above passing, `black` clean, and no abandoned-attempt code left in the diff.
- `v0.6.0` tagged by the maintainer and the image published.
- U7's MR merged by the maintainer, synced by ArgoCD, and the DEV checks in the Verification Contract recorded in this plan or its PR.
- `CONCEPTS.md`, `README.md` and `CHANGELOG.md` updated (U6).
