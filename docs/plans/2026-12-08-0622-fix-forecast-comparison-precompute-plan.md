---
title: Precomputed Forecast Comparison - Plan
type: fix
date: 2026-12-08
topic: forecast-comparison-precompute
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Precomputed Forecast Comparison - Plan

## Goal Capsule

- **Objective:** The forecast-versus-later-data page loads on DEV within the API request budget at any volume of stored forecasts, and opening it can never exhaust the web container's memory.
- **Means:** Stored comparison rows kept current by a refresh in the alert consumer's housekeeping, which recomputes only objects whose fingerprint changed; requests read stored rows (KTD1, KTD2, KTD5).
- **Product authority:** The page's content stays as specified by R13, KTD7 and KTD8 of `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md`. This plan changes how the comparison is produced; what it shows changes only for night ranges that end in the past (R8). The Product Contract below outranks the Planning Contract; KTDs outrank unit Approach text.
- **Execution profile:** One pull request on a feature branch, units U1-U6 in order. No GitOps change.
- **Stop conditions:** Stop and report if the DEV-scale measurement (Verification Contract) shows a comparison request over the budget, or if the refresh cannot keep a cycle under its time cap at DEV scale.
- **Who finishes:** `ce-work` implements and verifies; the maintainer reviews and merges on `scimma/seldon-service`.
- **Issue of record:** scimma/seldon-service#26.
- **Open blockers:** None.

---

## Product Contract

### Summary

A background refresh keeps a stored copy of the forecast comparison current within a few minutes, recomputing only objects whose forecasts or later measurements changed. The page and API serve that stored copy, unchanged in content, and say when it was last updated.

### Problem Frame

The comparison page is the service's view of forecast accuracy, one of the key metrics in `STRATEGY.md`, and it has never loaded on DEV. Every request, including each page of rows, rebuilds the whole comparison from the full payload of every flux forecast in the night range (`app/seldon/read/comparison.py:221-255`, `app/seldon/api/views.py:233-245`).

Peak memory and time both grow linearly with forecasts in range. Measured locally with 69 KB payloads: about 0.34 MiB of Python heap and 1 MiB of RSS per forecast, and about 1.3 ms per forecast, of which fetching and decoding the payload is about 0.7 ms. The `web` container (1 GiB) was OOMKilled on 2026-12-06 at 7,444 products. At DEV's ~22k forecasts a request needs about 30 s against the 5 s budget, so the statement timeout now cancels it, and payload decoding alone exceeds the budget. Forecasts are never pruned, so this gets worse each night.

### Key Decisions

