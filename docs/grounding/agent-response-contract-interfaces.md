# Grounding: SELDON REST and MCP interfaces against the SCiMMA Agent Response Contract 1.0

Extraction only. Quotes are verbatim from the repo as checked out; `file:line` is repo-relative. ARC 1.0 is cited by section number (its text is outside this repo).

## 1. Error and envelope shape (current)

- `app/seldon/api/guard.py:22-23`: "Every response is JSON and carries ``"api_status": "unstable"``. An error body is ``{"api_status": ..., "error": {"code": ..., "message": ...}}``."
- `app/seldon/api/guard.py:139-140`: `return JsonResponse({"api_status": API_STATUS, **_identifiers_as_text(payload)}, status=status)`
- `app/seldon/api/guard.py:153-158`: `{"error": {"code": error.code, "message": error.message}}` ... `response["Retry-After"] = str(error.retry_after)`
- `app/seldon/api/guard.py:68-83`: `class ApiError(Exception)`; `__init__(code, message, status, retry_after: int | None = None)`. No `retryable`, `param` or `params` member exists.
- `app/seldon/api/guard.py:46-47`: `UNAVAILABLE_RETRY_AFTER_SECONDS = 30`. Used at guard.py:233-236 for `service_unavailable` (503).
- `app/seldon/api/guard.py:18-19`: "Anything else gives ``500 internal_error``." `guard.py:64-65`: `UNAVAILABLE_MESSAGE = ...`, `INTERNAL_MESSAGE = "The service failed to answer this request."`
- `app/seldon/api/guard.py:50`: `ALLOWED_METHODS = ("GET", "HEAD")`; `guard.py:264-271`: 405 `method_not_allowed` with message `f"{request.method} is not allowed; the API is read-only."` and `Allow` header.
- `app/seldon/api/guard.py:241-247`: `_too_expensive()` returns `ApiError("query_too_expensive", TOO_EXPENSIVE_MESSAGE)` (400).
- `app/seldon/api/views.py:57-67`: `_invalid` returns `ApiError("invalid_parameter", f"{name} must be {expected}.")`, no `param` member.
- Codes raised in `app/seldon/api/` (grep `ApiError(`): `invalid_parameter` (views.py:57), `range_too_large` (views.py:157), `object_not_found` (views.py:241, 404), `forecast_not_found` (views.py:280, 404), `not_found` (views.py:366, 404), `query_too_expensive`, `service_unavailable`, `method_not_allowed`, `internal_error`.
- Search for `rate_limited`, `busy`, `unsupported_parameter`, `sign_in_required`, `retryable`, `retry_after_seconds`, `param` in `app/seldon/api/`: not found.

## 2. Routes and parameters

- `app/seldon_project/urls.py:9`: `path("api/v0/", include("seldon.api.urls")),`
- `app/seldon/api/urls.py:10-20`:
  ```
  path("objects", views.objects, name="objects"),
  path("objects/<str:dia_object_id>", views.object_page, name="object"),
  path("objects/<str:dia_object_id>/forecasts/<str:dia_source_id>", views.forecast, name="forecast"),
  path("comparison", views.comparison, name="comparison"),
  path("nights", views.nights, name="nights"),
  path("nights/<str:night_name>", views.night, name="night"),
  re_path(r"^(?P<path>.*)$", views.not_found, name="not_found"),
  ```
- `app/seldon/api/views.py:8-9` (docstring): "A range may span at most 31 nights. Lists page with ``limit`` (at most 200; larger values are lowered to 200) and ``offset``, and report their total."
- `app/seldon/api/views.py:36-54`: `OBJECT_NIGHTS = 3`, `COMPARISON_NIGHTS = 30`, `SUMMARY_NIGHTS = 14`, `MAX_NIGHTS = 31`, `DEFAULT_LIMIT = 50`, `MAX_LIMIT = 200`, `MAX_IDENTIFIER = 2**63 - 1`.
- `app/seldon/api/views.py:197`: `limit = min(_count(request, "limit", DEFAULT_LIMIT), MAX_LIMIT)`. Clamp, not refusal. `views.py:198`: `_count(request, "offset", 0)`; no offset upper bound found.
- `app/seldon/api/views.py:180-181`: `if not DECIMAL.fullmatch(value): raise _invalid(name, "a non-negative integer")`.
- Unknown parameters: views read only named keys (`request.GET.get(...)`, views.py:101, 143, 147, 177, 216). No code rejects or lists other keys. Search for `unknown|ignor|unsupported` in `app/seldon/api/` and `app/seldon/tests/test_api.py`: not found.
- `app/seldon/api/views.py:155-160`: `raise ApiError("range_too_large", f"A night range may span at most {MAX_NIGHTS} nights.")`
- `app/seldon/api/views.py:202-221` (`objects`): with `dia_object_id` it searches all history; else `from_night`, `to_night`, `limit`, `offset`.
- `app/seldon/api/views.py:249-251` (`forecast`): "Request, naming the forecast's ``package_name``, ``package_version`` and ``head``." Required via `_required_text` (views.py:88).
- `app/seldon_project/settings.py:157`: `text = os.environ.get("SELDON_API_REQUEST_BUDGET_SECONDS") or "5"` (request budget, default 5 s; `guard.py:193` `run_guarded`).

