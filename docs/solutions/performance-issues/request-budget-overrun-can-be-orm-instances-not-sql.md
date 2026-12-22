---
title: An API request over its time budget can be paying for Django model instances, not SQL
date: 2026-12-08
last_updated: 2026-12-22
category: performance-issues
module: read-api
problem_type: performance_issue
component: api_layer
symptoms:
  - "The Nights page shows: The API returned an error (HTTP 400). The request exceeded the per-request time budget."
  - "/api/v0/nights answers 400 query_too_expensive after about 5.4 s, while a range without products answers in under 0.5 s"
  - "A single busy night (/api/v0/nights/2026-12-07) answers 200 but takes about 4.6 s of the 5 s budget"
root_cause: wrong_api
resolution_type: code_fix
severity: medium
tags: [api, budget, query-too-expensive, nights, latency, orm, values-list, select-related, profiling, cprofile, dev, precompute, stored-summary]
---

# An API request over its time budget can be paying for Django model instances, not SQL

## Problem

The Nights page failed on DEV (scimma/seldon-service#32). `/api/v0/nights` recomputes
publish-to-stored latency at request time, and after a 41,094-product night (the Babamul
burst of 2026-12-07) the request ran past the 5 s budget that `run_guarded` in
`app/seldon/api/guard.py` enforces (`SELDON_API_REQUEST_BUDGET_SECONDS`, default 5 in
`resolve_api_budget` in `app/seldon_project/settings.py`). The guard answers
`400 query_too_expensive` once the wall-clock deadline is past, whether the time went to
Postgres or to Python.

**Correction (2026-12-19).** The read-path fix below was right about where the time went,
but it held only ten days. The request stayed linear in products per range, and the
14-night default reached the budget again at ordinary volumes (scimma/seldon-service#36).
Stored per-night summaries replaced it in scimma/seldon-service#52 (release 0.6.0). See
"Update: the read-path fix bought ten days" below before reusing this doc's advice against
precompute.

## Symptoms

- The page shows the guard's fixed message: "The request exceeded the per-request time
  budget. Retrying the same request will not help; ask for a shorter range or a smaller page."
- The time tracks the number of products in the range, not the number of nights: eleven
  quiet nights took 0.44 s, one night with 4,536 products 0.55 s, the 41,094-product night
  4.7 s.
- The web container was not CPU-throttled (0.35% of CFS periods over the hour), so the slow
  part was not a starved pod.

## What Didn't Work

- **Reading the message as "the SQL is too expensive".** The message, the error code
  `query_too_expensive`, and the advice to ask for a shorter range all point at the
  database. Postgres was not the problem: with `DEBUG` on, `connection.queries` summed to
  0.84 s of the 4.04 s that `_latency_groups` took for the busy night, timed
in the pod's shell (the 4.7 s above is the whole API request, coverage included).
- **Assuming it was #26 again.** The handoff written before the investigation guessed it was
  "the same pattern as #26", unverified (session history). #26 (forecast comparison, fixed in
  scimma/seldon-service#31) was fixed by moving the work out of the request into stored rows
  that a consumer job refreshes. Following that precedent here would have meant a new table,
  migration and refresh job for a problem a read-path rewrite fixes. The diagnosis was right
  (Postgres was not the cost), but the conclusion was not: #36 needed that table, migration
  and job ten days later. A correct diagnosis of *where* the time goes does not tell you
  whether the fixed cost will *stay* under the budget.

## Solution

Profile before choosing the fix. In the DEV web pod, read-only:

```bash
kubectl -n seldon-service exec -i deploy/web -c web -- python manage.py shell < profile.py
```

with a script that sets `settings.DEBUG = True`, calls the read function under
`cProfile.Profile()`, and prints `connection.queries` times next to `pstats` sorted by
cumulative and by internal time. For the busy night that showed, of 7.3 s under the profiler:

- about 181,000 `Model.__init__`/`from_db` calls: `select_related` across Product,
  OutcomeClaim, Detection and ModelDeployment, plus a full `Delivery` instance per delivery;
- 41,094 JSON decodes of each detection's whole `qualification`, to read two keys of its
  `qualifying_event`;
- about 157,000 datetime parses, and 0.35 s formatting `IN (...)` lists of 41,000 ids;
- and `nightly_summary` (since #52, `live_nightly_summary`) calling `_latency_groups` once
  per night, so a 14-night page ran its queries 14 times.

The fix in `app/seldon/read/nights.py` keeps every rule and changes only how rows are read
(it shipped in scimma/seldon-service#35, for issue scimma/seldon-service#32):

- `values_list(...)` tuples instead of model instances; the delivery is a small
  `DeliveryTimes` named tuple;
- the two `qualifying_event` keys selected through the lookup path
  `"claim__detection__qualification__qualifying_event__dia_source_id"` (a `KeyTransform`),
  which Django decodes as JSON, so a JSON number still compares equal to the integer
  `dia_source_id`;
- subqueries (`products.values("claim__detection_id")`) instead of id lists;
- a `per_night` option so the summary (since #52, `live_nightly_summary`) reads latency
  once for the whole range and buckets by `night_of(stored_at)`.

Before shipping, compare old and new on live data without deploying: in the same
`manage.py shell`, `exec` the candidate module's source into a `types.ModuleType` and call
both `nightly_summary` versions on the same range. They were identical, and the 14-night
summary went from 4.9-5.0 s to 1.7-2.0 s.

## Why This Works

The budget is wall-clock time in one gunicorn worker, and that worker spent most of it
building and discarding Python objects. Reading tuples skips model construction and field
descriptors, selecting two JSON keys skips decoding the whole document, and one pass per
range removes the per-night repetition. The SQL itself barely changed.

Two traps in the rewrite:

- `KT("claim__detection__qualification__...")` does not follow a relation; Postgres rejects
  it (`operator does not exist: bigint #>> unknown`). `KT()` on an annotated field works but
  returns **text**, so `"41" == 41` is false and the qualifying broker is never chosen. The
  plain lookup path keeps the JSON type.
- On DEV, `qualifying_event.dia_source_id` is stored as a JSON number (checked with
  `jsonb_typeof`); a rewrite that compares strings would hide that difference.

## Update: the read-path fix bought ten days

On 2026-12-18 the 14-night default of `/api/v0/nights` took 4.6 to 5.1 s on DEV and failed
intermittently with `query_too_expensive`. Shorter ranges showed the cost still tracked
products: 1 night 0.6 s, 3 nights 1.4 s, 7 nights 2.9 s, 10 nights 3.1 s. The range now
held three busy nights instead of one: about 41,000 products on 2026-12-07, 36,000 on
2026-12-14 and 21,000 on 2026-12-16.

The prediction in the first version of this doc failed because it compared the wrong
quantity. It asked when a *night* would reach several times the 2026-12-07 volume. The
request pays for every product in the *range*, and Rubin's bursts recur, so the products
in a 14-night window add up within a week or two with no growth in per-night volume at
all. The headroom the rewrite bought (14 nights in 1.7-2.0 s) was about two more busy
nights.

The fix in scimma/seldon-service#52 takes the per-request cost off the volume entirely:

- `NightSummary` rows (`app/seldon/models.py`) hold each night's figures, exactly as
  `live_nightly_summary` in `app/seldon/read/nights.py` computes them (`night_figures`). A
  request reads them through `nightly_summary` in a fixed number of queries. The test
  `test_query_count_is_the_same_for_one_fourteen_and_thirty_one_nights` in
  `app/seldon/tests/test_read_nights.py` holds that.
- The `summarize_nights` command (`app/seldon/management/commands/summarize_nights.py`,
  logic in `app/seldon/read/night_store.py`) recomputes the current night, any night with
  no stored summary, and any older night whose input fingerprint changed, under an
  advisory lock and a time cap. The fingerprint counts detections by observation night, state
  and whether their light curve was released, outcome claims per head and state, products by stored night per head, the newest
  head revision, and the summary rules version. It runs every 5 minutes as a Kubernetes
  CronJob outside the alert consumer (ncsa-caps-rse/seldon-k8s-gitops!23). The comparison
  refresh, by contrast, runs inside the consumer
  (`docs/solutions/broker-intake/consumer-housekeeping-for-derived-data-must-not-stop-intake.md`).
- A night the job has not yet stored under the current rules is returned as `pending` with
  only its alert counts, so the page stays inside the budget even before the job has run.

On DEV after the deploy (2026-12-18), the first run stored all 293 nights in 11.6 s, and a
steady-state run recomputes one night in 0.3 s. Requests for 14 or 31 nights answer in
0.11-0.15 s once warm (the first request after the rollout took 0.39 s). The stored
figures for 2026-12-07, 2026-12-14, 2026-12-16 and 2026-12-17 matched
`live_nightly_summary` run on the same data.

## Prevention

- When a request hits `query_too_expensive`, split the time into SQL and Python before
  picking a fix: that tells you *what* to make cheaper. Then ask separately how the remaining
  cost scales. If it still grows with accumulated rows in the requested range (products,
  forecasts, detections), a faster read path only buys time; bound the per-request work by
  storing the result, as #31 did for the comparison and #52 for the nights.
- `NightlySummaryTests.test_query_count_does_not_grow_with_the_range` in
  `app/seldon/tests/test_read_nights.py` fails if latency goes back to one read per night.
  Since #52 it guards the live path the job runs; the request path is guarded by
  `test_query_count_is_the_same_for_one_fourteen_and_thirty_one_nights`.
  No test guards per-row object construction; that is pure CPU and only a timing run on
  DEV-sized data shows it.
- Estimate headroom in rows per *range*, not per night. Take the largest range the API
  allows (`MAX_NIGHTS` in `app/seldon/api/views.py`, 31) times the busy nights it can hold,
  and compare that with the measured cost per row. The first version of this doc estimated
  per night and missed by weeks (see the update above).
- Proposed, not done: add a `db_seconds=` field, summed through
  `connection.execute_wrapper`, to the guard's per-request log line, so a 400 shows at once
  whether Postgres or Python spent the budget.

## Related Issues

- scimma/seldon-service#32 (this problem, fixed by the read path in
  scimma/seldon-service#35), scimma/seldon-service#36 (its return, fixed by stored per-night
  summaries in scimma/seldon-service#52, released 0.6.0), scimma/seldon-service#26 (the
  comparison's budget and memory failure, fixed by precompute in scimma/seldon-service#31).
- `docs/solutions/broker-intake/estimating-a-stored-comparison-rebuild.md`: the #26 read
  model this first contrasted with and #52 later followed, and the same `manage.py shell`
  measurement setup.
