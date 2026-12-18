---
title: Lean Object Detail Response - Plan
type: fix
date: 2026-12-17
topic: object-detail-lean-grids
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Lean Object Detail Response - Plan

## Goal Capsule

- **Objective:** Astronomers shown the DEV site at the AAS preview in January 2027 can open any object page, including the longest-lived objects, and see its default plot within a couple of seconds; the grid data that opening an object loads and sends no longer grows with the forecasts stored for it.
- **Means:** The object response carries a full flux grid only for each deployment head's newest flux forecast; any older forecast's grid is fetched on its own when someone asks for it (KD1, KD3).
- **Product authority:** The object page keeps the content and default selection specified in `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md`; this plan changes what the object response carries and when the page fetches it. The Product Contract below outranks any later Planning Contract.
- **Execution profile:** One pull request on a feature branch, units U1-U4 in order. No gitops change in this PR; the release and image bump follow the usual DEV release steps after merge.
- **Stop conditions:** Stop and report if the off-cluster measurement in the Verification Contract shows the default response for `313853517410336842` over 2 MB or its request memory still growing with its flux forecasts, or if class probabilities cannot be read without loading whole payloads (KTD4).
- **Who finishes:** `ce-work` implements and verifies; the branch is pushed to the `bot` remote and a ready-for-review PR opened on `scimma/seldon-service`; the maintainer reviews, merges, tags and bumps DEV.
- **Issue of record:** None; this is item 2 of the 2026-12-17 DEV handoff (finding from the scimma/seldon-service#46 review). Related: scimma/seldon-service#48 (no browser tests for page scripts).
- **Product Contract preservation:** Product Contract unchanged, except that the three questions deferred to planning are now answered by KTD1, KTD6 and KTD7 and removed from Outstanding Questions.
- **Open blockers:** None.

---

## Product Contract

### Summary

The object endpoint lists every outcome as today but sends a full flux grid only for each deployment head's newest flux forecast, which is what the object page plots by default. Any older forecast's grid is available by its own request, and the page fetches it when someone ticks that forecast. The lean shape is the API's default for every caller.

### Problem Frame

The service will be previewed to astronomers at the AAS meeting soon after the holidays. DEV is marked Preview, but a stalled or failing object page in front of interested astronomers is the first impression to avoid.

Today `/api/v0/objects/<dia_object_id>` returns every forecast's full flux grid, up to about 2,766 points each. For object `313853517410336842` (792 products on 2026-12-17) that is 49.7 MB, taking about 6 s, which is already over the 5 s API request budget. One such request costs about 215 MiB of web memory, and the response grows with every detection. Release 0.4.1 removed the stored input light curves from this read, so memory is no longer the limit today, but at a few times the current size it will be again (`docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md`).

Almost none of that payload is drawn. The page plots only the newest outcome and newest flux forecast of each deployment head unless someone ticks an older one, and for unticked forecasts it reads nothing from the grid except whether one exists.

### Key Decisions

- KD1. **Lean is the API default, not a page-only option.** Fast for anyone trying the API during the demo, and allowed because the API is `v0` and every response is labeled `unstable`. Governs R5. (session-settled: user-directed -- chosen over keeping full grids by default with a page opt-out, and over lean by default with a parameter that returns every grid: the raw API URL would otherwise still pull about 50 MB, and the user did not want a bulk path kept.)
- KD2. **The success bar is "fast on any object", not "never fails" or "everything preloaded".** Governs R3, R7, R8 and the Success Criteria. (session-settled: user-directed -- chosen over accepting slow pages that never 502, and over keeping every grid preloaded with a faster first load: the grid cost must stop growing with history.)
- KD3. **Grids are sent for the newest flux forecast per deployment head, not for the newest N detections.** It matches the page's default selection, so the default view needs no further request, and its cost depends on the number of heads rather than on history. Governs R3, R8. (session-settled: user-approved -- chosen over the newest N detections and over compressing the full response: both leave a cost that grows with heads or history.)

### Requirements

**Object response**

- R1. The object response lists every outcome of every deployment head with all of today's fields except the flux grid.
- R2. Each outcome states whether it has a flux forecast, without carrying the grid.
- R3. Each deployment head (one package version's head) carries the full flux grid only for its newest outcome that has a flux forecast.
- R4. A caller can fetch the full flux grid of any one outcome by its own request, using only identifiers present in the object response.
- R5. No endpoint or option returns all of an object's flux grids in bulk; the default response (R3) and single-outcome requests (R4) are not bulk.
- R6. A grid fetched on its own carries the same values, units and zero points as the same grid in today's object response.
- R7. The object read loads from the database no flux grid other than those it sends, so whether an outcome has a flux forecast (R2) comes from its stored kind, not its grid.

**Object page**

- R8. The page shows today's default plot from the object response alone, with no further request.
- R9. Ticking an older forecast fetches its grid and adds it to the plot, showing that forecast as loading until the grid arrives.
- R10. If an older forecast's grid cannot be fetched, the forecast stays ticked and shows the error, and unticking and ticking it again retries.
- R11. Unticking a forecast while its grid is loading discards the late result.
- R12. The forecast list shows the same information for every outcome as it does today.

**API callers**

- R13. `CHANGELOG.md` records the response change and how to fetch an older forecast's grid, so script authors can find it.

### Acceptance Examples

- AE1. **Covers R1, R3.** **Given** an object with three heads of one deployment, each with a flux forecast on every one of 264 detections, **when** its object response is requested, **then** it lists all 792 outcomes and carries exactly three full grids.
- AE2. **Covers R3, R8.** **Given** a deployment head whose newest outcome is a refusal and whose newest flux forecast is three detections earlier, **when** the page opens, **then** that earlier forecast's grid is in the object response and is plotted by default, as today.
- AE3. **Covers R3.** **Given** a deployment head that produces class probabilities and no flux forecast, **when** the object response is requested, **then** that head carries no grid and its outcomes state they have no flux forecast.
- AE4. **Covers R4, R6.** **Given** an outcome listed in the object response with a flux forecast, **when** its grid is requested on its own, **then** the grid matches what today's object response carries for it.
- AE5. **Covers R4.** **Given** an outcome with no flux forecast, or an identifier that names no outcome, **when** its grid is requested, **then** the API answers with a not-found error in its usual error shape.
- AE6. **Covers R9, R10.** **Given** the object page is open, **when** someone ticks an older forecast and its grid request fails, **then** that forecast stays ticked and says the grid could not be loaded, the forecasts already plotted remain, and unticking and ticking it again requests the grid again.
- AE7. **Covers R11.** **Given** someone has ticked an older forecast whose grid is still loading, **when** they untick it before the grid arrives, **then** the grid is not plotted when it arrives.

### Success Criteria

- On DEV, the default object response for `313853517410336842` drops from 49.7 MB to roughly the outcome list plus a few grids (estimated well under 2 MB: about 0.5-1 KB per outcome), and returns well inside the 5 s API request budget.
- Adding detections to an object adds only outcome records to the default response, never grid data; the outcome list's own growth is accepted (Dependencies / Assumptions).
- For that object, web memory per object request no longer grows with its number of flux forecasts, measured off-cluster as in the OOM learning (R7).
- That object's page shows its default plot within about 2 s from a browser on an ordinary network, checked before the AAS preview.

### Scope Boundaries

- Response compression on the wire (gzip or similar). Grids compress well; it may still be worth doing separately.
- Pruning or compacting stored flux grids in the database.
- A bulk "every grid for this object" request (rejected under KD1).
- Paging the outcome list itself.
- The OOMKilled alert and response-size field on the API request log line (handoff item 3).
- Nights page latency (scimma/seldon-service#36).

### Dependencies / Assumptions

- The work has to reach DEV as a release plus gitops image bump before the AAS preview in early January 2027; the exact date has not been confirmed.
- One flux grid is bounded (six bands, one point a day, from first observation to 60 days past the last; spans over 400 days are refused at intake), giving at most about 2,766 points. The read path does not enforce this, so the bound holds only while model packages honor the grid.
- An outcome record without its grid is about 0.5-1 KB of JSON; the outcome list's linear growth at that rate is acceptable for the preview.
- Nothing in this repository other than the object page calls `/api/v0/objects/<id>`; `alert_report` uses the grid-free object report and is unaffected.

### Outstanding Questions

**Resolve Before Planning**

- None.

**Deferred to Planning**

- None; answered by KTD1, KTD6 and KTD7.

### Sources / Research

- `app/seldon/read/objects.py` -- `flux_series` (grid conversion), `_detail_fields`, `_object_records` (the `.defer("product__light_curve")` precedent and the `detailed` flag), `object_detail` (series grouping).
- `app/seldon/api/views.py` -- `object_page`, which reads no query parameters; list endpoints' `limit`/`offset` paging.
- `app/seldon/api/guard.py` -- `unstable` label on every response, request budget, request log line.
- `app/seldon/web/static/web/object.js` -- single fetch of the object detail, default selection of the newest outcome and newest flux forecast per series, plot reads only selected entries, `outcomeKind` checks only whether `flux_series` exists.
- `app/seldon/domain/intake/grid.py` -- grid shape and the 400-day span limit.
- `docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md` -- measurements for object `313853517410336842` and the original idea this plan develops.
- `docs/plans/2026-12-08-0622-fix-forecast-comparison-precompute-plan.md` -- the nearest precedent: no web request reads forecast payloads it does not show.
- `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md` -- reading one key of a JSON column through a key lookup instead of loading the column (KTD4).
- `app/seldon/read/comparison.py` -- forecasts are already identified in the API by detection, package and head, never by a product id (KTD1).
- `docs/grounding/object-detail-lean-grids.md` -- quotes with `file:line` pointers gathered for this work.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **An older forecast is addressed by its natural key: `GET /api/v0/objects/<dia_object_id>/forecasts/<dia_source_id>` with required query parameters `package_name`, `package_version` and `head`.** Every outcome record already carries these four values, and the unique constraints on detection, deployment and claim make them name at most one outcome. The comparison API identifies forecasts the same way, and no product id appears anywhere in the API. Package and head names are free text, so they go in the query string, which `fetchApi` already encodes. Serves R4.
- KTD2. **Every outcome in the object detail gets a boolean `has_flux_series`; `flux_series` stays on every outcome, holding the grid for the deployment head's newest flux forecast and `null` for the rest.** The grid itself is what R1 withholds; the `flux_series` key stays, so the plot code and the sent grid's shape are unchanged. The flag removes the ambiguity of a `null` grid for scripts. Both live in the detail fields only, so the `alert_report` object report is unchanged. Serves R1, R2, R3.
- KTD3. **"Newest" means the last outcome, in the deployment head's existing order (observation order, then stored order), whose output kind is a flux series.** Each deployment head is one entry of the response's `series` list. That is exactly the forecast `object.js` already selects by default, so the default plot does not change. A forecast stored late for an earlier detection is therefore not the newest. Serves R3, R8.
- KTD4. **The shared claim query defers the whole product payload and reads class probabilities through a JSON key lookup that runs only for class-probabilities products; the chosen grids load in one extra query by product id, only for the object detail.** The lookup sits inside a condition on `output_kind`, because Postgres decompresses a whole `jsonb` value to extract one key, and an unconditional lookup would unpack every stored grid on each request. Deferring alone would make Django load each payload lazily, one query per product, because `predicted_class` and the detail fields read it. Whether an outcome has a flux forecast comes from `output_kind`, which matches today's behavior exactly. The existing light-curve deferral stays. Serves R7.
- KTD5. **The single-forecast response wraps the grid with its identifiers: `dia_object_id`, `dia_source_id`, `package_name`, `package_version`, `head`, `deployment` and `flux_series`, the grid built by the existing `flux_series` conversion.** Every lookup miss is `404 forecast_not_found`: unknown object, a detection of another object, an unknown deployment or head, an unsettled outcome, a refusal or failure, or a product that is not a flux series. A missing or empty query parameter is `400 invalid_parameter`. The lookup does not filter on retired deployments, matching the object read. Serves R4, R5, R6.
- KTD6. **The page keeps a grid state per forecast entry (idle, loading, loaded, failed) with a request generation counter, and one rule in its update step fetches every selected entry that has a flux forecast and is idle.** Loading and failed entries are skipped, so ticking another forecast never retries a failed one or repeats a request in flight. The default selection then goes through the same path as a tick. A fetched grid is written into the outcome's `flux_series`, so the plot code is unchanged, and it is kept for the visit. Unticking resets a loading or failed entry to idle and bumps its generation, so a late response is dropped and ticking again retries. Loading and error text appear in the forecast's description card, the error in the existing `message error` style with `role="alert"`. Every place that tests `flux_series` to mean "has a flux forecast" tests `has_flux_series` instead. Serves R8, R9, R10, R11, R12.
- KTD7. **A query-shape test guards R7: with several flux forecasts per deployment head, the whole payload column is selected in exactly one query, and that query returns at most one row per flux head.** The test must tell a whole-column select from the key lookup, because the lookup's SQL also names the payload column, so the #46 substring check would misfire. Serves R7.

### High-Level Technical Design

Request flow for an object page, after the change:

```mermaid
sequenceDiagram
  participant P as Object page
  participant A as Object API
  participant R as Object read
  participant D as Database
  P->>A: GET objects/<id>
  A->>R: object detail
  R->>D: claims with products, payload deferred, probabilities by key lookup
  R->>R: mark has_flux_series, pick newest flux outcome per deployment head (KTD3)
  R->>D: payloads of the picked products only (one query, at most one row per head)
  A-->>P: every outcome, grids only for the picked ones
  P->>A: on tick: GET objects/<id>/forecasts/<dia_source_id>?package_name&package_version&head
  A-->>P: that outcome's grid (KTD5)
```

Grid state of one forecast entry on the page (KTD6):

```mermaid
stateDiagram-v2
  [*] --> loaded: grid came with the object response
  [*] --> idle: grid not sent
  idle --> loading: selected (tick or default)
  loading --> loaded: response for current generation
  loading --> failed: request failed
  loading --> idle: unticked (generation bumped, late response dropped)
  failed --> idle: unticked
  loaded --> loaded: untick and tick again (no request)
```

### Assumptions

- Test fixtures use short grids, so tests prove query shape and response shape, not memory; memory and size are proven by the off-cluster measurement in the Verification Contract.
- Model packages keep honoring the grid bound in Dependencies / Assumptions; the read path still does not enforce it.

### Scope additions from planning

- **Deferred to Follow-Up Work:** a browser test harness for the page scripts (scimma/seldon-service#48). Until it exists, page behavior is verified by hand.
- **Considered, not built:** batching several tick requests into one. Rapid ticking costs one small request and one redraw each, which is acceptable, and a batch request edges toward the bulk option R5 forbids. Evidence that would change this: readers routinely ticking dozens of forecasts at once.

---

## Implementation Units

### U1. Lean object read

**Goal:** The object detail sends every outcome, marks which have a flux forecast, and loads and sends grids only for each deployment head's newest flux forecast.

**Requirements:** R1, R2, R3, R7; KTD2, KTD3, KTD4, KTD7; AE1, AE2, AE3.

**Dependencies:** None.

**Files:**
- Modify `app/seldon/read/objects.py`
- Test `app/seldon/tests/test_read_objects.py`
- Must keep passing unchanged: `app/seldon/tests/test_alert_report.py` (object report through the shared query), `app/seldon/tests/test_api.py` (object endpoint)

**Approach:**
1. In the shared claim query, defer the product payload as well as the light curve, and annotate the class probabilities through a JSON key lookup on the payload, wrapped in a condition so it is evaluated only when `output_kind` is class probabilities (KTD4).
2. Make `predicted_class` and the detail fields read that annotated value instead of the product payload, so neither the report nor the detail triggers a lazy load.
3. In the detail fields, set `has_flux_series` from `output_kind` and leave `flux_series` empty.
4. In `object_detail`, after grouping, pick each deployment head's newest flux outcome (KTD3), load those payloads in one query, and fill their `flux_series` with the existing conversion.

**Patterns to follow:** the `.defer("product__light_curve")` change from #46 in the same function; the key-lookup approach in `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md`; fixtures and helpers in `test_read_objects.py` and `test_alert_report.py` (`make_outcome`, `make_detection`, `make_deployment`).

**Test scenarios:**
- Covers AE1. One deployment with a flux head forecasting on three detections and a class-probabilities head: every outcome is listed, all three flux outcomes have `has_flux_series` true, and only the newest carries a grid.
- Covers AE2. The existing fixture head whose newest outcome is a failure: the grid is on the earlier flux product, and the failure has `has_flux_series` false.
- Covers AE3. A class-probabilities head: no grid, `has_flux_series` false, `probabilities` and `predicted_class` as before.
- Two versions of a package forecasting the same object: each deployment head carries its own newest grid.
- A flux forecast stored later for an earlier detection: the newest by observation order still carries the grid, not the late-stored one.
- Query shape (KTD7): with several flux forecasts per head, the whole payload is selected in exactly one query and that query returns at most one row per flux head, and the probabilities key lookup appears only inside the output-kind condition.
- An object with no flux heads: no query selects the whole payload.
- The sent grid keeps the nJy conversion and zero points (existing light-curve-unit test still passes).

**Verification:** New and existing read, report and API tests pass; the query-shape test fails if the payload deferral is removed.

### U2. Single-forecast read and endpoint

**Goal:** Any one outcome's grid can be fetched on its own by the identifiers in the object response.

**Requirements:** R4, R5, R6; KTD1, KTD5; AE4, AE5.

**Dependencies:** U1.

**Files:**
- Modify `app/seldon/read/objects.py` (single-forecast read)
- Modify `app/seldon/api/views.py` (new view, module docstring listing the endpoint and its parameters)
- Modify `app/seldon/api/urls.py` (route before the catch-all)
- Test `app/seldon/tests/test_api.py`, `app/seldon/tests/test_read_objects.py`

**Approach:**
1. Add a read that finds the settled claim by object, detection, package name, package version and head, and returns the wrapped grid (KTD5) or `None`.
2. Add a view that validates the two path ids with `_identifier`, requires the three query parameters non-empty, and maps `None` to `forecast_not_found`.
3. Register `objects/<dia_object_id>/forecasts/<dia_source_id>` before the catch-all.

**Patterns to follow:** `object_page` and `_identifier` in `app/seldon/api/views.py`; `ApiError` and `api_response` in `app/seldon/api/guard.py`; `ObjectEndpointTests` and the `get` helper in `test_api.py`.

**Test scenarios:**
- Covers AE4. The grid fetched for the newest flux forecast equals the grid the object response carries for it.
- An older flux forecast returns its own grid, converted to nJy like the object response.
- Covers AE5. A class-probabilities outcome returns 404 `forecast_not_found`.
- Covers AE5. A detection with no outcome for that head, a refusal, an unknown version, and an unknown object each return 404 `forecast_not_found`.
- A `dia_source_id` belonging to another object returns 404 `forecast_not_found`.
- A missing or empty `package_name`, `package_version` or `head` returns 400 `invalid_parameter`.
- A non-integer object or detection id returns 400 `invalid_parameter`.
- The response carries `api_status` `unstable`, string ids, and the identifying fields.
- A retired deployment's forecast is still served.

**Verification:** API and read tests pass; the existing catch-all 404 test still passes.

### U3. Object page loads older grids on tick

**Goal:** The page plots its default from the object response alone and fetches an older grid when someone ticks it, with loading, error, retry and untick behavior.

**Requirements:** R8, R9, R10, R11, R12; KTD6; AE2, AE6, AE7.

**Dependencies:** U1, U2.

**Files:**
- Modify `app/seldon/web/static/web/object.js`
- Modify `app/seldon/web/templates/web/object.html` (help text: an earlier forecast loads when ticked)
- Must keep passing: `app/seldon/tests/test_web.py`

**Approach:**
1. Switch `outcomeKind`, the default-selection scan, the bands line in `describe` and its no-forecast fallback from `flux_series` to `has_flux_series`.
2. Add per-entry grid state and generation (KTD6); in the update step, fetch each selected, idle entry with a flux forecast, then redraw.
3. Show loading and error in the entry's description card; reset on untick.

**Patterns to follow:** `fetchApi` and `message` in `app/seldon/web/static/web/common.js`; `.message.error` in `site.css`.

**Test scenarios:**
- Test expectation: no automated coverage is possible yet; the repository has no browser test harness (scimma/seldon-service#48). Verify by hand with the checklist in the Verification Contract.

**Verification:** The manual checklist passes; `test_web.py` passes.

### U4. Changelog entry for API callers

**Goal:** Script authors can find what changed in the object response and how to fetch an older grid.

**Requirements:** R13.

**Dependencies:** U1, U2.

**Files:**
- Modify `CHANGELOG.md` (`[Unreleased]`, under `### Changed`)

**Approach:** One entry naming `/api/v0/objects/<id>`: `flux_series` now holds a grid only for each deployment head's newest flux forecast, `has_flux_series` tells whether an outcome has one, and older grids come from the new forecasts endpoint with its three query parameters. Follow the prose-bullet style of the #46 entry.

**Test scenarios:**
- Test expectation: none -- documentation only.

**Verification:** The entry names the endpoint, the flag and the new URL.

---

## Verification Contract

| Check | How | Done when |
|---|---|---|
| Unit and API tests | Start only the db: `docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml --env-file env/.env.default --env-file env/.env.dev --profile slim_dev up -d --wait db`, then the same flags with `run --rm --no-deps app python manage.py test --noinput seldon` | All pass, including U1 and U2 scenarios |
| Formatting | `black --check` on changed Python files (black runs on the host) | Clean |
| Off-cluster measurement | Export object `313853517410336842`'s rows read-only from DEV once and replay them in a throwaway local test, measuring peak memory and response size as in `docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md`, twice from the same export: all detections, then about the first half; never measure by requesting the object on DEV repeatedly | Default response well under 2 MB; between the two runs, peak memory grows negligibly next to the 215 MiB pre-change figure and response size grows only by outcome records; server time well inside the 5 s budget |
| Manual page check | Local db plus a one-off app container serving the page (never the consumer), with the replayed object loaded | Default plot matches today's (AE2); ticking an older forecast shows loading then the line; a failed fetch (stop the app mid-test or use a bad identifier) leaves it ticked with an error, and untick plus tick retries (AE6); unticking during a slow load does not draw the line later (AE7); the forecast list text is unchanged |
| Post-deploy DEV check | After the maintainer releases and bumps DEV, one request each to the object page and `/api/v0/objects/313853517410336842`, and one older-forecast request | 200s; API body size and time in line with the measurement; web restarts stay 0 |
| Post-deploy browser timing | After the DEV bump, open `/objects/313853517410336842` in a browser on an ordinary network, with the cache cleared, and time from navigation until the default plot is visible (by hand with the browser's developer tools, or with `ce-test-browser`) | Default plot visible within about 2 s; the time is recorded in the PR or release notes |

---

## Definition of Done

- R1-R13 hold, and U1-U4 are complete with their test scenarios.
- The test suite passes and changed Python is formatted with `black`.
- The off-cluster measurement and the manual page checklist pass, and their numbers are recorded in the PR description.
- No dead-end or experimental code from abandoned approaches remains in the diff.
- This plan and `docs/grounding/object-detail-lean-grids.md` are committed in the same PR as their own `docs:` commit.
- The PR is open on `scimma/seldon-service` from the `bot` remote; until the maintainer merges it, the merge is pending, and the release, DEV bump and post-deploy check follow.

---

## Post-deploy Results

Shipped in scimma/seldon-service#49, released as v0.5.0 (#50), and deployed
to DEV by ncsa-caps-rse/seldon-k8s-gitops!22. Checked on 2026-12-18 against
object `313853517410336842` (795 outcomes, 265 of them flux forecasts).

| Check | Result |
|---|---|
| Post-deploy DEV check | Object page 200. `/api/v0/objects/313853517410336842` 200, 1.4 MB, 0.7 s, carrying grids for 2 of the 265 flux forecasts (the newest of each deployment). One older forecast from `/forecasts/171303963714387990` 200, 182 KB, 0.2 s. Web restarts 0. |
| Post-deploy browser timing | Default plot visible 1.53 s after navigation from a fresh browser session, then 0.68 s and 0.55 s on two reloads; the object API call inside the page took 0.29 to 0.36 s. Timed with a headless browser, measuring until the plot held its traces. |

Both are within the Verification Contract's bounds. Before the change this
object's page answered 502 on DEV.
