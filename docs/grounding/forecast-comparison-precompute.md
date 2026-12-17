# Grounding: precomputing the forecast-versus-later-data comparison

Extraction only. Paths relative to the seldon-service repo unless prefixed `gitops:`
(the `ncsa-caps-rse/seldon-k8s-gitops` repository). Gathered 2026-12-08 at `09770b5`.

## The open problem (issue scimma/seldon-service#26, OPEN)

- Title: "Forecast comparison loads every flux forecast into memory (web OOM on DEV)"
- "It gets worse every night, because the flux forecasts are never pruned."
- "The `web` container was OOMKilled at 2026-12-06 22:54:40 UTC ... At that time there were 7,444 `flux_series` products."
- "As of 2026-12-08 there are 22,606 `flux_series` products. Their payloads average about 89 KB of JSON text each, about 2 GB in total, against the container's 1 GiB limit."
- "The timeout is now the only thing keeping the view from running out of memory again. In practice the page does not load."
- Possible fixes listed "(not chosen yet)": stream products (`.iterator()` / chunked by object); "Compute the residuals in SQL, or over the JSON in the database"; "Cache or materialize the comparison result (per night range, refreshed when new forecasts arrive) instead of recomputing it for each page."; "Narrow the default night range only as a stopgap".
- Acceptance: "Peak memory of the comparison request stays bounded no matter how many forecasts are in the range ... (about 23k flux forecasts)." / "Paging does not recompute the whole comparison." / "The page loads on DEV within the request's statement timeout."
- docs/handoffs/2026-12-08-dev-0.2.1.md:73-80 (untracked): "#26, comparison page out of memory (not fixed) ... loads every `flux_series` product in the range with its full payload and recomputes per page ... The issue lists fix options; none chosen."
- docs/reports/2026-12-07-hyrax-vs-model-contract.md:114-116: "the forecast-comparison page loading every flux forecast at once. A framework change would fix neither."

## Requirements and decisions behind the feature

- docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md:82 "R13. A forecast-versus-later-data page shows, for objects that gained photometry after a forecast, how far each later observation fell from the forecast in the same band, measured in units of the forecast's uncertainty."
- same:139 "AE3. ... Given an object with no photometry after any of its forecasts, then it does not appear in the forecast-versus-later-data comparison."
- same:222 "KTD7. ... The comparison covers the last 30 nights. These sit inside KTD5's caps."
- same:223 "KTD8. **The comparison measures each later observation against the most recent forecast made before it.** ... The page shows a per-band histogram of residuals above a table sorted by largest absolute residual that links to object pages, and states that the sample is limited to objects whose later detections the brokers delivered."
- same:221 (KTD5) "Every request runs in a read-only transaction with a statement timeout and a wall-clock budget ... list endpoints cap page size at 200 and date ranges at 31 nights"
- CHANGELOG.md:26-33 (0.2.0): "the forecast-versus-later-data comparison ... Each request runs read-only under a statement timeout and a time budget (`SELDON_API_REQUEST_BUDGET_SECONDS`, default 5); pages hold at most 200 rows and ranges at most 31 nights."
- STRATEGY.md:29-33: model developers "run it alongside the previous version for comparison".

## Current computation: app/seldon/read/comparison.py

- :3-14 module docstring: "compared with the most recent such forecast from each deployment head: the forecast whose packet ended latest before the measurement. Only that forecast is used ... interpolated linearly in time ... converted to nJy through the zero point they state ... The residual is (observed minus forecast) divided by the forecast uncertainty"
- :189-194 `def forecast_comparison(from_night=None, to_night=None, bin_width: float = 0.5, limit: float = 5.0) -> dict[str, Any]`
- :221-230
  ```python
  products = Product.objects.filter(
      output_kind=OutputKind.FLUX_SERIES
  ).select_related("claim__detection__rubin_object", "claim__deployment")
  ... filter(claim__detection__observed_mjd__gte=utc_to_mjd(night_start(from_night)))
  ```
