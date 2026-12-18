# Grounding: Nights latency counts (scimma/seldon-service#36)

## The issue (scimma/seldon-service#36, OPEN, via `gh issue view 36`)
- "The Nights page and `/api/v0/nights` compute product latency at request time, and the cost still grows with the number of products in the requested range."
- "On DEV the 14-night summary went from about 5.0 s to 1.7-2.0 s with identical output. The remaining time is still linear in products per range, and it runs in one gunicorn worker under the 5 s request budget"
- "about 1.2 s of the summary is the latency read for 45,630 products (41,094 of them on the Babamul burst night of 2026-12-07), and about 0.3 s is coverage. ... A range holding roughly three to four times the 2026-12-07 volume would pass the budget again, and a single night at that volume would come close. Whether Rubin's normal nights reach that is the open question."
- Possible direction: "Keep per-night latency counts as products are stored, in the way `IntakeLagCount` keeps intake lag: per night, deployment, head and triggering broker, a histogram of latency buckets plus counts of the excluded kinds (replayed, no publication time, no delivery, re-forecast)."
- To settle: "Bucket width: the current figures are exact minutes; a histogram rounds them." / "Where the write happens: when the product is stored, or in a consumer housekeeping step like the comparison refresh" / "Backfill for products already stored, and whether `latency()` (used by `alert_report`, arbitrary since/until) keeps the exact path or moves to the counts too." / "The re-forecast rule depends on outcomes stored before the claim; a count written at store time must see the same set."
- "Nothing to do unless volume grows."

## API views and range limits (app/seldon/api/views.py)
- :41-45 `#: Nights the nightly summary covers by default: the last 14.` `SUMMARY_NIGHTS = 14` / `#: The longest night range a request may ask for.` `MAX_NIGHTS = 31`
- :128 `def _night_range(request, default_nights)`; :155-159 `if (to_night - from_night).days + 1 > MAX_NIGHTS: raise ApiError("range_too_large", ...)`
- :318-328 `nights`: `from_night, to_night = _night_range(request, SUMMARY_NIGHTS)` / `return api_response(nightly_summary(from_night, to_night))`
- :332-345 `night`: `summary = nightly_summary(which, which)` / `return api_response({"definition": summary["definition"], **summary["nights"][0]})`

## Request budget (app/seldon/api/guard.py, app/seldon_project/settings.py)
- guard.py:9-12 "Postgres's ``statement_timeout`` is set, for that transaction only, to the request budget (``settings.API_REQUEST_BUDGET_SECONDS``, read per request), and the wall-clock deadline is checked again once the view returns, so time spent in Python counts too."
- guard.py:14-16 "a statement Postgres cancelled (SQLSTATE 57014), or any database error raised once the budget is spent, gives ``400 query_too_expensive``"
- guard.py:60-63 `TOO_EXPENSIVE_MESSAGE = ("The request exceeded the per-request time budget. Retrying the same request will not help; ask for a shorter range or a smaller page.")`
- guard.py:213-220 `deadline = time.monotonic() + budget` ... `cursor.execute("SET TRANSACTION READ ONLY")` ... `if time.monotonic() > deadline: raise DeadlineExceeded`
- settings.py:157 `text = os.environ.get("SELDON_API_REQUEST_BUDGET_SECONDS") or "5"`; :169 `API_REQUEST_BUDGET_SECONDS = resolve_api_budget()`

## nightly_summary (app/seldon/read/nights.py:718-801)
- :740-744 alerts come from the counts table: `for night, broker, count in IntakeLagCount.objects.filter(night__gte=from_night, night__lte=to_night).values_list("night", "broker", "count"): alerts[night][broker] += count`
- :745-748 coverage computed live: `coverage(from_night, to_night, include_retired=True)["nights"]`
- :749-753 latency computed live: `latency_groups, _ = _latency_groups(night_start(from_night), night_start(to_night + timedelta(days=1)), per_night=True)`
- :776-787 per-night latency entry: `"products": group["products"], "measured": len(group["latencies"]), "median_minutes": percentile_value(group["latencies"], 50), "p90_minutes": percentile_value(group["latencies"], 90)`
- :90-101 `NIGHTLY_SUMMARY_DEFINITION` ends: "per deployment head, the median and 90th percentile (nearest rank) latency from publication to a stored product, as in the latency report, for products stored that night."
- coverage (:104-213) reads `Delivery.objects.filter(detection__in=detections).values_list(...)` over `Detection.objects.filter(state__in=COVERED_STATES)` in the observation-night window (:123-138).

