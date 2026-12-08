---
title: An API request over its time budget can be paying for Django model instances, not SQL
date: 2026-12-08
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
tags: [api, budget, query-too-expensive, nights, latency, orm, values-list, select-related, profiling, cprofile, dev]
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
  migration and refresh job for a problem a read-path rewrite fixes.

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
- and `nightly_summary` calling `_latency_groups` once per night, so a 14-night page ran
  its queries 14 times.

The fix in `app/seldon/read/nights.py` keeps every rule and changes only how rows are read
(it ships in the same change as this learning, for issue scimma/seldon-service#32; merge
pending as of this writing):

- `values_list(...)` tuples instead of model instances; the delivery is a small
  `DeliveryTimes` named tuple;
- the two `qualifying_event` keys selected through the lookup path
  `"claim__detection__qualification__qualifying_event__dia_source_id"` (a `KeyTransform`),
  which Django decodes as JSON, so a JSON number still compares equal to the integer
  `dia_source_id`;
- subqueries (`products.values("claim__detection_id")`) instead of id lists;
- a `per_night` option so `nightly_summary` reads latency once for the whole range and
  buckets by `night_of(stored_at)`.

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

## Prevention

- When a request hits `query_too_expensive`, split the time into SQL and Python before
  picking a fix. If SQL is a small share, fix the read path; precompute only when the
  computation itself, not object construction, is what costs.
- `NightlySummaryTests.test_query_count_does_not_grow_with_the_range` in
  `app/seldon/tests/test_read_nights.py` fails if latency goes back to one read per night.
  No test guards per-row object construction; that is pure CPU and only a timing run on
  DEV-sized data shows it.
- The fix is linear in products per range. At several times the 2026-12-07 volume, a
  31-night range (`MAX_NIGHTS` in `app/seldon/api/views.py`) would pass the budget again,
  and stored per-night latency histograms (as `IntakeLagCount` does for intake lag) become
  the fix.
- Proposed, not done: add a `db_seconds=` field, summed through
  `connection.execute_wrapper`, to the guard's per-request log line, so a 400 shows at once
  whether Postgres or Python spent the budget.

## Related Issues

- scimma/seldon-service#32 (this problem), scimma/seldon-service#26 (the comparison's
  budget and memory failure, fixed by precompute in scimma/seldon-service#31).
- `docs/solutions/broker-intake/estimating-a-stored-comparison-rebuild.md`: the #26 read
  model this contrasts with, and the same `manage.py shell` measurement setup.