- **The page keeps its specified content.** Histograms, the worst-first table and the 30-night default stay as the dev-cluster plan's R13 and KTD8 define them; changes wait until someone has used the page. Governs R1. (session-settled: user-approved — chosen over adding a per-deployment split, and over shipping histograms first and the table later: no one has used the page yet.)
- **Freshness within minutes, refreshed in the background.** Intake and forecast writes stay untouched. Governs R2, R7. (session-settled: user-approved — chosen over same-transaction updates, which add work and risk to every intake and forecast write, and over a nightly rebuild, which hides tonight's data until tomorrow.)
- **Stored rows per object, refreshed incrementally.** Only objects whose inputs changed are recomputed. Governs R5, R6, R7, R9. (session-settled: user-approved — chosen over one stored snapshot of the default view, which re-reads about 2 GB of payloads per refresh, grows every night, and cannot serve custom night ranges.)
- **A measurement is scored once, against the forecast that was current when it arrived.** Today a past night range compares a measurement with the latest forecast inside that range even when a newer one exists, so the same measurement can score differently by range; stored rows cannot reproduce that. Governs R8, R10. (session-settled: user-approved — chosen over keeping today's per-range rule, which would need every forecast and measurement pairing stored and chosen per request.)
- **No web request computes residuals.** The web container only reads stored results, so its memory limit no longer depends on data volume. Governs R6.

### Requirements

**What the page and API show**

- R1. The page and `GET /api/v0/comparison` show what they are specified to show today: the sample note, the definition, per-band residual histograms pooled across deployments, and rows sorted by largest absolute residual with their current fields. The default is the last 30 nights and any range is at most 31 nights, selected by forecast detection night.
- R2. The shown results reflect stored forecasts and measurements as of a few minutes earlier at most, and the page and API state when they were last updated.
- R3. Until the stored comparison covers every existing forecast, the page and API say it is still being built rather than presenting partial results as complete.
- R4. The API response keeps its current fields and paging behavior, adding only the last-updated time and the still-being-built indication.

**Cost bounds**

- R5. Peak memory and time of a comparison request do not grow with the number of forecasts in the range. On DEV at ~23k forecasts a request completes within the request budget (`SELDON_API_REQUEST_BUDGET_SECONDS`, 5 s by default).
- R6. Paging reads only the requested page and the histogram counts. No web request reads forecast payloads or computes residuals.
- R7. The refresh runs outside the web container, and its peak memory is bounded by one object's forecasts rather than by the total number of forecasts.

**Correctness**

- R8. Each later measurement is compared with the most recent forecast before it from the same deployment head across all stored forecasts, and its row belongs to the night range that contains that forecast's detection night. The other comparison rules in the module docstring of `app/seldon/read/comparison.py` are unchanged, including its tie rule: among forecasts whose packets end together, the last stored counts.
- R9. Each change to an object's inputs is reflected by the next refresh: a new flux forecast, a new later measurement, or a measurement deleted by the pending sweep.
- R10. For a range ending on the current night, including the 30-night default, the rows and histograms match what the current computation gives for the same stored data. The page's "How this is measured" text states the R8 rule.

### Acceptance Examples

- AE1. **Covers R8, R9, R10.** Given an object compared against forecast F1 and a later measurement M, when a newer forecast F2 arrives whose packet ends before M, then after the next refresh M is compared with F2 and no longer with F1.
- AE2. **Covers R8.** Given two forecasts from the same deployment head whose packets end at the same time, the measurement after them is compared with the one stored last.
- AE3. **Covers R9.** Given a stored row for measurement M, when the pending sweep deletes M, then after the next refresh the row is gone and the histogram counts no longer include it.
- AE4. **Covers R3.** Given the one-time build over existing forecasts has not finished, when the page is opened, then it states that the comparison is still being built.
- AE5. **Covers R5, R6.** Given ~23k flux forecasts in range, when a client asks for the rows at offset 2000, then the response arrives within the budget and the web process's memory does not grow with the forecast count.
- AE6. **Covers R8.** Given forecast F1 observed on a night inside a past range, a newer forecast F2 observed after the range ends, and a measurement M after both, then M is compared with F2 and does not appear in that past range.

### Success Criteria

- A measurement at DEV scale (~23k flux forecasts with ~89 KB payloads) shows a comparison request's peak memory and time flat as the forecast count grows, and within the request budget.
- The comparison page loads on DEV, and the `web` container's memory does not move noticeably when it does.

### Scope Boundaries

**Deferred for later**

- Per-deployment histograms or a deployment filter, needed once two releases run side by side and someone has used the page.
- A night-range control on the page; the API already accepts `from_night` and `to_night`.
- Pruning or compacting flux-series payloads, about 2 GB and growing. This work removes the page's dependence on them, not their storage growth.
- Logging when an API request starts, so a request that kills the process can be identified. `guard.py` logs only completed requests.
- Updating the comparison in the same transaction as intake and forecast writes.

### Dependencies / Assumptions

- "A few minutes" in R2 is taken as five minutes or less.
- Flux forecasts are written in one place (`app/seldon/forecasting/store.py:444-452`), later measurements are written by intake (`app/seldon/intake/engine.py:616-662`), and measurements are deleted only by the pending sweep (`app/seldon/intake/engine.py:477-484`). Products are never deleted: their foreign keys are `PROTECT` (`app/seldon/models.py:366`, `:411`).
- The pending sweep deletes only points of discarded detections, which are observed before the object's qualifying detection, while every forecast's packet ends at or after an owed detection. A deleted point is therefore never a compared measurement, so R9's sweep case holds as an invariant rather than through a refresh trigger (KTD7).

### Sources / Research

- scimma/seldon-service#26: symptoms, DEV figures, and acceptance criteria.
- `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md`: R13, AE3, KTD5, KTD7, KTD8 define the page and the request bounds.
- `app/seldon/read/comparison.py` and `app/seldon/api/views.py:218-245`: the current computation and the paging view.
- `app/seldon/api/guard.py` and `app/seldon_project/settings.py:117-136`: the request budget.
- `app/seldon/models.py:518-616` (`IntakeLagCount`): an existing stored aggregate kept up to date by the service.
- `seldon-k8s-gitops/apps/seldon-service/values.yaml`: web runs 2 gunicorn workers in a 1 GiB container; the consumer is one replica with 1 CPU and 1 GiB.
- `docs/solutions/broker-intake/consumer-tests-need-a-fixed-clock.md`, `docs/solutions/ml-runtime/seldon-cpu-viability.md`: consumer tests need a `FakeClock`; a DEV OOM is invisible in scraped memory, so a housekeeping step must bound its own memory.
- `docs/grounding/forecast-comparison-precompute.md`: grounding dossier with quoted code locations (untracked).

Product Contract preservation: changed only in Dependencies / Assumptions, Sources, and the removal of the Deferred-to-Planning questions this Planning Contract answers; R1-R10, AE1-AE6 and the Key Decisions are unchanged.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The refresh runs in the alert consumer's housekeeping loop.** It is a new step beside the pending sweep and silence check in `app/seldon/management/commands/consume_alerts.py`, due every 2 minutes and capped at 10 seconds of work per cycle, under its own session-level advisory lock key. The forecast worker has no periodic hook and runs one image per model package, and a separate process would need a GitOps change. A separate lock key keeps a long refresh from making other replicas skip the sweep and silence check. Governs R2, R7. (session-settled: user-approved — chosen over same-transaction updates in intake and forecast writes and over a nightly rebuild: keep intake and forecasting untouched while staying current.)
- KTD2. **Changed objects are found by fingerprint, not by markers or timestamps.** For every object with a flux forecast, the refresh compares the current fingerprint (count and largest id of its flux products, count and largest id of its light-curve points) with the fingerprint stored at its last refresh, and recomputes the objects that differ or have none. Markers would add writes to intake and forecasting, which the settled decision rules out. Ids come from sequences, so any insertion raises a largest id and any deletion lowers a count. Timestamp watermarks miss rows, because product times are assigned before commit and delivery receipt times follow the source clock in replays. Governs R5, R6, R7, R9. (session-settled: user-approved — chosen over one stored snapshot of the default view: a snapshot re-reads every payload per refresh, grows nightly, and cannot serve custom ranges.)
- KTD3. **Four new tables: rows, per-night counts, per-object fingerprints, and one state row.** A row copies the measurement and forecast values it shows, and adds its forecast night, its absolute residual, and its histogram bin, so reads never join back to detections or points. It holds no foreign key to light-curve points, so the pending sweep can never be blocked by a stored row. Governs R1, R4, R6.
- KTD4. **A rules version decides when everything is rebuilt.** The comparison code carries a version constant, and the state row stores the version of the stored rows. On a mismatch, including the first run after deploy, the refresh discards all fingerprints, rows stay unserved, and the state is "building" until a cycle ends with nothing left to refresh. After that the state stays complete while new forecasts are refreshed, so the R3 notice does not flicker each night. Governs R3, R8, R10.
- KTD5. **One per-object computation serves the refresh and the tests.** The interpolation, grid, packet-end and tie rules move out of `app/seldon/read/comparison.py` into a function that compares one object's forecasts with its points across all its stored forecasts, per deployment head, and returns rows with their forecast night. `forecast_comparison` is retired; its existing test expectations become the R10 oracle through the stored path. Governs R8, R10.
- KTD6. **Totals and histograms come from stored per-night counts; the page comes from an index in residual order.** The refresh keeps a count per forecast night, band and histogram bin in the same transaction as each object's rows, so a request sums at most 31 nights of counts whatever the number of rows. The page query walks an index on absolute residual descending, then row id, filtered to the range, so the first pages of the default range touch about one page of rows; deep offsets and narrow past ranges read further, bounded by the rows stored. A refresh between two page requests can shift rows across pages, as the current per-request recomputation already can; each response carries the last-updated time. Governs R4, R5, R6.
- KTD7. **The pending sweep needs no refresh trigger.** It only deletes points observed before any forecast's packet end (Dependencies / Assumptions), and the fingerprint would see any deletion anyway because it counts points. AE3's behavior is tested by deleting a compared point directly, and the sweep case as an invariant test. Governs R9.
- KTD8. **One object's refresh holds one decoded forecast at a time.** It picks the forecast for each measurement from payload-free metadata first, then decodes only the forecasts actually used, one by one, so a long-lived object with hundreds of forecasts cannot exhaust the 1 GiB consumer and stall intake. Governs R7.

### High-Level Technical Design

The refresh cycle, run from the consumer loop when it is due:

```mermaid
flowchart TB
  A[Cycle due] --> B{Advisory lock free?}
  B -->|no| Z[Skip until next interval]
  B -->|yes| C{Stored rules version current?}
  C -->|no| D[Clear fingerprints and rows; state = building]
  C -->|yes| E
  D --> E[Compute current fingerprints for objects with flux forecasts]
  E --> F[Pending = objects whose fingerprint differs or is missing]
  F --> G{Pending object left and time cap not reached?}
  G -->|yes| H[In one transaction: load the object's forecasts and points, compute rows, replace its rows, store its fingerprint]
  H --> G
  G -->|no| I{Pending empty?}
  I -->|yes| J[State = complete; last updated = now]
  I -->|no| K[Keep state; log remaining count]
  J --> L[Release lock]
  K --> L
```

The state row's lifecycle:

```mermaid
stateDiagram-v2
  [*] --> building: first run or rules version changed
  building --> complete: a cycle ends with no pending objects
  complete --> complete: cycle ends with no pending objects (last updated advances)
  complete --> building: rules version changed
```

### Assumptions

- A 10-second cap every 2 minutes delays broker polling by at most about 8 percent of a night, which intake tolerates; brokers buffer in Kafka.
- The fingerprint query over all objects with flux forecasts stays well under the 10-second cap at DEV scale (~22k forecasts); the scale measurement in the Verification Contract checks it.
- The refresh decodes one forecast payload at a time (KTD8), so its memory is about one decoded forecast plus one object's points, whatever the object's forecast count.
- The last-updated time is when the most recent cycle ended with nothing left to refresh.
- Replays build their own `IntakeConsumer` against the replay database, so the refresh also runs there; that is harmless.
- At ~1.3 ms per forecast, the initial build of ~22k forecasts finishes within about three cycles.

### Scope Boundaries (planning)

**Considered and not built**

- A nightly full rebuild as a safety net: the fingerprint already compares the full current state every cycle. Evidence that would change this: a stored row found wrong after an input change.
- A staleness warning on the page when the last update is old: the time is shown, and a stalled refresh also stalls the consumer's own logs. Evidence that would change this: a stalled refresh that went unnoticed for a day.
- Request-level snapshot isolation across pages: today's per-request recomputation drifts the same way.

### Deferred to Follow-Up Work

- Request-start logging in `app/seldon/api/guard.py` (Scope Boundaries above).

---

## Implementation Units

### U1. Stored comparison tables

- **Goal:** Add the row, fingerprint and state tables of KTD3 with their migration.
- **Requirements:** R1, R4, R6.
- **Dependencies:** None.
- **Files:** `app/seldon/models.py`, `app/seldon/migrations/0011_forecast_comparison_store.py` (generated).
- **Approach:**
  1. Row: object id, band, observed MJD, observed flux and error, deployment (foreign key, `PROTECT` like the rest), head, forecast detection's `diaSourceId`, forecast night (indexed date), forecast flux and error, residual, absolute residual, histogram bin.
  2. Index rows on absolute residual descending then id, and on forecast night, named in the `seldon_<thing>` style.
  3. Counts: forecast night, band, bin (including below and above), count; unique on night, band and bin.
  4. Fingerprint: object id (unique), product count, largest product id, point count, largest point id, refreshed time.
  5. State: a single row holding the rules version, a complete flag and the last-updated time.
- **Patterns to follow:** `IntakeLagCount` and `ConsumerLastCommit` in `app/seldon/models.py`; named indexes in `0010_delivery_newest_index.py`.
- **Test scenarios:** Test expectation: none -- schema only; U3 and U5 exercise every field.
- **Verification:** The migration applies on an empty database and on one with existing products; `makemigrations --check` reports no changes.

### U2. Per-object comparison computation

- **Goal:** Extract the rules into one function that turns one object's flux products and points into rows (KTD5).
- **Requirements:** R8, R10; KTD5, KTD8.
- **Dependencies:** None.
- **Files:** `app/seldon/comparison/__init__.py`, `app/seldon/comparison/compute.py`, `app/seldon/read/comparison.py`, `app/seldon/tests/test_comparison_compute.py`.
- **Approach:**
  1. Move `_packet_end`, `_grids`, `interpolate` and the histogram bin rule unchanged; add the rules version constant (KTD4).
  2. Take the object's forecasts without payloads (id, head, detection, packet end), group them per deployment head across all stored forecasts, keep the tie rule (last stored among equal packet ends), and assign each measurement to the one forecast it is compared with.
  3. Then decode payloads one forecast at a time, only for forecasts assigned at least one measurement, and drop each one's grids before the next (KTD8).
  4. Each row carries the forecast detection's night via `night_of`, plus its bin under the fixed 0.5 width and 5.0 limit.
  5. Update `COMPARISON_DEFINITION` to state the R8 rule.
- **Patterns to follow:** The current `forecast_comparison` loop in `app/seldon/read/comparison.py`.
- **Test scenarios:**
  - Covers AE1. Forecasts F1 then F2, both ending before measurement M: M is compared with F2 only.
  - Covers AE2. Two forecasts from one head with equal packet end: the measurement uses the one stored last.
  - Covers AE6. A forecast on a past night and a newer one after it: the measurement's row carries the newer forecast's night.
  - A band the latest forecast does not cover yields no row, without falling back to an older forecast.
  - Residual on the bin edges: exactly -5 goes to bin 0, exactly +5 counts as above, below -5 counts as below.
  - Two deployment heads each produce their own row for the same measurement.
- **Verification:** The new tests pass; the computation has no database access beyond what its caller passes in.

### U3. Refresh engine

- **Goal:** Keep stored rows current per KTD1, KTD2 and KTD4, bounded in time and memory.
- **Requirements:** R2, R3, R5, R7, R9; KTD1, KTD2, KTD4, KTD7, KTD8.
- **Dependencies:** U1, U2.
- **Files:** `app/seldon/comparison/refresh.py`, `app/seldon/tests/test_comparison_refresh.py`, `app/seldon/tests/test_read_comparison.py`.
- **Approach:**
  1. Take a session-level try-lock on a new `0x5E1D0_xxxxx` key; return a "skipped" result when held, and always release it.
  2. Check the rules version; on mismatch clear fingerprints and rows and mark the state building.
  3. Compute current fingerprints set-based in SQL and select pending objects in object-id order.
  4. Per object, in one transaction: load its flux products (with detection and deployment) and its points, compute rows (U2), subtract its old rows from the per-night counts, replace its rows, add the new rows to the counts, and upsert the fingerprint computed in step 3 for this cycle. Never re-read the fingerprint after loading, so an input committed after step 3 leaves the object pending for the next cycle.
  5. If computing one object raises anything other than a database error, roll back that object, log its id, and leave it for later; it does not block the state from becoming complete, and the cycle continues with the next object.
  6. Stop at the time cap; when nothing is pending apart from such failed objects, mark the state complete and set last updated.
  7. Log one line per cycle: objects refreshed, objects failed, rows written, pending left, seconds.
  8. Expose a refresh-everything helper for tests; point the `make_forecast` and `observe` fixtures' callers at it so the existing `test_read_comparison.py` expectations run through stored rows.
- **Execution note:** Port the existing comparison tests to the stored path first and keep their expected values unchanged, except the night-range case, whose expectation is restated under R8 (AE6); the rest are the R10 oracle.
- **Patterns to follow:** `housekeeping_lock` and `sweep_pending` in `consume_alerts.py` and `intake/engine.py`; set-based SQL in `0006_copy_outcomes.py`.
- **Test scenarios:**
  - Covers AE1. After a refresh, adding a newer forecast and refreshing again moves the measurement to the newer forecast.
  - Covers AE3. Deleting a compared point directly and refreshing removes its row and its histogram count, because the fingerprint's point count changed.
  - Running the pending sweep on a qualified object with a discarded early detection leaves its stored rows unchanged (the KTD7 invariant).
  - Covers AE4. Before the first complete cycle the state is building; after a cycle that drains everything it is complete with a last-updated time.
  - A second refresh with no input changes recomputes nothing.
  - A new light-curve point on one object recomputes only that object.
  - A new point observed earlier than the object's newest point, added in the same interval as a sweep deletion of another point, still triggers a recompute.
  - An object whose computation raises is logged and skipped; the other objects are refreshed and the state still reaches complete.
  - An object with many forecasts decodes only the forecasts assigned to a measurement (count the payload decodes).
  - A time cap of zero leaves objects pending and the state unchanged; the next cycle finishes them.
  - Changing the rules version clears rows, returns to building, and rebuilds.
  - With the lock held by another connection, the refresh returns skipped and writes nothing (`TransactionTestCase`).
  - All existing `test_read_comparison.py` cases pass through the stored path with unchanged expectations, except the night-range case, restated under R8 (AE6).
- **Verification:** Tests pass; a refresh over the fixtures writes the same rows as the pre-change computation for ranges ending tonight.

### U4. Consumer integration

- **Goal:** Run the refresh from the consumer loop on its interval (KTD1).
- **Requirements:** R2, R7.
- **Dependencies:** U3.
- **Files:** `app/seldon/management/commands/consume_alerts.py`, `app/seldon/tests/test_consume_alerts.py`.
- **Approach:**
  1. Add a refresh step to `_cycle` after the sweep, with an interval and a time-cap constructor argument and matching command flags with code defaults (2 minutes, 10 seconds).
  2. Copy `_sweep_if_due`'s scheduling and error handling: a concurrency conflict warns and retries next cycle, any other database error resets the connection and backs off.
- **Patterns to follow:** `_sweep_if_due` and its `--sweep-minutes` flag.
- **Test scenarios:**
  - With a `FakeClock`, the first cycle refreshes and the next refresh waits for the interval to pass.
  - A database error during refresh makes the cycle back off as the sweep's error does, and intake resumes after.
- **Verification:** Consumer tests pass with every consumer built on a `FakeClock`.

### U5. Stored read path and API

- **Goal:** Serve the comparison from stored rows with the current response shape plus last-updated and building fields (KTD6).
- **Requirements:** R1, R3, R4, R5, R6, R10.
- **Dependencies:** U1, U3.
- **Files:** `app/seldon/read/comparison.py`, `app/seldon/api/views.py`, `app/seldon/tests/test_api.py`, `app/seldon/tests/test_read_comparison.py`.
- **Approach:**
  1. A read function takes the night range, limit and offset, and returns the definition, note, range, flux unit, one page of rows, total, per-band histograms, last-updated time and building flag; total and histograms sum the per-night counts (KTD6).
  2. While building, it returns no rows, a total of zero and no histograms.
  3. The view passes paging through instead of slicing.
- **Patterns to follow:** `recent_objects` in `app/seldon/read/objects.py` for paged reads; `ComparisonEndpointTests` in `test_api.py`.
- **Test scenarios:**
  - Rows arrive largest absolute residual first, with ties broken by row id, and offset 2 skips exactly two rows.
  - Histograms from stored bins equal the counts the old computation produced for the same fixtures.
  - The range filter uses forecast night, so a row whose forecast night is outside the range is excluded.
  - Covers AE4. In the building state the API returns building true, no rows and total 0.
  - The response keeps every existing field and adds the last-updated time.
- **Verification:** API and read tests pass; no request path imports the refresh or computation modules.

### U6. Page status line

- **Goal:** Show the last-updated time and the building notice on the page (R2, R3).
- **Requirements:** R2, R3.
- **Dependencies:** U5.
- **Files:** `app/seldon/web/static/web/comparison.js`, `app/seldon/tests/test_web.py`.
- **Approach:** Add a second subtle line with the last-updated time beside the night-range line; while building, show the building message in place of the empty-state message and draw no histograms.
- **Patterns to follow:** The existing `replaceChildren` status line and `seldon.utc` formatting in `comparison.js`.
- **Test scenarios:** Test expectation: none -- the page has no script test harness; `test_web.py` keeps checking that the page serves its script, and the API tests cover the data it shows.
- **Verification:** Loading `/comparison` against a seeded local database shows the status line, and the building message before the first complete refresh.

---

## Verification Contract

| Check | How | Done when |
|---|---|---|
| Service test suite | `run/seldonctl slim_dev test`, or on a workstation where port 8000 is taken, `manage.py test seldon.tests` in a one-off `docker compose ... run --rm --no-deps -T app` container | All tests pass, including the ported comparison tests with unchanged expectations apart from the night-range case restated under R8 |
| Migrations | `manage.py makemigrations --check --dry-run` in the app container | No changes reported |
| Formatting | `black --check` on changed Python files | Clean |
| Scale measurement | Seed 2k, 8k and ~23k flux forecasts with ~89 KB payloads and about 30 light-curve points per object in a throwaway test database, run the refresh to completion, then time and memory-profile comparison requests for the first page and a deep offset | Web-process peak memory and the count and histogram query time stay flat across the three sizes; first-page request time stays flat; every request, deep offsets included, is under the 5 s budget; the page-query time per size is recorded; each refresh cycle, including its fingerprint query, stays under its time cap and the build completes |

## Definition of Done

- U1-U6 are implemented and their test scenarios pass.
- The scale measurement's numbers are recorded in the pull request description.
- No web request path reads `Product.payload`.
- Abandoned-attempt code and the retired `forecast_comparison` are removed, with no dead imports left.
- The pull request references scimma/seldon-service#26.