## 3. Read payloads (what a caller gets today)

- `app/seldon/read/objects.py:39-50` `predicted_class`: "Name the most probable class of a class-probabilities product." Body: `return max(probabilities, key=probabilities.get) if probabilities else None`.
- `app/seldon/read/objects.py:53-90` `outcome_fields` keys (set at 66-78): `"kind"`, `"package_name"`, `"package_version"`, `"head"`, `"stored_at"`, `"app_version"`, `"output_kind"`, `"caveats"`, `"predicted_class"`, `"code"`, `"message"`, `"reason"`.
- `objects.py:82`: `fields["caveats"] = [caveat.get("code") for caveat in outcome.caveats]` (caveat codes only).
- `objects.py:83`: `fields["predicted_class"] = predicted_class(claim.probabilities)`.
- `objects.py:85-86`: `fields["code"] = outcome.code`; `fields["message"] = outcome.message`.
- `objects.py:92-115` `flux_series`: keys `"times"`, `"bands"`, `"flux"`, `"flux_err"`, `"zero_point": LSST_ZERO_POINT`, `"payload_zero_point"`; returns `None` unless `output_kind == OutputKind.FLUX_SERIES` (objects.py:104-105).
- `objects.py:118-146` `_detail_fields`: keys `"deployment"`, `"has_flux_series"`, `"flux_series"`, `"probabilities"` (objects.py:145: `fields["probabilities"] = claim.probabilities`), `"caveat_details"` (objects.py:146: `fields["caveat_details"] = outcome.caveats`).
- `objects.py:295-347` `object_detail` returns `dia_object_id`, `qualifying_event`, `light_curve`, `series`, `unresolved_detections`.
- `objects.py:350-398` `forecast_grid` returns `dia_object_id`, `dia_source_id`, `package_name`, `package_version`, `head`, `deployment`, `flux_series`.
- `objects.py:401-430` `object_light_curve`: `"flux_unit"`, `"zero_point"`, `"points"` (each `band`, `observed_mjd`, `observed_utc`, `flux`, `flux_err`, `dia_source_id`).
- `objects.py:463-476` (in `recent_objects`, def at 433): `"from_night"`, `"to_night"`, `"limit"`, `"offset"`, `"total"`, `"objects"`.
- `objects.py:498` (`search_objects`, def at 477): unknown id gives `{"latest": None, "products": 0, "refusals": 0, "failures": 0}`.
- `app/seldon/read/comparison.py:63-80` `stored_comparison` docstring: "...the definition, the note on what the sample leaves out, the range, the flux unit, when the comparison was last updated and whether it is still being built ... While the comparison is being built there are no rows, models or head-to-head figures."
- `comparison.py:330-353` `_row` keys: `dia_object_id`, `band`, `observed_mjd`, `observed_utc`, `observed_flux`, `observed_flux_err`, deployment label, `head`, `forecast_dia_source_id`, `forecast_flux`, `forecast_flux_err`, `residual`.
- `comparison.py:177-192` `_deployment`: `deployment`, `package_name`, `package_version`.
- `app/seldon/read/nights.py:115` `coverage`, return at `nights.py:219-220`: `"definition": COVERAGE_DEFINITION,`.
- Search for `calibrat`, `reliable`, `confidence`, `spectr`, `redshift` (as a response member, not a package output name) in `app/seldon/read/` and `app/seldon/api/`: not found. Search for `provenance` or `contract_version` in those dirs: not found.

## 4. Model contract package (packages/seldon-model-contract)

