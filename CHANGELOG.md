# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). At release, rename `[Unreleased]`
to the new version and date, then tag the commit `v<version>`; the tag builds
and publishes the images (see `docs/guides/releasing.md`).

## [Unreleased]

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