## Latency definition and exclusions (app/seldon/read/nights.py)
- :61-73 `LATENCY_DEFINITION`: "Latency from the broker publishing the triggering delivery to a product being stored, per deployment head. ... Left out and counted apart: replayed deliveries (received more than the silence period after publication), deliveries without a publish time, and re-forecasts (the same deployment had already stored an outcome for the detection before this product was owed, as when a head is enabled later with an earlier start; another deployment's earlier outcome does not count). The percentile is by nearest rank."
- :334-338 `_latency_groups` docstring: "Rows are read as tuples, not model instances ... a busy night holds tens of thousands of products, and building a model instance for each product, claim, detection and delivery took longer than an API request's time budget (scimma/seldon-service#32)."
- :355-368 reads every product in range: `products.order_by("stored_at", "pk").values_list("stored_at", "claim__head", "claim__created_at", "claim__detection_id", "claim__deployment_id", "claim__detection__dia_source_id", "claim__detection__qualification__qualifying_event__dia_source_id", "claim__detection__qualification__qualifying_event__broker")`
- :371-379 all deliveries of those detections; :380-387 first outcome per (detection, deployment) across `(Product, HeadRefusal, ProductFailure)`
- :389-430 per-row rules:
```python
night = night_of(stored_at) if per_night else None
...  "excluded": Counter({"replayed": 0, "no_published_at": 0, "reforecast": 0, "no_delivery": 0}),
if first is not None and first < created_at:
    excluded["reforecast"] += 1
...
if trigger is None: excluded["no_delivery"] += 1
if trigger.published_at is None: excluded["no_published_at"] += 1
elif trigger.received_at - trigger.published_at > silence: excluded["replayed"] += 1
else:
    minutes = (stored_at - trigger.published_at) / timedelta(minutes=1)
    group["latencies"].append(minutes)
    group["by_broker"][trigger.broker].append(minutes)
```
- :516-540 `_triggering_delivery`: "The qualifying broker's delivery when the detection was the object's qualifying event when it became owed, otherwise the earliest-received delivery"

## latency() and alert_report
- nights.py:461-466 `def latency(percentile: float, threshold_minutes: float, since: datetime | None, until: datetime | None)`; returns per head `products`, `excluded`, `**_latency_summary(...)`, `by_broker` (:487-501).
- nights.py:543-565 `_latency_summary` returns `measured`, `percentile_minutes`, `within_threshold`, `share_within_threshold`, `max_minutes`.
- app/seldon/management/commands/alert_report.py:416-418 `return latency(percentile, options["threshold_minutes"], options["since"], options["until"])`

## Precedent: IntakeLagCount (app/seldon/models.py:518-610)
- :519-527 "Each alert whose work is newly stored (a new delivery or a new intake skip) adds one count, in the same transaction as that work. The lag runs from the broker publishing the alert to the consumer committing its work, in whole seconds rounded down. ... These rows outlive the deliveries the pending sweep deletes."
- :529-534 "``OVERFLOW_SECONDS`` (3600) is the one bucket shared by every lag of an hour or more; ``None`` is the unknown-publication bucket"
- :548-560 fields `broker`, `night`, `lag_seconds` (null), `count`; `UniqueConstraint(fields=["broker", "night", "lag_seconds"], name="unique_intake_lag_bucket", nulls_distinct=False)`
- :585-610 `add_counts`: "Call it inside the transaction that stores the counted alerts' work, so a rollback drops the counts too. The fixed order keeps concurrent consumers from deadlocking on these rows." SQL: `"ON CONFLICT (broker, night, lag_seconds) " f"DO UPDATE SET count = {table}.count + EXCLUDED.count"`
- Writer: app/seldon/intake/engine.py:209-219 `flush(committed_at)`: `counts = Counter(IntakeLagCount.bucket(...) for ... in self._alerts)` / `IntakeLagCount.add_counts(counts)`
- Reader: nights.py:632-655 `histogram_percentile(histogram: Counter, percentile)`: "Gives the same value as ``percentile_value`` over the values the histogram counts, without expanding them." Used in `intake_lag` :702-703 `"median_seconds": histogram_percentile(histogram, 50), "p90_seconds": histogram_percentile(histogram, 90)`.

## Precedent: comparison precompute (app/seldon/comparison/, models.py:747-853)
- Models: `ComparisonRow` (:747), `ComparisonCount` (:801), `ComparisonFingerprint` (:829), `ComparisonState` (:853); upsert at comparison/refresh.py:390 `"ON CONFLICT (forecast_night, band, bin) "`.
- docs/plans/2026-12-08-0622-fix-forecast-comparison-precompute-plan.md:41 "**Freshness within minutes, refreshed in the background.** Intake and forecast writes stay untouched. ... chosen over same-transaction updates, which add work and risk to every intake and forecast write, and over a nightly rebuild, which hides tonight's data until tomorrow."
- same:42 "**Stored rows per object, refreshed incrementally.** Only objects whose inputs changed are recomputed."
- same:116 KTD1 "The refresh runs in the alert consumer's housekeeping loop ... due every 2 minutes and capped at 10 seconds of work per cycle, under its own session-level advisory lock key. The forecast worker has no periodic hook and runs one image per model package, and a separate process would need a GitOps change."
- same:117 KTD2 "Changed objects are found by fingerprint, not by markers or timestamps. ... Timestamp watermarks miss rows, because product times are assigned before commit"
- docs/grounding/forecast-comparison-precompute.md:13 issue #26 fix options included "Cache or materialize the comparison result (per night range, refreshed when new forecasts arrive)".

