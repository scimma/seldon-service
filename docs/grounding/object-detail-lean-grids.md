# Grounding: object detail API / object page response size

Repo: seldon-service at main 27f75e5. Extraction only. Paths relative to repo root.

## Existing similar mechanisms
- No per-forecast endpoint, pagination, or lazy loading of grids on the object route. API routes (app/seldon/api/urls.py:10-15):
  `objects`, `objects/<str:dia_object_id>`, `comparison`, `nights`, `nights/<str:night_name>`, catch-all `not_found`.
- Paging exists only for lists (app/seldon/api/views.py:8-9): "Lists page with ``limit`` (at most 200; larger values are lowered to 200) and ``offset``, and report their total." Used by `objects` (views.py:190) and `comparison` (views.py:237-242).
- Response trimming precedent: `.defer("product__light_curve")` in `_object_records` (app/seldon/read/objects.py:167-173):
  ```python
  # A product's stored input light curve is never shown here, and for a
  # long-lived object those curves add up to far more than the outcomes.
  ...select_related("deployment", "product", "refusal", "failure")
  .defer("product__light_curve")
  ```
- `detailed` flag already splits report vs page (objects.py:146-147, 197-198): `if detailed: record.update(_detail_fields(claim))`. `object_report` uses `detailed=False` (objects.py:252); `object_detail` uses `detailed=True` (objects.py:281).
- Adjacent precedent (comparison page, same OOM class): docs/plans/2026-12-08-0622-fix-forecast-comparison-precompute-plan.md
  - :44 "**No web request computes residuals.** The web container only reads stored results, so its memory limit no longer depends on data volume."
  - :58 "R6. Paging reads only the requested page and the histogram counts. No web request reads forecast payloads or computes residuals."
  - :87 (out of scope) "Pruning or compacting flux-series payloads, about 2 GB and growing."

## What goes into the object response (app/seldon/read/objects.py)
- `flux_series` (:92-115) returns the full payload grid, converted:
  ```python
  "times": payload["times"], "bands": payload["bands"],
  "flux": [to_light_curve_unit(v, zero_point) for v in payload["flux"]],
  "flux_err": [to_light_curve_unit(v, zero_point) for v in payload["flux_err"]],
  "zero_point": LSST_ZERO_POINT, "payload_zero_point": zero_point,
  ```
- `_detail_fields` (:118-143): adds `deployment`, `flux_series`, `probabilities`, `caveat_details` per outcome.
- `_object_records` (:146-200): loops every detection, every settled claim; one record per claim (:195-199).
- `object_detail` (:261-302) groups records into `series` per (package_name, package_version, head), returns
  `dia_object_id`, `qualifying_event`, `light_curve` (all points, `object_light_curve` :305-334), `series`, `unresolved_detections`.
- Docstring (:264-268): "Outcomes are grouped into one series per deployment and head ... Within a series, outcomes are in observation order, then stored order."
- Other caller: `object_report` used by `alert_report` command (app/seldon/management/commands/alert_report.py:43, :282).

## API view (app/seldon/api/views.py:194-216)
```python
@api_endpoint
def object_page(request, dia_object_id):
    """Give one object's light curve and labeled outcomes."""
    found = object_detail(_identifier(dia_object_id, "dia_object_id"))
    ... raise ApiError("object_not_found", ..., status=404)
    return api_response(found)
```
No query parameters read.

## Guard / request budget (app/seldon/api/guard.py)
- :9-12 "Postgres's ``statement_timeout`` is set ... to the request budget (``settings.API_REQUEST_BUDGET_SECONDS``, read per request), and the wall-clock deadline is checked again once the view returns, so time spent in Python counts too."
- :22-23 "Every response is JSON and carries ``\"api_status\": \"unstable\"``."
- :60-63 TOO_EXPENSIVE_MESSAGE: "... ask for a shorter range or a smaller page."
- :282-286 log line: `"api request view=%s status=%s seconds=%.4f"` (no response size).
- Budget default: app/seldon_project/settings.py:157 `os.environ.get("SELDON_API_REQUEST_BUDGET_SECONDS") or "5"`.

## API versioning / stability statements
- No docs/api directory or OpenAPI file found.
- app/seldon/api/urls.py:1 "URL configuration of the read-only JSON API, mounted at ``/api/v0/``."
- docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md:78 "R9. ... On DEV it is labeled unstable; the stable REST contract belongs to the Distribution track."
- same plan :220 "`v0` and that field are how R9's unstable label shows."
- same plan :427 "**Goal:** A public, read-only, unstable JSON API serves everything the pages show."
- app/seldon/web/templates/web/home.html:23 "The API is unstable: its responses and the data behind them may still change."

