# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). At release, rename `[Unreleased]`
to the new version and date, then tag the commit `v<version>`; the tag builds
and publishes the images (see `docs/guides/releasing.md`).

## [Unreleased]

### Added

- Pull requests and `main` run the tests a change needs, and report one result,
  `Tests passed`. A change to documents alone runs none. The README says what
  runs when, and the release guide has a new step that runs every suite before
  a tag.

### Changed

- The forecaster images install `seldon_core` from the public repository
  `skai-institute/seldon`, at the same versions as before. Building them no
  longer needs a GitHub token: `GH_BUILD_TOKEN` and the Actions secret
  `SELDON_CORE_READ_TOKEN` are no longer used.
- The consumer guide says to save the Lasair filter with the lite light curve.
  Full alerts pass Lasair's daily limit of 100 MB on most nights, and Lasair
  drops every alert after that.

### Fixed

- A Lasair message saying the filter is over its daily quota is recorded as an
  intake skip with the reason `over daily quota`. It was recorded as
  `missing classification`, which hid that alerts were being dropped.

## [0.10.1] - 2026-12-31

### Fixed

- The consumer no longer runs out of memory refreshing the forecast comparison
  for an object with many forecasts and a long light curve. The refresh reads
  each stored packet's end time in the database instead of loading every
  packet.

## [0.10.0] - 2026-12-30

### Changed

- Class search, over REST and in the chat tools, leaves out objects whose light
  curve has only negative flux, meaning they were always fainter than in
  Rubin's reference image. Each list counts them in `negative_flux_left_out`,
  and `include_negative_flux=true` ranks them.
- Asking for an object or a forecast SELDON does not have answers `not_found`
  with `param` or `params`, which an unknown path does not have.

### Added

- A model result computed from only negative flux carries the caveat
  `negative_flux_only` wherever it is shown.

### Fixed

- The OpenAPI document says that a caveat is given only on the part it
  qualifies, and its examples no longer repeat one at every level. It also
  states the size limit of an identifier, what `package_name` does alone, what
  the class abbreviations mean, and that a predicted class can be barely ahead
  and a predicted peak in the past or too faint to observe.
- The `/connect` page says that its Claude steps are for a browser.

### Deployment

- Migration `0020_class_score_rules_version` makes `summarize_nights` read every
  stored result once more, to mark those with only negative flux. That can take
  several runs. Class searches keep answering meanwhile, but still rank the
  objects not yet marked and gain no new scores; `scores_refreshed_at` moves
  again once it is done.

## [0.9.0] - 2026-12-29

### Changed

- **Breaking:** the REST API follows version 1.1 of the SCiMMA Agent Response
  Contract (https://github.com/scimma/agent-response-contract).
  - An error body is flat: `code`, `message` and `retryable`, with `param` or
    `params` naming what was wrong and `retry_after_seconds` equal to the
    `Retry-After` header. It used to nest `code` and `message` under `error`.
  - `object_not_found` and `forecast_not_found` are now `not_found`, and
    `range_too_large` is `invalid_parameter` naming `from_night`.
  - An unknown query parameter is refused with `unsupported_parameter`
    instead of ignored, and a `limit` over the maximum is refused instead of
    lowered. A night range or paging beside `dia_object_id` is refused too.
  - `api_status` is `preview` instead of `unstable`.
  - An outcome's `caveats` are objects with `code`, `message` and `detail`;
    `caveat_details` is gone.
- Every successful response carries `provenance` and `caveats`. Each model
  result names its `model` and `input`, and class probabilities and broker
  scores are marked `uncalibrated`. Caveats also say when the comparison is
  still being built and which nights have no stored figures yet.

### Fixed

- A night at either end of the calendar, such as `0001-01-01`, gives a 400
  naming the parameter instead of a 500.

### Added

- `GET /api/v0/forecasts` answers for one or several objects in one request:
  each one's status, latest class probabilities and flux forecast summary per
  live model.
- `GET /api/v0/class-search` ranks objects by each live model's score for a
  class, one list per model, with the forecasts of the objects listed. Scores
  from sparse light curves are left out and counted unless asked for.
- `GET /api/v0/service` describes the live models and their classes, the
  brokers and their cuts, the limits in force and what SELDON does not answer.
- `GET /api/v0/openapi.json` describes every route, parameter, response
  member and code.
- Class searches, REST lookups of several objects, and the chat tools that read
  forecasts share a cap on how many run at once (`SELDON_HEAVY_REQUEST_LIMIT`).
  Over it the answer is `503 busy` with `Retry-After`.
- Chat assistants can use SELDON over MCP at `/mcp`, without signing in. Four
  read-only tools look objects up, find the top objects of a class, report how
  the models are doing, and describe the service. Protocol 2026-07-28 and the
  versions back to 2025-03-26 are served.
- The `/connect` page says how to connect Claude and ChatGPT.
- Each chat tool call leaves a record without who made it, for
  `SELDON_TOOL_CALL_RETENTION_DAYS` days. `manage.py tool_calls` prints them,
  and `SELDON_TOOL_CALL_RECORDING=false` turns them off.
- The API's caps are settings (`SELDON_API_MAX_NIGHTS`,
  `SELDON_API_PAGE_MAX` and others in `env/.env.default`), so a deployment
  can change them without a release.

