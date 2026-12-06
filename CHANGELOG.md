# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). At release, rename `[Unreleased]`
to the new version and date, then tag the commit `v<version>`; the tag builds
and publishes the images (see `docs/guides/releasing.md`).

## [Unreleased]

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