## Object page (web)
- View renders a shell only; data comes from the API (app/seldon/web/views.py:85-89): `render(request, "web/object.html", {"active": "objects", "dia_object_id": dia_object_id})`.
- Template text (app/seldon/web/templates/web/object.html:16): "The most recent outcome and the most recent flux forecast from each deployment head are shown by default. Tick an earlier one to add it."
- One fetch of the whole detail (app/seldon/web/static/web/object.js:309): `fetchApi("objects/" + encodeURIComponent(diaObjectId))`.
- Header (object.js:7-9): "By default the most recent outcome of each deployment head is selected, and its most recent flux forecast when a refusal or failure came later; the list of forecasts by detection time toggles any other one on."
- Default selection (object.js:226-241):
  ```js
  series.outcomes.forEach((outcome, k) => { if (outcome.flux_series) lastFlux = k; });
  ...
  latest: k === series.outcomes.length - 1 || k === lastFlux,
  ...
  const selected = new Set(entries.filter((e) => e.latest).map((e) => e.key));
  ```
- Plot draws only selected entries (object.js:89-91): `for (const entry of selected) { const series = entry.outcome.flux_series; if (!series) continue;`
- List/description of all entries reads `o.flux_series.bands` for every listed outcome (object.js:181-182) to name bands.

## Product model (app/seldon/models.py:396-418)
```python
class Product(models.Model):
    """What one head returned for one detection.
        payload: The head's output, as the package returned it.
        light_curve: The packet the package was given.
    output_kind = models.CharField(max_length=32)
    payload = models.JSONField()
    caveats = models.JSONField(default=list)
    light_curve = models.JSONField()
    app_version = models.CharField(max_length=128)
    stored_at = models.DateTimeField(auto_now_add=True)
```

## Grid size source (app/seldon/domain/intake/grid.py)
- :1-6 "Six LSST bands, one point a day, from the first observation in the light curve to 60 days past the last. Rubin alerts carry at most twelve months of history, so a light curve spanning more than 400 days is refused before any grid is allocated".
- :9-11 `GRID_BANDS = ("u", "g", "r", "i", "z", "y")`, `DAYS_PAST_LAST = 60`, `MAX_SPAN_DAYS = 400.0`.

## Learning: docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md
- :22-26 "object 313853517410336842 (264 detections, a product from each of three heads on every one) returned 502 ... one gunicorn worker grow by about 820 MiB ... two sync workers under a 1Gi limit".
- :42-45 "The object page sends every forecast's full flux grid (about 2,500 points each, 46 MB of JSON for this object) ... payloads alone peaked at about 433 MiB per request".
- :87-89 "with the column deferred, peak 497 MiB (about 215 MiB). The response body was 49.4 MB either way."
- :109-112 "An object page still carries every forecast's flux grid, so it grows with detections: about 215 MiB per request at 264 detections, and it will reach the limit again at a few times that. The durable fix sends grids only for the newest forecasts and fetches older ones when the page selects them."
- :113-116 "Proposed, not done: an alert on web container restarts with reason OOMKilled ... and the response size on the guard's request log line."
- :46-49 fixtures: `make_outcome` "stores `light_curve={}` on every product. The fixtures hide exactly the column that cost the most."
- Related learning: docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md (title :2 "An API request over its time budget can be paying for Django model instances, not SQL").

## Handoff (docs/handoffs/2026-12-17-dev-0.4.1.md, untracked)
- :68-72 "**Object API response grows with every detection** ... it still carries every forecast's flux grid (49.7 MB for the object above). Memory is no longer the limit, but size and latency grow linearly. Idea, not designed: send grids only for the newest forecasts and fetch older ones on demand. Needs a design conversation with the user."

## CONCEPTS.md
- :50-53 "### Data packet ... The service keeps the packet each product was computed from alongside that product ... the stored packets of a long-lived object add up to far more than its products; pages that show products do not read them."
- :55-56 "### Decoder head  One product a model package can produce from an object, such as a flux forecast at requested times and bands, class probabilities, or redshift."
- No entry for "forecast", "product" or "flux grid" as its own heading (headings :7-67).

## Tests touching this
- app/seldon/tests/test_read_objects.py:141 `test_stored_input_light_curves_are_not_loaded`; :154 `test_flux_series_is_given_in_the_light_curve_unit`; :114 `test_two_deployments_give_two_labeled_series`.
- app/seldon/tests/test_api.py:96 class docstring "``objects`` and ``objects/<dia_object_id>``."; :102, :428 `get(self.client, f"objects/{BIG_ID}")`.