## Product write path (hook point)
- app/seldon/forecasting/store.py:378-414 `settle(...)`: `with transaction.atomic(): locked = OutcomeClaim.objects.select_for_update().in_bulk(...)` ... `if isinstance(outcome, Product): _store_product(claim, leased, outcome, settlement.light_curve, app_version)`
- store.py:444-452 `StoredProduct.objects.create(claim=claim, output_kind=..., payload=..., caveats=..., light_curve=light_curve or {}, app_version=app_version)` then `_close(claim, OutcomeClaim.State.PRODUCT)`
- models.py:418 `stored_at = models.DateTimeField(auto_now_add=True)` (Product; also :444, :467 for the other outcome models)

## Front end (app/seldon/web/static/web/)
- nights.js:2-6 "Nightly summary: per night, alerts taken in per broker, owed and missed detections, and per deployment head the detections forecast, refused, failed and still owed, with the median and 90th-percentile time from alert publication to a stored forecast."
- nights.js:53 header `"Latency median (min)"`; :79-80 `num(l.median_minutes, 3)`, `num(l.p90_minutes, 3)`
- nights.js:98-102 no range params passed (API default of 14 nights): `const found = await fetchApi(oneNight ? "nights/" + encodeURIComponent(oneNight) : "nights"); if (!found.ok) { message(status, found.message, true); return; }`
- common.js:29-33 network failure only: `catch (err) { return { ok: false, status: 0, body: null, message: "The service could not be reached. Try again later." }; }`
- common.js:43-49 an HTTP error (e.g. 400 `query_too_expensive`) gives `"The API returned an error (HTTP " + response.status + ")." + detail` with `detail` = `body.error.message`.
- docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md:9 symptom: "The Nights page shows: The API returned an error (HTTP 400). The request exceeded the per-request time budget."

## Learnings (docs/solutions/)
- performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md:43-46 "#26 ... was fixed by moving the work out of the request into stored rows that a consumer job refreshes. Following that precedent here would have meant a new table, migration and refresh job for a problem a read-path rewrite fixes."
- same:89-90 "They were identical, and the 14-night summary went from 4.9-5.0 s to 1.7-2.0 s."
- same:111-112 "split the time into SQL and Python before picking a fix. If SQL is a small share, fix the read path; precompute only when the computation itself, not object construction, is what costs."
- same:116-119 "The fix is linear in products per range. At several times the 2026-12-07 volume, a 31-night range (`MAX_NIGHTS` ...) would pass the budget again, and stored per-night latency histograms (as `IntakeLagCount` does for intake lag) become the fix."
- same:120-121 "Proposed, not done: add a `db_seconds=` field ... to the guard's per-request log line"
- broker-intake/consumer-housekeeping-for-derived-data-must-not-stop-intake.md:25-26 "A step that maintains derived data (the comparison refresh, any future summary or cache) logs a database error, resets the connection, schedules its next attempt for the next interval, and returns `True` so the cycle goes on to poll brokers."
- same:30 "A capped step must be able to make progress every time it runs."
- broker-intake/consumer-upserts-need-their-own-atomic-block.md:2 title "A consumer step's upsert needs its own atomic block, or outage tests hang"

## Vocabulary and strategy
- CONCEPTS.md:8 Night: "The 12:00-to-12:00 UTC period, following Rubin's dayObs, named by the date at its start"
- CONCEPTS.md:38 Intake lag: "kept as counts per broker, night and lag bucket. The counts survive the deletion of the deliveries they describe."
- CONCEPTS.md:41 Product latency: "it is computed from stored rows when a report asks for it rather than kept as counts."
- CONCEPTS.md:43 "Some products are counted apart rather than measured: replays ..., deliveries without a publication time, detections with no delivery left, and re-forecasts ... A product is assigned to the **Night** in which it was stored."
- STRATEGY.md:65 key metric "**Alert coverage and latency** - share of filtered alerts that get a forecast, and time from an alert arriving to its forecast going out"

## Tests covering the nights summary
- app/seldon/tests/test_read_nights.py: `NightlySummaryTests` (:36) incl. `test_each_night_in_order_with_its_figures`, `test_night_without_alerts_gives_zero_counts`, `test_every_night_in_the_range_is_listed`, `test_query_count_does_not_grow_with_the_range` (:165); `RetiredDeploymentSummaryTests` (:185)
- app/seldon/tests/test_api.py: `NightEndpointTests` (:372) incl. `test_summary_figure_equals_the_single_night_figure`, `test_sixty_night_range_is_too_large`, `test_thirty_one_nights_are_allowed`, `test_default_summary_covers_the_last_fourteen_nights`
- app/seldon/tests/test_alert_report.py: `LatencyReportTests` (:589), `IntakeLagReportTests` (:930); app/seldon/tests/test_intake_lag.py (bucket/night tests)
- app/seldon/tests/test_web.py:30-31 `("/nights", "web/nights.js", False)`, `("/nights/2026-11-13", "web/nights.js", False)`
