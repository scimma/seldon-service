# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). At release, rename `[Unreleased]`
to the new version and date, then tag the commit `v<version>`; the tag builds
and publishes the images (see `docs/guides/releasing.md`).

## [Unreleased]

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

### Migration

- Migrations 0015 and 0016 convert every delivery's links into its point
  list, check that the two agree, and drop the link table. The conversion
  runs while the consumer starts, so do it in a hold-writers window: on DEV
  it is expected to take tens of minutes (rehearse it on a restored dump
  first). Kafka keeps 7 days of alerts, so intake catches up afterwards.
  Finish the window well before the 17:00 UTC backup, and not on a Sunday
  near the 19:00 UTC restore test. In the gitops repository:
  1. Set `holdWriters: true` in `apps/seldon-service/values-dev.yaml` and
     wait for `kubectl -n seldon-service get deploy` to show the consumer
     and forecaster at 0.
  2. Take a dump while writers are held, and wait for it to finish:
     `kubectl -n seldon-service create job --from=cronjob/db-dump db-dump-manual-<YYYYMMDDHHMM>`,
     then `kubectl -n seldon-service wait --for=condition=complete job/db-dump-manual-<YYYYMMDDHHMM> --timeout=2h`.
  3. Set `image.tag` to this release and `holdWriters: false` in one
     change. The consumer applies the migrations, logs
     `Converted point sets for deliveries ...`, and starts consuming;
     forecasters start once the migrations are applied.
  4. Enable the `releaseLightCurves` CronJob for the environment. Every
     environment needs it, production included, or its point lists are
     never released.
- If the parity check fails, migration 0015 raises and the link table is
  left in place. Keep writers held and back out from the web pod, which
  runs the new image while writers are held:
  `kubectl -n seldon-service exec deploy/web -c web -- python manage.py migrate seldon 0013`,
  then `kubectl -n seldon-service exec deploy/web -c web -- python manage.py showmigrations seldon`
  should show 0014 and 0015 unapplied. Then set `image.tag` back to the
  previous release.
- After 0016 the previous release cannot run against the database. To roll
  back, hold writers, drop and recreate the database
  (`kubectl -n seldon-service exec -i deploy/seldon-db -- sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE seldon WITH (FORCE)" -c "CREATE DATABASE seldon OWNER \"$POSTGRES_USER\""'`,
  the one destructive step), restore the step 2 dump with the
  `restore.dumpPath` parameter as in the gitops
  `docs/cutover-from-workstation.md` step 5, set `image.tag` back to the
  previous release and clear the parameter before releasing the hold.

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