- `src/seldon_model_contract/version.py:12`: `CONTRACT_VERSION = "1.1"`.
- `SPEC.md:14`: "1.1 added the `unsupported_request` refusal, the `truncated_light_curve` caveat, the head fields `validated_range`, `uncertainty_calibrated`, and `producible` (section 4)..."
- `SPEC.md:83-84`: "`validated_range`: the range of input the head was trained and checked on ..." / "`uncertainty_calibrated`: `true` or `false`, on a `scalar` head only, saying whether the `uncertainty` it returns is a calibrated one or only indicative."
- `SPEC.md:71`: `"validated_range": {"min_points": 8, "max_points": 256, "max_eval_span_days": 1104.0},`
- `src/seldon_model_contract/heads.py:261-262`: "On a ``scalar`` head, whether its uncertainty is calibrated; ``None`` when not stated. Added in contract 1.1."; `heads.py:272`: `uncertainty_calibrated: bool | None = None`.
- `heads.py:24-41` `OutputKind`: `FLUX_SERIES = "flux_series"` (27), `CLASS_PROBABILITIES = "class_probabilities"` (33), `SCALAR = "scalar"` (37), `NAMED_VALUES = "named_values"` (41).
- `SPEC.md:99-107` (section 6): `class_probabilities`: "`probabilities`: class name to probability"; `scalar`: "`value`, `uncertainty`, and an optional `unit`"; `named_values`: "`values`: name to number". `SPEC.md:107`: "A payload may carry extra keys; readers keep them."
- Refusal codes: `src/seldon_model_contract/vocabulary.py:19` `class RefusalCode(str, Enum)`: `MISSING_ZERO_POINT`, `UNKNOWN_BAND`, `NO_USABLE_OBSERVATIONS`, `INCOMPATIBLE_CHECKPOINT`, `UNSUPPORTED_REQUEST` (added 1.1). `SPEC.md:139-149` table (section 8).
- Caveat codes: `vocabulary.py:42` `class CaveatCode(str, Enum)`: `SPARSE_LIGHT_CURVE`, `UNTRAINED_BAND`, `EVAL_SPAN_BEYOND_TRAINING`, `EXCLUDED_POINTS`, `TRUNCATED_LIGHT_CURVE` (added 1.1). `SPEC.md:155-165` table (section 9) gives each detail: `n_observations`, `min_points`; `bands`; `eval_span_days`; `pairs`, `n_points`; `n_observations`, `max_points`.
- Caveat structure: `src/seldon_model_contract/results.py:40-49` `class Caveat`: fields `code: str` and `detail: Mapping[str, Any]`. No `message` field.
- `results.py:120-132` `class Product`: `kind: OutputKind`, `payload`, `caveats: tuple[Caveat, ...]`. `results.py:151-162` `class Refusal`: `code: str`, `message: str`, `detail`.
- `SPEC.md:167`: "It must not return a product that hides a reason it could not defend; when an input is outside its validated range, it says so in a caveat or refuses."
- `SPEC.md:153`: "a problem with the object's own data (`unknown_band`, `missing_zero_point`, `no_usable_observations`) takes precedence over a problem with the request (`unsupported_request`)."
- `SPEC.md:188`: "A reader keeps a refusal or caveat code it does not know, as given."
- Calibration on class probabilities: search `grep -rn calibrat packages/seldon-model-contract --include=*.py --include=*.md`: hits only in heads.py (261-287), SPEC.md:84 and tests/test_results.py (181-213). No calibration member on `Product`, `Refusal` or `Caveat`.

## 5. Stored data (app/seldon/models.py)

- `models.py:298-323` `ModelDeployment`: `package_name` (320), `package_version` (321), `contract_version` (322), `artifact_digest` (323, "The sha256 of the package's wheel.").
- `models.py:346-370` `HeadRevision`: `head` (367), `enabled` (368), `inputs` (369, "The head's input templates"), `effective_at` (370).
- `models.py:382` `OutcomeClaim`; `models.py:407-408`: `REFUSAL = "refusal"`, `FAILURE = "failure"`.
- `models.py:441-463` `Product`: `output_kind` (458), `payload` (459), `caveats` (460, `JSONField(default=list)`), `light_curve` (461), `app_version` (462).
- `models.py:469-489` `HeadRefusal`: `code` (485, "The refusal code, kept verbatim even when outside the ..."), `message` (486).
- `models.py:492-512` `ProductFailure`: `reason` (509), `app_version` (511).
- Search for `calibrat|validated_range|producible` in `app/seldon/models.py`: not found. Search for `artifact_digest` or `contract_version` in `app/seldon/read/`, `app/seldon/api/`: not found.

## 6. On-demand forecasting path