### Deployment

- Migration `0018_class_scores` adds the table class searches read, and
  `summarize_nights` fills it. Until the first fill is complete, a class
  search answers `503 service_unavailable`.
- `/mcp` is the first address that reads a request body. Put a proxy in front
  that buffers it and limits its size, so that a slow upload cannot hold a web
  worker.
- Migration `0019_tool_calls` adds the table of tool-call records, and
  `summarize_nights` deletes the old ones. Set
  `SELDON_TOOL_CALL_RETENTION_DAYS` on that job if it is not 90.
- Set `SELDON_DESCRIBED_BROKERS` on the web server to the brokers the consumer
  reads. If the consumer's cuts are changed, set the same variables on the web
  server, which describes them.
- The web server needs `SELDON_PUBLIC_BASE_URL`, the address it is reached
  at, and does not start without it. No other workload needs it.

## [0.8.1] - 2026-12-26

### Fixed

- The hourly sweep of expired pending detections no longer keeps the
  consumer from polling its brokers. A large sweep could outlast Kafka's
  5-minute poll limit and get the consumer dropped by every broker. It now
  runs in slices of at most 2 s, at least 10 s apart, each committed on its
  own, and logs each slice's duration and how many objects are left. Set
  them with `consume_alerts --sweep-seconds` and `--sweep-pause-seconds`
  (#63).

## [0.8.0] - 2026-12-23

### Added

- seldon-modular-model 1.1.0, the SELDON team's ModularSELDON package for
  contract 1.1, ships beside the reference as a second model package, with
  its own forecaster image (`forecaster-modular`, built by release CI under
  the same publishing switch) and an opt-in compose service
  (`--profile forecaster_modular`). It declares `flux_forecast`,
  `classification` and `redshift`.
- `run/seldonctl slim_dev worker-test [reference|modular]` runs a
  forecaster's package tests and the conformance kit in a one-off
  container. Worker images install pytest, which the modular package's
  tests use.

### Changed

- The forecast comparison compares the live deployments with a flux head
  (at most the two registered last) against each other instead of pooling
  every deployment. Each model gets its own residual histograms with the
  share within one sigma and the median's bin; with two models they cover
  the shared set (measurements both forecast from the same detection), and
  each band gets head-to-head figures: how often each was closer by
  absolute flux error, ties, and the median difference. Retired releases
  are no longer compared. `/api/v0/comparison` replaces `histograms` with
  `models` and adds `head_to_head`. Migration 0017 clears the stored
  comparison and it is rebuilt under rules version 2, so the page reads as
  being built until the consumer catches up; registering or retiring a
  flux deployment also rebuilds it.

### Migration

- No hold-writers window is needed: migration 0017 changes only the
  derived comparison tables. Roll out well clear of the 17:00 UTC database
  dump, which holds locks that make the migration wait while the old
  consumer is already stopped.
- Expect two rebuilds: one after 0017, and a restart once the
  seldon-modular-model forecaster first registers. Each takes about
  (flux forecasts / 1,000) x 2 minutes. Wait until the comparison no longer
  reads as being built before enabling the new model's heads.
- Rolling back is not a tag revert, because the previous release cannot
  write the new comparison state. From this release's image run
  `python manage.py migrate seldon 0016`, which clears the derived
  comparison first, then revert the image tag; the previous release
  rebuilds the comparison under its own rules.

### Fixed

- `summarize_nights` and `release_light_curves` skip a run that starts
  before the consumer has applied this image's migrations: they print that
  they skipped, change nothing and exit without an error, and the next
  scheduled run does the work. During the 0.7.0 switch-over on DEV a
  nights-summary run started on the new image before migration 0014 and
  failed on a column that did not exist yet (#69).
- The consumer's broker baselines, stored stream gaps and the comparison
  refresh's final state save each run in their own transaction, so a
  database error in one of them rolls back only that write. Without that, a
  failure inside the write broke the surrounding transaction under a test
  case and the consumer retried forever (#55). Production runs in
  autocommit and was not affected.

## [0.7.0] - 2026-12-22

### Changed

- Each delivery records the light-curve points its alert carried as one
  sorted list of point keys on the delivery itself, instead of one link row
  per point. Every alert re-sends its object's history, so the link table
  grew with deliveries times light-curve length: on DEV it held 215M rows,
  35 of the database's 41 GB, when Babamul's light curves grew to 400-800
  points this month. A forecast is still built from exactly the points its
  earliest delivery carried. A point stored under another object than the
  delivery's (an alert can carry a `diaSourceId` already stored for another
  object) also gets a cross-object row, so the pending sweep never deletes
  it (#62).
- The pending sweep deletes an object's points only when it deletes the
  object, keeping any point another object's delivery carried. An object
  that still has detections keeps every point, including one only a
  discarded alert carried, which was deleted before.

### Added

- `release_light_curves` management command, run hourly by a scheduled job.
  It empties the point lists of an owed or missed detection's deliveries
  once its object's qualifying detection was observed at least 150 days
  ago (`--release-after-days`), the detection has been owed for the
  pending hold, and no live deployment has a claim for it still due. The
  detection is marked released and is never claimed again, so a model
  enabled later with a past effective time does not forecast it; its
  products and their stored packets, its deliveries' times and the
  object's points stay. On DEV the first detections become eligible about
  150 days after intake began, around May 2027.
- Forecast workers wait at start until the consumer has applied every
  migration, so a worker on a new image never reads a column that does not
  exist yet.
- The coverage figures, the stored Nights summaries and the
  oldest-unclaimed gauge no longer count a released detection as due. The
  summary rules version is now 2, so `summarize_nights` recomputes every
  stored night once after this release.

### Migration

- Migrations 0015 and 0016 convert every delivery's links into its point
  list, check that the two agree, and drop the link table. The conversion
  runs while the consumer starts, so do it in a hold-writers window: on DEV
  it is expected to take tens of minutes (rehearse it, and both rollbacks
  below, on a restored dump first). Kafka keeps 7 days of alerts, so intake
  catches up afterwards. Start so the rehearsed duration ends well before
  16:00 UTC (a dump missed at 17:00 can still start an hour late), and not
  on a Sunday near the 19:00 UTC restore test. The web pod keeps running
  and shows errors until the migrations finish. The hold suspends the
  17:00 UTC dump and releasing it resumes it, so what matters is that the
  migrations finish before 17:00 once step 4 releases the hold; see
  `docs/solutions/integration-issues/hold-writers-switch-over-window-on-dev.md`.
  1. Merge the gitops change that adds the `releaseLightCurves` CronJob,
     disabled, so it exists and is suspended with the other jobs.
  2. Set `holdWriters: true` in `apps/seldon-service/values-dev.yaml`. Wait
     until `kubectl -n seldon-service get deploy` shows the consumer and
     forecaster at 0 and `kubectl -n seldon-service get jobs` shows no
     active job. Check the headroom:
     `kubectl -n seldon-service exec deploy/seldon-db -- df -h /var/lib/postgresql/data`
     (DEV: about 105 GB free; the conversion rewrites every delivery row
     before the link table is dropped).
  3. Take a dump while writers are held, and wait for it to finish:
     `kubectl -n seldon-service create job --from=cronjob/db-dump db-dump-manual-<YYYYMMDDHHMM>`,
     then `kubectl -n seldon-service wait --for=condition=complete job/db-dump-manual-<YYYYMMDDHHMM> --timeout=2h`.
     Its log ends with `dump complete: {"timestamp":"<TS>",...}`. Copy
     `<TS>.dump` and `<TS>.manifest.json` from `daily/` to `retained/` with
     rclone as in the gitops `docs/cutover-from-workstation.md` step 4, or
     with an in-cluster Job that keeps the secrets in the cluster (same
     learning); `daily/` is pruned after 7 days.
  4. Set `image.tag` to this release and `holdWriters: false` in one
     change. The consumer applies the migrations, logs
     `Converted point sets for deliveries ...`, and starts consuming;
     forecasters start once the migrations are applied.
  5. Enable the `releaseLightCurves` CronJob. Every environment needs it,
     production included, or its point lists are never released.
- If the parity check fails, migration 0015 raises, the link table is
  left in place, and the consumer restarts and retries the migration. By
  then step 4 has released the hold, so hold writers again before backing
  out:
  1. Set `holdWriters: true` again, keeping the new `image.tag`, and wait
     for the consumer and forecaster to be at 0. Save the consumer log with
     the mismatch counts.
  2. Back out from the web pod, which runs the new image:
     `kubectl -n seldon-service exec deploy/web -c web -- python manage.py migrate seldon 0013`,
     then `kubectl -n seldon-service exec deploy/web -c web -- python manage.py showmigrations seldon`
     should show 0014, 0015 and 0016 unapplied.
  3. Set `image.tag` back to the previous release and `holdWriters: false`
     in one change, and leave the release CronJob disabled: the previous
     release has no such command.
- After 0016 the previous release cannot run against the database, and a
  restore loses work: Kafka offsets live on the brokers, so alerts consumed
  after the step 3 dump are not delivered again, and forecasts stored since
  are gone. To roll back anyway, hold writers, disable the `serviceAlerts`
  and `backupAlerts` groups, confirm no writer pod or active job, drop and
  recreate the database
  (`kubectl -n seldon-service exec -i deploy/seldon-db -- sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE seldon WITH (FORCE)" -c "CREATE DATABASE seldon OWNER \"$POSTGRES_USER\""'`,
  the one destructive step), and restore `retained/<TS>` with the
  `restore.dumpPath` parameter and an explicit sync as in the gitops
  `docs/cutover-from-workstation.md` step 5. Then clear the parameter, set
  `image.tag` back to the previous release, disable the release CronJob,
  sync the `monitoring` application so the exporter's grants are restored,
  release the hold and re-enable the alerts.

## [0.6.1] - 2026-12-19

### Fixed

- The consumer no longer exits when a broker commit fails because the
  group coordinator cannot be reached for the moment (`_WAIT_COORD`, a
  timeout, a transport error, or the coordinator moving). The commit is
  logged and left for the partition's next commit to cover, as a commit
  refused by a rebalance already was, and the batch's other partitions are
  still committed. On DEV on 2026-12-19 a stall of every broker connection
  at once ended the consumer this way and Kubernetes restarted it.

## [0.6.0] - 2026-12-18

### Changed

- The Nights page, `/api/v0/nights` and `/api/v0/nights/<night>` read each
  night's summary from stored rows instead of computing coverage and
  latency from every product, delivery and detection on each request, so a
  request costs the same for 1 or 31 nights however busy they were. The
  14-night default had reached the 5-second request budget on DEV (#36).
  Each night now carries `pending` and `summarized_at`, and the summary
  carries `checked_at`, when the stored nights were last confirmed up to
  date. A night not yet stored is `pending` and holds only its `alerts`.

### Added

- `summarize_nights` management command, run every few minutes by a
  scheduled job, which recomputes the current night and every night whose
  detections, outcomes or products changed since its summary was stored.
  The first run after this release stores every night with data (#36).

## [0.5.0] - 2026-12-18

### Changed

- `/api/v0/objects/<dia_object_id>` no longer sends every flux forecast's
  grid. Each outcome now says whether it has a flux forecast in
  `has_flux_series`, and `flux_series` holds the grid only for each
  deployment head's newest flux forecast, the one the object page plots by
  default; it is `null` for the others. Read any other forecast's grid from
  `/api/v0/objects/<dia_object_id>/forecasts/<dia_source_id>` with the
  `package_name`, `package_version` and `head` of its outcome. The response
  for a long-lived object drops from tens of megabytes, and its request no
  longer loads every stored grid; the object page fetches an earlier
  forecast's grid when it is ticked (#49).

## [0.4.1] - 2026-12-17

### Fixed

- The object page answered 502 for long-lived objects: its API call loaded
  the input light curve stored with every product, which the page never
  shows, and for an object with a few hundred detections that took the web
  container past its memory limit, so it was killed along with every
  request in flight. The object detail no longer loads those light curves
  (#46).

## [0.4.0] - 2026-12-16

### Added

- Model contract 1.1 (`seldon-model-contract` 1.1.0). It adds a registry of
  survey names and band spellings, the `unsupported_request` refusal for a
  requested input a package cannot serve, and the `truncated_light_curve`
  caveat. Heads may declare a validated range, whether a scalar's uncertainty
  is calibrated, and the bands they can produce. The conformance kit judges
  each package by the contract version it declares, so a package that
  declares a literal `"1.0"` keeps passing, and checks the 1.1 additions for
  1.1 packages. The service runs 1.0 and 1.1 packages side by side; no
  database migration (#44).

### Migration

- A package written to the 1.0 guide sets
  `contract_version=CONTRACT_VERSION`, which now reads `"1.1"`. Rebuilt
  against contract library 1.1 unchanged, it would claim 1.1 and be checked
  against the survey registry. Before installing library 1.1, either change it
  to the literal `"1.0"`, or adopt 1.1 deliberately by declaring `"1.1"` and
  requiring `seldon-model-contract>=1.1,<2`.

### Changed

- The reference model is release 2.1.0 under contract 1.1. It refuses a
  requested band it cannot produce with `unsupported_request` instead of
  `unknown_band`, and it declares its 32-point training minimum and its
  producible bands; its forecasts are unchanged. After the new forecaster
  image deploys, re-enable its heads for 2.1.0 (see
  `docs/guides/releasing.md`) (#44).

## [0.3.1] - 2026-12-16

### Fixed

- The consumer recorded a suspected stream gap for every broker on every
  night, and before, after and between Rubin's bursts, because it treated any
  broker quiet for the silence period inside a fixed UTC night window as a
  gap. A broker's silence now adds up only while another broker is
  delivering: when every broker is quiet at once, Rubin is not sending and
  nothing is recorded. A pause adds nothing, and a lull in a sparse or bursty
  stream does not restart the count. The night hours no longer affect gaps;
  they still set the `seldon_night_window` gauge (#29, #41).

### Added

- `seldon_consumer_heartbeat_age_seconds`: each consumer instance records a
  heartbeat about once a minute after a cycle whose batches committed, so a
  stopped or stalled consumer can be told from a quiet night. Migration 0012
  adds its table. The alert rules that use it, and the relative
  broker-silence rule, change in the gitops repository after this release
  (#41).

## [0.3.0] - 2026-12-09

### Added

- A site header and footer on every page, in the style of Astrodash: the
  SCiMMA logo, the page links, support and bug-report links, the running
  version linked to its changelog, the institutions, and the NSF and Simons
  Foundation acknowledgements.
- A Home page at the site root: what SELDON is, what each page shows, the
  paper to cite, and the API link.
- A Team page, read from `app/seldon/web/team.json`; it ships empty and says
  the list is being prepared.
- `SELDON_SITE_PREVIEW`: set to `true`, the header shows a "Preview" marker
  and Home says the data and the API may still change. Optional, off unless
  set. See `docs/guides/editing-the-site.md` (#38).

### Changed

- The object list moved from `/` to `/objects`. Links to `/` now open the
  Home page; object, comparison and Nights addresses are unchanged (#38).

## [0.2.3] - 2026-12-08

### Fixed

- The Nights page and `/api/v0/nights` failed with `query_too_expensive` once
  a night held tens of thousands of products: the latency figures built a
  Django model instance for every product, claim, detection and delivery, one
  night at a time, and ran past the request time budget. They now read plain
  rows once for the whole night range; the figures are unchanged (#32, #35).

## [0.2.2] - 2026-12-08

### Fixed

- The forecast comparison loaded every flux forecast into the web process on
  each request, which ran the DEV web pod out of memory. It is now served from
  stored rows that the alert consumer keeps current in the background (every
  2 minutes, at most 10 s of work per run; `consume_alerts
  --comparison-refresh-minutes` and `--comparison-refresh-seconds`), so a
  request reads one page of rows and per-night counts and no forecast
  payloads. Migration 0011 adds the stored comparison's tables; after a
  deploy the comparison reads as still being built until the consumer has
  computed every object (#26, #31).

### Changed

- A measurement is now compared with the most recent forecast before it
  across all stored forecasts, and its row belongs to the night range that
  contains that forecast's detection night. A range that ends in the past can
  therefore change when a newer forecast arrives; ranges ending tonight give
  the same results as before.
- `/api/v0/comparison` adds `updated_at` and `building`, and the comparison
  page shows when the comparison was last updated, or that it is still being
  built.

## [0.2.1] - 2026-12-08

### Fixed

- A broker that had never committed had no
  `seldon_broker_last_commit_age_seconds` series, so the broker-silence alert
  could never fire for it. The consumer now records its start as the
  last-commit time of each enabled broker that no consumer has committed
  yet, so that broker's silence is measured from then. A real commit is never
  overwritten (#27).

## [0.2.0] - 2026-12-06

### Added

- Team pages for judging the model's forecasts: recent objects with search,
  an object's light curve with each deployment's forecasts overlaid, the
  forecast-versus-later-data comparison, and the nightly summary. They are
  anonymous, read `/api/v0`, and load nothing from other hosts (Plotly.js
  3.7.0 is served with the static files).
- `/api/v0`, a read-only JSON API for the same data. Every response carries
  `"api_status": "unstable"`. Each request runs read-only under a statement
  timeout and a time budget (`SELDON_API_REQUEST_BUDGET_SECONDS`, default 5);
  pages hold at most 200 rows and ranges at most 31 nights. Object ids are
  strings.

### Changed

- `alert_report`, the pages, and the API share one set of queries
  (`seldon.read`), so they report the same numbers. `alert_report`'s output
  is unchanged.
- The nightly summary counts outcomes from retired deployments too, so nights
  forecast before a release change keep their numbers.
- Releases publish the `forecaster-reference` image as well. 0.1.0 built it
  but published the `service` image alone.

## [0.1.0] - 2026-12-06

### Added

- Release builds: a `v*.*.*` tag publishes the `service` and
  `forecaster-reference` images to the GitLab registry of
  `ncsa-caps-rse/seldon-k8s-gitops`.
- `deploy-contract.yaml`, the environment each deployed workload must receive.
- `serve_metrics`, a private Prometheus endpoint with gauges for broker
  silence, the night window, due and unclaimed outcomes, and worker heartbeats.

### Changed

- Reference model package 2.0.1: the 2.0.0 model and checkpoint, unchanged,
  repackaged with an exact build backend so a rebuild of one version gives
  the same wheel digest. Deployments register 2.0.1 as a new release.