- :232-255 per object and `(deployment_id, head)`, one `_Forecast(dia_source_id, packet_end_key=observed_key(_packet_end(product)), grids=_grids(product.payload))`, iterated `products.order_by("stored_at", "pk")`; comment: "among forecasts ending together, the last stored counts."
- :76-89 `_packet_end` reads `product.light_curve["points"]` times; falls back to `product.claim.detection.observed_mjd`.
- :92-118 `_grids` uses `payload["zero_point"]`, `payload["times"]`, `payload["bands"]` (pairs `(survey, band)`, LSST only), `payload["flux"]`, `payload["flux_err"]`.
- :260-264 `LightCurvePoint.objects.filter(dia_object_id__in=list(forecasts)).order_by("observed_mjd", "band")`
- :270-283 `latest = bisect_right(ends, point.observed_key - 1) - 1` ... skip if no grid for band, outside grid, or `flux_err <= 0`.
- :284-298 row fields: `dia_object_id, band, observed_mjd, observed_utc, observed_flux, observed_flux_err, deployment, package_name, package_version, head, forecast_dia_source_id, forecast_flux, forecast_flux_err, residual`.
- :299 `rows.sort(key=lambda row: -abs(row["residual"]))`; :301-315 per-band `_histogram(residuals, bin_width, limit)` returned with `definition`, `note`, `from_night`, `to_night`, `flux_unit`.
- :51-55 SAMPLE_NOTE: "The sample covers only objects whose later detections the brokers delivered".

## API and page

- app/seldon/api/views.py:27-28 `COMPARISON_NIGHTS = 30`; :34 `MAX_NIGHTS = 31`; :37-38 `DEFAULT_LIMIT = 50`, `MAX_LIMIT = 200`.
- app/seldon/api/views.py:233-245
  ```python
  from_night, to_night = _night_range(request, COMPARISON_NIGHTS)
  limit, offset = _paging(request)
  result = forecast_comparison(from_night, to_night)
  rows = result.pop("rows")
  return api_response({**result, "limit": limit, "offset": offset,
      "total": len(rows), "rows": rows[offset : offset + limit]})
  ```
- app/seldon/api/urls.py:12 `path("comparison", views.comparison, name="comparison")`
- app/seldon/web/views.py:72-81 renders `web/comparison.html` shell; app/seldon/web/static/web/comparison.js:103 `await fetchApi("comparison", { limit: PAGE_SIZE, offset: offset })`
- app/seldon/api/guard.py:7-12 "its whole run happens inside a transaction Postgres enforces as read-only, so no request can write; Postgres's `statement_timeout` is set ... to the request budget (`settings.API_REQUEST_BUDGET_SECONDS`...)"
- app/seldon_project/settings.py:129 `text = os.environ.get("SELDON_API_REQUEST_BUDGET_SECONDS") or "5"`
- Tests: app/seldon/tests/test_read_comparison.py, test_api.py, test_web.py.

## Where the inputs are written

- Product model, app/seldon/models.py:396-421: `claim = OneToOneField(OutcomeClaim, on_delete=models.PROTECT, related_name="product")`, `output_kind`, `payload = models.JSONField()`, `caveats`, `light_curve = models.JSONField()` ("The packet the package was given"), `app_version`, `stored_at = DateTimeField(auto_now_add=True)`; only index `GinIndex(fields=["caveats"])`.
- Forecast worker store, app/seldon/forecasting/store.py:444-452
  ```python
  StoredProduct.objects.create(claim=claim, output_kind=data["kind"],
      payload=data["payload"], caveats=data["caveats"],
      light_curve=light_curve or {}, app_version=app_version)
  _close(claim, OutcomeClaim.State.PRODUCT)
  ```