- `services.py:33`: `PACKAGE_VARIABLE = "SELDON_WORKER_PACKAGE"`; `services.py:36-37`: `class NoModelPackageError(LookupError)`: "No single model package can be used in this image." `services.py:79-82`: `def request_products(` ... "Ask this image's model package for products, with default inputs."
- `docs/guides/running-a-forecast.md:3-4`: "This guide shows how to turn a light curve into SELDON products on demand, with a model worker image. It runs on an ordinary CPU container: no GPU, no HPC allocation, and no training data."
- `running-a-forecast.md:8-12`: "It works only inside a worker image, because the service image holds no model: each model package runs in a worker image of its own. There is no web form, REST API, or MCP interface yet; the only HTTP endpoint is `/healthz`."
- `running-a-forecast.md:34-37`: "Nothing is stored. The objects run as one batch. The first call in a process loads the model, which takes a few seconds and about 1.7 GB of memory; later calls in the same process reuse it."
- `running-a-forecast.md:46-49`: `NoModelPackageError` "when the image has no usable package (as in the service image)"; `ValueError` "when a head is not one the package declares, or a packet has no points."
- `running-a-forecast.md:77-81` head table: `flux_forecast` (`flux_series`), `classification` (`class_probabilities`, nine classes ILOT ... SNIb/c), `basis_parameters` (`named_values`: `global_offset`, `global_amplitude`, `redshift`).
- `running-a-forecast.md:82-84`: "**Read the caveats before trusting a product.** They replace the old regime indicator."
- `app/Dockerfile:1-10`: "service (the default target) ... No torch, no seldon_core, no model package" and "worker: the service plus exactly one model package ... Run it as `python manage.py forecast_worker`."
- `app/Dockerfile:39`: `ARG TORCH_VERSION=2.9.0+cpu`; `app/Dockerfile:52-53`: `RUN pip install --no-cache-dir "torch==${TORCH_VERSION}" \` / `--index-url https://download.pytorch.org/whl/cpu`.
- `app/requirements.txt:1-4`: "torch, lightning, and seldon_core belong to the model a worker image runs, not to the service".
- Management commands: `app/seldon/management/commands/` has `forecast_worker.py`, `consume_alerts.py`, `replay_alerts.py`, `alert_report.py`, `release_light_curves.py`, `compare_replays.py`, `capture_alerts.py`, `serve_metrics.py`, `summarize_nights.py`, `migrate_locked.py`, `model_heads.py`. None takes a caller-supplied light curve.
- Search `request_products|load_package` in `app/seldon_project/urls.py`, `app/seldon/api/`, `app/seldon/web/`: not found. `app/seldon_project/urls.py:8-10` routes: `healthz`, `api/v0/`, web.

## 7. The site as an API client

- `app/seldon/web/static/web/common.js:4-5`: "Every page reads the service's own JSON API under /api/v0/ and builds its content with DOM calls (never innerHTML)..."
- `common.js:12`: `const API = "/api/v0/";`
- `common.js:41-44`: `const detail = body && body.error && body.error.message ? " " + body.error.message : "";` then `message: "The API returned an error (HTTP " + response.status + ")." + detail`. Reads `error.message` only; never `error.code`, `api_status` or `retryable`.
- Call sites: `comparison.js:195` `fetchApi("comparison", { limit: PAGE_SIZE, offset: offset })` (PAGE_SIZE 100, comparison.js:17); `nights.js:124` `fetchApi(oneNight ? "nights/" + encodeURIComponent(oneNight) : "nights")`; `object.js:293-294` `fetchApi("objects/" + ... + "/forecasts/" + encodeURIComponent(entry.outcome.dia_source_id), ...)`; `object.js:367` `fetchApi("objects/" + encodeURIComponent(diaObjectId))`; `objects.js:49` `fetchApi("objects", { limit: PAGE_SIZE, offset: offset })` (PAGE_SIZE 50, objects.js:10); `objects.js:77` `fetchApi("objects", { dia_object_id: wanted })`.
- Refusal and caveat use in site: `object.js:57` `if (outcome.kind === "refusal") return "Refused (" + outcome.code + ")";`; `object.js:220` `(c.code || "caveat") + (c.message ? ": " + c.message : "")`. `object.js:192`: "The flux forecast could not be loaded. " + entry.error + " Untick it and tick it again to retry."
- Search `api_status` in `app/seldon/web/`: not found.
- `app/seldon/web/templates/web/base.html:29`: `<a href="/api/v0/objects">API</a> (unstable)`; `home.html:23`: "The API is unstable: its responses and the data behind them may still change."

## 8. Tests that pin the current shape

