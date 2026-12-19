---
title: The object page 502 was the web container OOMKilled by stored input light curves it never shows
date: 2026-12-17
last_updated: 2026-12-19
category: performance-issues
module: read-api
problem_type: performance_issue
component: api_layer
symptoms:
  - "/objects/<diaObjectId> for a long-lived object returns 502 from Traefik; /api/v0/objects/<id> answers 502 after about 6 s"
  - "The web container's lastState is terminated, reason OOMKilled, exit code 137; the app log shows nothing for the request"
  - "Any other request in flight on the web pod at that moment also gets a 502"
root_cause: wrong_api
resolution_type: code_fix
severity: high
tags: [api, memory, oomkilled, select-related, defer, jsonfield, light-curve, object-page]
---

# The object page 502 was the web container OOMKilled by stored input light curves it never shows

## Problem

On DEV, the page for object 313853517410336842 (264 detections, a product from each of
three heads on every one) returned 502. Its data call, `GET /api/v0/objects/<id>`, made
one gunicorn worker grow by about 820 MiB. The web container runs the gunicorn master and
two sync workers under a 1Gi limit (`web.gunicornWorkers` and `web.resources` in the
gitops repository's `apps/seldon-service/values.yaml`), so the kernel killed it mid-request.
At least four other objects on DEV were the same size.

## Symptoms

- Traefik answers 502 for the page's API call, and for anything else the pod was serving.
- The kill shows only in the pod status (`kubectl get pod ... -o json`,
  `.status.containerStatuses[].lastState.terminated.reason == "OOMKilled"`). The app log has
  no line for the request: the guard's `api request view=... status=... seconds=...` line in
  `app/seldon/api/guard.py` is written only when a request completes, and Traefik on this
  cluster keeps no access log (as also found for scimma/seldon-service#31).
- After the restart the same URL fails again, so it looks like a permanent 502 rather than a
  crash.

## What Didn't Work

- **Blaming the forecast payloads.** The object page sends every forecast's full flux grid
  (about 2,500 points each, 46 MB of JSON for this object), and that was the first
  hypothesis. Measured with the object's real rows, payloads alone peaked at about 433 MiB
  per request: large, but not enough to break 1Gi. The missing memory was elsewhere.
- **Reproducing with the test fixtures' shape.** A synthetic object built with
  `make_outcome` in `app/seldon/tests/test_alert_report.py` measured the same 433 MiB,
  because that helper stores `light_curve={}` on every product. The fixtures hide exactly
  the column that cost the most.
- **Re-requesting the URL on DEV to reproduce.** Each attempt OOMKills the shared web
  container again. Reproduce once, then measure off the cluster.

## Solution

`_object_records` in `app/seldon/read/objects.py` loads the settled claims with
`.select_related("deployment", "product", "refusal", "failure")`. That selects every column
of `Product`, including `Product.light_curve` (`app/seldon/models.py`, class `Product`:
"The packet the package was given"), which is about 200 KB of JSON per product on DEV.
For this object that was 159 MB of JSON decoded into Python dicts, one per point, and
nothing on the page reads it: `outcome_fields` and `_detail_fields` used only `payload`,
`caveats`, `output_kind`, `stored_at` and `app_version`.

The fix defers the column (as it shipped in #46):

```python
OutcomeClaim.objects.filter(detection__in=detections, state__in=SETTLED)
.select_related("deployment", "product", "refusal", "failure")
.defer("product__light_curve")
.order_by("pk")
```

`ObjectDetailTests.test_stored_input_light_curves_are_not_loaded` in
`app/seldon/tests/test_read_objects.py` captures the queries `object_detail` runs and
fails if any selects `"seldon_product"."light_curve"`. The fix and test ship in the change
that adds this learning, scimma/seldon-service#46, released in 0.4.1.

Since scimma/seldon-service#49 (release 0.5.0) the query lives in `_settled_claims`, which
`_object_records` calls. It defers `product__payload` as well, reads class probabilities
through a key lookup only on class-probabilities products (its docstring: Postgres
decompresses a whole `jsonb` value to read one key), and `object_detail` loads flux grids
separately, only for each deployment head's newest flux forecast.

How the memory was measured, without touching DEV again:

1. Count and size the rows read-only in the database pod (`psql` via `kubectl exec` into
   `deploy/seldon-db`), with `octet_length(col::text)` per column grouped by
   `output_kind`. That is what exposed `light_curve` at 53 MB per head.
2. Export the object's products (payload, caveats, light curve) as JSON lines with the same
   read-only `psql`, load them into a throwaway Django `TestCase` run in a one-off local
   app container, and read `resource.getrusage(RUSAGE_SELF).ru_maxrss` around one
   `self.client.get(...)`.

Results for this object: with light curves, peak 1,101 MiB from 282 MiB (about 820 MiB of
growth); with the column deferred, peak 497 MiB (about 215 MiB). The response body was
49.4 MB either way.

## Why This Works

The request built Python objects for three things: the flux payloads it returns, the
outcome records, and the input light curves it then threw away. The light curves were the
largest by far and contributed nothing to the response. Deferring the column keeps them in
Postgres; nothing in the object page or `object_report` (which shares `_object_records`)
reads them, so no lazy per-row load is triggered.

## Prevention

- When a read path uses `select_related` on `Product`, defer `light_curve` unless the code
  reads it. The readers found when this was fixed are the forecast-comparison refresh
  (`app/seldon/comparison/refresh.py`, via `packet_end`) and the replay comparison command
  (`compare_replays`); `app/seldon/read/nights.py` (run by the `summarize_nights` job since
  0.6.0) already selects named columns with `values_list`. `forecast_grid` in
  `app/seldon/read/objects.py`, added later, also defers `light_curve`.
- Fixtures that store empty JSON in a large column make memory regressions invisible to
  tests. Assert on the columns a query selects, as the regression test does, rather than
  hoping a test notices the size.
- After #46 the object page still carried every forecast's flux grid, about 215 MiB per
  request at 264 detections. scimma/seldon-service#49 (release 0.5.0) sends a grid only for
  each deployment head's newest flux forecast and fetches older ones from
  `/api/v0/objects/<id>/forecasts/<dia_source_id>` when the page selects them. On DEV this
  object's response fell to 1.4 MB in 0.7 s
  (`docs/plans/2026-12-17-1546-fix-object-detail-lean-grids-plan.md`).
- Proposed, not done: an alert on web container restarts with reason OOMKilled
  (`kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}`) in the gitops
  alert rules, and the response size on the guard's request log line. Either would have
  named the failure at once.

## Related Issues

- scimma/seldon-service#49: the lean-grids follow-up, with its grounding in
  `docs/grounding/object-detail-lean-grids.md`.
- Issue scimma/seldon-service#26: the earlier web OOMKill on DEV at the same 1Gi limit, when the
  forecast comparison loaded every flux payload; fixed by precompute in
  scimma/seldon-service#31.
- `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md`:
  the same read API paying for Python objects rather than SQL, there as time and here as
  memory.
- `docs/solutions/broker-intake/estimating-a-stored-comparison-rebuild.md`: already notes
  how large the stored light curves are per object.
- `docs/solutions/ml-runtime/seldon-cpu-viability.md`: a forecaster OOMKill, a different
  container and cause; check which container's `lastState` says OOMKilled.