- app/seldon/forecasting/__init__.py:3-6 "A worker process, running in an image that holds exactly one model package, claims that work for its deployment, calls the package with no database lock held, and stores what each head returned."
- LightCurvePoint, app/seldon/models.py:154-189: "One `diaSource` measurement, stored once however many alerts carry it." Fields `dia_object_id`, `dia_source_id` (unique, nullable), `observed_mjd`, `observed_key`, `band`, `flux`, `flux_err`; unique `["dia_object_id", "band", "observed_key"]`.
- Intake write, app/seldon/intake/engine.py:616-662: existing points read per object; "A measurement already stored keeps its values"; `LightCurvePoint.objects.bulk_create(new)`; `bulk_update(filled, ["dia_source_id"])`.

## Retention / deletion

- Issue #26: "the flux forecasts are never pruned."
- docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md:523: "`seldon_outcomeclaim`, `seldon_product`, `seldon_headrefusal`, `seldon_productfailure`, `seldon_modeldeployment`, and `seldon_headrevision`, which are never deleted (the pending sweep ... deletes detections, light-curve points and objects, so those are not counted)"
- app/seldon/intake/engine.py:435-485 `sweep_pending`: "Close every pending detection first delivered seven or more days ago ... discarded with its deliveries, the points no other delivery carried"; `LightCurvePoint.objects.filter(dia_object_id=..., deliveries__isnull=True).delete()`.

## Adjacent derived/aggregate data and periodic work

- IntakeLagCount, app/seldon/models.py:518-554: "Each alert whose work is newly stored ... adds one count, in the same transaction as that work ... These rows outlive the deliveries the pending sweep deletes." Unique `["broker", "night", "lag_seconds"]`.
- app/seldon/models.py:587-595 `add_counts`: "Call it inside the transaction that stores the counted alerts' work, so a rollback drops the counts too. The fixed order keeps concurrent consumers from deadlocking on these rows." (raw `INSERT ...` upsert).
- Read side, app/seldon/read/nights.py:619 `rows = IntakeLagCount.objects.all()`; nights.py:332 reads `Product` with `.only("stored_at", ...)` (no payload).
- ConsumerLastCommit.record, app/seldon/models.py:652-667: `bulk_create(..., update_conflicts=True, unique_fields=["broker", "instance"], update_fields=["committed_at"])`.
- Consumer housekeeping, app/seldon/management/commands/consume_alerts.py:29-31: "The sweep and the silence check are housekeeping that one process at a time does: each runs in a transaction that first tries a Postgres advisory lock"; :101 `HOUSEKEEPING_LOCK_KEY = 0x5E1D0_4005E`.
- Only k8s CronJobs: gitops:apps/seldon-service/templates/cronjob-backup.yaml, cronjob-backup-restore-test.yaml; gitops values.yaml:186 `schedule: "0 17 * * *"` ("daytime in Chile, outside the Rubin night"), :200 `schedule: "0 19 * * 0"`.
- Management commands (app/seldon/management/commands/): alert_report, capture_alerts, compare_replays, consume_alerts, forecast_worker, migrate_locked, model_heads, replay_alerts, serve_metrics. None computes the forecast comparison.
- compare_replays.py:1-4 is unrelated to forecast residuals: "Compare two replay databases detection by detection, without writing."
- Caching: no `CACHES` in app/seldon_project/settings.py. Only `functools.cache`/`lru_cache` uses: app/seldon/services.py:40; packages/seldon-reference-model/src/seldon_reference_model/runtime.py:71,89.

## Web process sizing

- app/entrypoints/docker-entrypoint.app.sh:9 `exec gunicorn seldon_project.wsgi --bind 0.0.0.0:${WEB_APP_PORT:-8000} --workers=${GUNICORN_WORKERS:=1}`
- gitops:apps/seldon-service/values.yaml:45-56 `web: replicaCount: 1 ... gunicornWorkers: 2 ... requests: memory: 256Mi ... limits: cpu: "1" memory: 1Gi`
- deploy-contract.yaml:64-66 `GUNICORN_WORKERS` plain, `components: [web]`.