- `app/seldon/tests/test_api.py:117`: `self.assertEqual(body["api_status"], "unstable")`
- `test_api.py:150`: `self.assertEqual(response.json()["error"]["code"], "invalid_parameter")`
- `test_api.py:170-180` `test_limit_over_200_is_lowered_to_200`: `limit="1000"` gives `body["limit"] == 200`.
- `test_api.py:434`: `response.json()["error"]["code"], "range_too_large"`; `test_api.py:292`: `"forecast_not_found"`; `test_api.py:625`: `"method_not_allowed"`; `test_api.py:648`: `"query_too_expensive"`; `test_api.py:661`: `self.assertEqual(response["Retry-After"], "30")`; `test_api.py:663`: `"service_unavailable"`; `test_api.py:671`: `"not_found"`.
- `app/seldon/tests/test_read_objects.py:182`: `self.assertEqual(products["2.0.0"]["caveats"], ["sparse_light_curve"])`.
- `app/seldon/tests/test_deployments.py:121,141,149`: stored head fields `uncertainty_calibrated`, `validated_range`, `producible` (stored, not in responses).
- Search `provenance|retryable|retry_after_seconds|does_not_answer` in `app/seldon/tests/`: not found. No test of unknown parameters: `grep -n "unknown\|ignor\|unsupported" app/seldon/tests/test_api.py`: not found.

## 9. Version, URL, caches, limits, dependencies

- `app/seldon_project/settings.py:14-27`: `def resolve_app_version() -> str:` ... `return os.environ.get("APP_VERSION") or "local"`; `APP_VERSION = resolve_app_version()`.
- `app/seldon/views.py:55` and `:76`: `"app_version": settings.APP_VERSION,` (the `/healthz` body).
- `app/seldon/web/templates/web/base.html:35`: `{% if app_version_url %}<a href="{{ app_version_url }}">{{ app_version }}</a>{% else %}...` (footer). `app/seldon/web/context_processors.py:12`: "A release version: the image tag (``0.2.3``) or the git tag (``v0.2.3``)."
- Public URL and caches: search `PUBLIC_URL|SITE_URL|CACHES|cache_page|lru_cache` in `app/seldon_project/` and `app/seldon/`: not found.
- Rate limits: search `ratelimit|rate_limit|throttl` (case-insensitive) in `app/`: not found.
- `app/requirements.txt:5-16`: `confluent-kafka==2.16.1`, `coverage==7.9.0`, `Django==5.2.6`, `fastavro==1.13.1`, `gunicorn==23.0.0`, `psycopg[binary]==3.2.13`, `pydantic==2.9.2`, `pydantic-settings==2.5.2`, `whitenoise==6.12.0`, `prometheus_client==0.21.1`.
- Search `openapi|mcp|redis|memcache|rest_framework|ninja` (case-insensitive) in `app/requirements.txt` and `app/seldon*/`: not found. `does_not_answer` or an OpenAPI document in the repo: not found.

## 10. Plan and strategy statements that defer REST, MCP and auth

- `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md:52`: "**The web pages are clients of a read-only JSON API built now.** REST and MCP later become a stabilized version of that API and a wrapper around it, so all three stay views of one output."
- `:78` (R9): "On DEV it is labeled unstable; the stable REST contract belongs to the Distribution track."
- `:155-156`: "Publishing forecasts to Hopskotch, and the stable REST contract and MCP server of the Distribution track." / "CILogon sign-in for team views, and any authorization on views."
- `:171`: "Shares this plan's read API (R9): stable REST stabilizes it and MCP wraps it."
- `:188`: "The read API can change on DEV without notice; anyone using it before the Distribution track accepts that."
- `:565`: "An MCP server: belongs to the Distribution track."
- `STRATEGY.md:90-96` (`### Distribution`): "Hopskotch broadcast plus the web, REST, and MCP interfaces, all as views of one forecast output."
- Authentication: search `authenticat|sign-in|oauth|oidc|api key|token` in `docs/plans/`, `docs/guides/`, `STRATEGY.md`: only the CILogon line (plan :156). Not found: any caller-authentication design.
- Not found in `docs/plans/`: a decision on an on-demand HTTP route, caller-supplied light curves over HTTP, or the API's own contract version.

## 11. docs/solutions on API performance

- `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md`: frontmatter `module: read-api`, tags include `api, budget, query-too-expensive, nights, latency`. Body: "The guard answers `400 query_too_expensive` once the wall-clock deadline is past, whether the time went to Postgres or to Python." Correction 2026-12-19: "the 14-night default reached the budget again at ordinary volumes ... Stored per-night summaries replaced it in scimma/seldon-service#52 (release 0.6.0)."
- `docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md`: tags include `api, memory, oomkilled, select-related, defer`. Body: "The object page sends every forecast's full flux grid (about 2,500 points each, 46 MB of JSON for this object)" and the fix is in `app/seldon/read/objects.py` `_object_records` `.select_related(...)`.
