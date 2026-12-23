# Grounding: adding seldon-modular-model 1.1.0 beside the reference model

Gathered 2026-12-23 for a ce-brainstorm run. Quotes and pointers only.
Service repo paths are relative to the seldon-service root; the package
repository is `skai-institute/seldon` at tag `seldon-modular-model-v1.1.0`
(commit `fdeba53`); the gitops repository is `ncsa-caps-rse/seldon-k8s-gitops`.

## What runs today

- DEV runs `seldon-reference-model 2.1.0` (docs/handoffs/2026-12-23-dev-0.7.0.md:69).
- No `packages/seldon-modular-model/` exists in the service repo; `packages/` holds
  `seldon-model-contract` and `seldon-reference-model` only.
- STRATEGY.md:24-27: model developers "use SELDON Service to get forecasts from that
  version onto live alerts within days rather than months, to run it alongside the
  previous version for comparison".

## The release (package HANDOFF.md at the tag)

- Package name `seldon-modular-model`, version `1.1.0`, entry point `seldon-modular`,
  contract `1.1`, minimum service `0.4.0`.
- Serves the ModularSELDON checkpoint for `seldon_core` v1.3.0 (Hugging Face
  `jackobrien/seldon` rev `7740dee...`, MIT), shipped inside the package.
- Heads: `flux_forecast` (`flux_series`, ZP 27.5, default times first point to 60 d
  past last, 1-day steps, bands LSST ugrizy), `classification` (12 classes: CART,
  ILOT, KN, PISN, SLSN, SNII, SNIIb, SNIIn, SNIa, SNIax, SNIb/c, TDE), `redshift`
  (`scalar` value + uncertainty; uncertainty declared not calibrated).
- Validated range 8-256 points per head; `sparse_light_curve` below 8 detections,
  `truncated_light_curve` above 256 points (evenly spaced 256 kept).
- Build settings: `MODEL_PACKAGE=seldon-modular-model`, `SELDON_CORE_REF=v1.3.0`
  ("with the default v1.2.0 the wheel install fails"), torch `2.9.0+cpu`,
  lightning `2.5.2`.
- "`seldon_core` v1.3.0 is published from the public `skai-institute/seldon`
  repository at tag `v1.3.0`. The image currently installs it from the private TFM
  repository at the same tag name ... this assumes their `v1.3.0` tags agree."
- Memory at 1 thread, 400-day 256-point curves, all heads: 0.77 GiB loaded, 1.9 GiB
  peak at batch 1/8/32 (does not grow with batch); ~0.47 s per object.

## Reference model, for contrast

- Heads: `flux_forecast`, `classification`, `basis_parameters`
  (docs/guides/plugging-in-a-model.md:548-550).
- Memory ~0.95 GiB + 0.55 GiB per object in the batch; DEV batch 4, 4 GiB limit,
  2 CPUs (gitops apps/seldon-service/values.yaml:117-140).
- Sparse caveat below 32 points (packages/seldon-reference-model/src/seldon_reference_model/package.py:109-115,405-411).

## Side-by-side support that already exists

- Guide section 6 "Run it beside the previous version": "Each deployed version gets
  its own forecaster service ... Both forecasters read the same owed detections, each
  forecasts each detection at most once" (docs/guides/plugging-in-a-model.md, section 6).
- docker/docker-compose.dev.yaml:95-105: commented `forecaster-seldon-next` template.
- Heads must be enabled per release: `model_heads enable <package_name> <head>`;
  "A head covers detections that become owed at or after its `--from` time ...
  enabling later does not backfill the gap."
- `replay_alerts --seed-heads all` + `forecast_worker --until-idle` + `compare_replays`
  for pre-live checks on a recording.
- Object page overlays each deployment's forecasts; renders class probabilities
  as a table; any other kind (e.g. `scalar`) shows only "Product of kind <kind>."
  (app/seldon/web/static/web/object.js:199-211).

## Gap: the comparison pools deployments

- app/seldon/read/comparison.py:97-108: totals and histograms come from
  `ComparisonCount ... .values("band", "bin")` -- no deployment or head dimension.
- app/seldon/models.py:846-858: `ComparisonCount` fields are `forecast_night`, `band`,
  `bin`, `count`.
- Rows carry a deployment and head (comparison.js:78-86), but totals and histograms
  mix all deployments.

## Build and deploy

- app/Dockerfile:42-60: `ARG SELDON_CORE_REF=v1.2.0`; seldon_core installed from
  `github.com/skai-institute/Transient-Foundation-Model.git@${SELDON_CORE_REF}` with a
  BuildKit `gh_token` secret.
- .github/workflows/build-image.yml:41-45: image matrix has `service` and
  `forecaster-reference`; forecaster push gated on `vars.PUBLISH_FORECASTER_IMAGE`.
- gitops chart has one `forecaster:` block and one `deployment-forecaster.yaml`
  template (apps/seldon-service/values.yaml:117; templates/).
- gitops values-dev.yaml:36-42: "Two forecasters share the owed work ... Each replica
  requests 2 CPUs and 4 GiB; the second fits on worker-1 beside the database. A third
  does not fit on the current workers."
- deploy-contract.yaml:119-128: `SELDON_WORKER_PACKAGE`, `SELDON_TORCH_THREADS`,
  `OMP_NUM_THREADS` required for component `forecaster`.
