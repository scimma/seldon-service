---
title: "seldon-modular-model 1.1.0 Beside the Reference Model - Plan"
type: feat
date: 2026-12-23
topic: seldon-modular-model-side-by-side
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# seldon-modular-model 1.1.0 Beside the Reference Model - Plan

## Goal Capsule

- **Objective:** The SELDON team can tell from the service's own comparison page whether seldon-modular-model 1.1.0 forecasts live Rubin alerts more accurately than seldon-reference-model 2.1.0, while both run on DEV on the same alerts.
- **Product authority:** this Product Contract. The SELDON team's release hand-off (`packages/seldon-modular-model/HANDOFF.md` in `skai-institute/seldon` at tag `seldon-modular-model-v1.1.0`) is the authority on what the package declares, accepts, refuses and needs to build.
- **Means:** a second worker image and DEV forecaster for the new package, and a stored comparison that scores the two live flux deployments on their shared measurements (KTD1-KTD5).
- **Authority:** the Product Contract wins on behavior; Key Technical Decisions win on mechanism within it; units override neither.
- **Execution profile:** one pull request on `scimma/seldon-service` (U1-U6, plus this plan and its dossier as a `docs:` commit), then one GitLab MR on `ncsa-caps-rse/seldon-k8s-gitops` (U7). The operator rollout (U8) runs after both merge.
- **Stop conditions:** stop and report if the built image fails the package tests or conformance kit (R4); if `compare_replays` shows any change to the reference's outcomes (R6); or if the comparison API exceeds its 5-second budget on DEV-sized data (KTD4).
- **Who finishes:** Claude implements and opens the PR from the `bot` remote and the gitops MR; the maintainer merges both, cuts the release, and runs the cluster steps in U8 from copy-paste commands.
- **Open blockers:** none.

---

## Product Contract

### Summary

seldon-modular-model 1.1.0 is added as a second forecaster beside seldon-reference-model 2.1.0. It gets its own worker image and its own DEV deployment, and all three of its heads are enabled. The comparison page then scores the two live flux models against each other on the later measurements both forecast. It shows each model's residuals and head-to-head figures per band.

### Problem Frame

STRATEGY.md names this moment as the service's main purpose: a model team cuts a new SELDON release and wants it on live alerts within days, running beside the previous version for comparison. The SELDON team has now cut seldon-modular-model 1.1.0. It serves the ModularSELDON checkpoint for `seldon_core` v1.3.0, a different model from the SELDON 2.0 checkpoint behind the reference package. They want to know whether it forecasts better.

The service can already run several deployments on the same owed detections, and object pages overlay each deployment's forecasts. But judging by eye, object by object, does not settle which model is better. The forecast-versus-later-data comparison was built for that judgment, but its totals and histograms pool every deployment, so a second model would be mixed into one set of numbers.

### Key Decisions

- **Keep the reference running unchanged; add, don't replace.** The point is a comparison, which needs both models on the same alerts. Governs R6, R9. (session-settled: user-directed -- chosen over replacing the reference: the team wants to see how the new version performs against the existing one)
- **"Performs" means per-model flux accuracy on the comparison page.** Object pages, `compare_replays` and `alert_report` alone were judged not enough. Governs R10-R17. (session-settled: user-directed -- chosen over relying on object pages and operator reports: the pooled comparison cannot say which model is better)
- **Score models on the measurements both forecast.** Then a difference reflects the models, not coverage, enable dates or refusals. Governs R11. (session-settled: user-directed -- chosen over each model's own forecasts and over a switchable view: own-set numbers mix coverage differences into accuracy)
- **Add head-to-head figures to the split.** Paired figures separate two models with far fewer measurements than two histograms, which matters in the new model's first nights. Governs R13, R14. (session-settled: user-directed -- chosen over the split alone and over an operator-only report)
- **Compare the two live flux deployments, with no pair chooser.** Only two flux models exist after this work; a chooser can follow when a third arrives, since the comparison API is marked unstable. Governs R11. (session-settled: user-directed -- chosen over a reader-selectable pair: controls, API parameters and any-pair figures for a third model that does not exist)
- **"Closer" means the smaller absolute flux error, not the smaller residual.** A residual divides by the model's own uncertainty, so a model with wider error bars would win on residual without being more accurate. Governs R13. (session-settled: user-approved -- chosen over comparing normalized residuals: residuals reward wide uncertainties; shown in the synthesis and confirmed)
- **Enable all three heads on live alerts.** A head left off cannot be filled in later for nights it missed, so the record is kept even though only flux is compared now. Governs R7. (session-settled: user-directed -- chosen over flux only and over flux plus classification)
- **Backdate the first enable over a bounded recent window.** A head's first revision may start in the past, so the head-to-head figures have shared measurements from the first day. Governs R8. (session-settled: user-approved -- chosen over starting clean at the enable time: an empty comparison for the first nights; proposed with its backlog cost and confirmed)
- **Size the DEV forecaster to fit beside the reference.** One replica at 1 CPU fits the current workers, so the reference keeps its two replicas and its burst-draining rate. Governs R9.

### Requirements

**Packaging and image**

- R1. The service repository carries seldon-modular-model at exactly tag `seldon-modular-model-v1.1.0` of `skai-institute/seldon`, unmodified, as a model package beside `seldon-reference-model`.
- R2. A worker image for seldon-modular-model builds with the settings the release hand-off names (`seldon_core` v1.3.0, torch `2.9.0+cpu`, lightning `2.5.2`), and the reference worker image still builds and behaves as before.
- R3. Release CI builds and publishes the seldon-modular-model worker image alongside the service and reference forecaster images, under the same publishing switch.
- R4. The package's own tests and the contract 1.1 conformance kit pass against the installed wheel in the built image.
- R5. A local developer can run both forecasters side by side through the compose files, following the existing commented second-forecaster pattern.

**Running beside the reference**

- R6. Before any head is enabled on live alerts, a recorded window is replayed with both models and `compare_replays` shows the reference's outcomes unchanged with the new model beside it, per section 6 of `docs/guides/plugging-in-a-model.md`.
- R7. All three declared heads of seldon-modular-model (`flux_forecast`, `classification`, `redshift`) are enabled on live alerts, `flux_forecast` with the package's default inputs.
- R8. The first enable of each head is backdated over a bounded recent window, sized so the backlog drains in hours rather than days; detections that can no longer be forecast are left without an outcome from this model rather than failing the run.
- R9. DEV runs one seldon-modular-model forecaster replica sized to fit the current workers, without lowering the reference forecaster's replicas or resources.
- R10. Coverage, latency, object reports and `/healthz` show the new deployment and each of its heads separately from the reference, as they already do for any deployment.

**Per-model comparison**

- R11. The comparison scores the flux heads of the two live deployments on the shared set: the later measurements for which the comparison's existing pairing rules choose, for each of the two, a forecast made from the same detection. A measurement whose two chosen forecasts come from different detections, or that only one of the two forecast, is outside the shared set.
- R12. For each of the two, the comparison shows its shared-set count, its residual histogram per band, and summary figures per band. It also shows how many measurements each scored outside the shared set.
- R13. For each band, the comparison shows how often the newer deployment's forecast was closer to the observed flux than the other's, and the median difference in absolute flux error between them.
- R14. Head-to-head figures state how many shared measurements they rest on. With few measurements, a reader can see that the figures are thin, and a band with no shared measurements says so rather than showing empty charts.
- R15. The night-range selection applies to the per-model and head-to-head figures exactly as it does today, and the JSON API carries the same figures as the page.
- R16. When only one flux deployment is live, the comparison shows that deployment's histograms, totals and measurements as it does today, with a note that head-to-head figures need a second flux deployment.
- R17. The per-model figures replace the pooled histograms and total; the measurement table stays, limited to the two compared deployments.

### Acceptance Examples

- AE1. **Covers R11, R12.** **Given** the new model refused the detection the reference's chosen forecast was made from, so the new model's chosen forecast for a later measurement comes from an earlier detection, **when** the comparison is read, **then** that measurement is outside the shared set: it counts in each model's outside-shared figure and in neither model's shared histograms or head-to-head figures.
- AE2. **Covers R13.** **Given** a shared measurement where the reference's forecast is 4 nJy off with a 4 nJy uncertainty (residual 1.0) and the new model's is 3 nJy off with a 1 nJy uncertainty (residual 3.0), **when** the comparison is read, **then** the new model counts as closer (3 nJy against 4 nJy), and each residual still appears in its own model's histogram.
- AE3. **Covers R16.** **Given** a deployment where only seldon-reference-model is live, such as PROD after this release, **when** the comparison is read, **then** it shows the reference's histograms, totals and measurements as before, and says head-to-head figures need a second flux deployment.
- AE4. **Covers R8.** **Given** a detection in the backdate window whose object has left the forecasting window and whose light curve was released, **when** the new forecaster works through its backlog, **then** that detection gets no outcome from the new model and the backlog continues.
- AE5. **Covers R14.** **Given** the new model has been live one night and shares 40 measurements in band `u` with the reference, **when** the comparison is read, **then** the `u` head-to-head figures say they rest on 40 measurements.

### Success Criteria

- Within a week of the new model going live on DEV, a member of the SELDON team can read from the comparison page, per band, which model's flux forecasts were closer to later data, and on how many measurements that rests.
- The reference model's outcomes, coverage and latency on DEV are unchanged by the new forecaster's presence.

### Scope Boundaries

**Deferred for later**

- A display of redshift on object pages; until then it shows as "Product of kind scalar".
- Any comparison of classification or redshift between models.
- Automatic thresholds or a verdict that declares a winner.
- Choosing which pair of deployments to compare, and what the comparison does with more than two live flux deployments; until a third flux model arrives there are only two.
- Deploying either model change to PROD.

**Outside this work**

- Retiring or reconfiguring the reference model.
- Changing the new package's code, checkpoint or declared behavior; issues go back to the SELDON team as a new release.

### Dependencies / Assumptions

- The DEV deployment needs a chart change in `ncsa-caps-rse/seldon-k8s-gitops`, which today runs a single forecaster named `forecaster-reference`. It lands as a separate GitLab MR after the seldon-service release; the maintainer merges it.
- Current DEV worker requests leave about 1.3-1.4 CPUs and 9 GiB free on each worker (read 2026-12-23). The release hand-off measures 1.9 GiB peak and about 0.47 s per object at one thread.
- The image installs `seldon_core` v1.3.0 from the private Transient-Foundation-Model repository, as the reference image does with v1.2.0. The package was tested against the public `skai-institute/seldon` v1.3.0; the two tags hold the same library code (checked 2026-12-23: identical git trees for `seldon_core/` and identical `pyproject.toml`).
- `/api/v0` responses are marked `"api_status": "unstable"`, so the comparison response may change shape without a compatibility layer.
- Both models' default flux grids are daily from the first point to 60 days past the last in LSST `ugrizy`, and the comparison scores only LSST bands, so both are scored on the same bands.

### Sources / Research

- `docs/grounding/seldon-modular-model-1-1.md` -- grounding dossier with pointers into all three repositories.
- `docs/guides/plugging-in-a-model.md` section 6 -- the operator path from tag to live alerts, including replay, `compare_replays`, head enablement and running beside a previous version.
- `app/seldon/read/comparison.py`, `app/seldon/comparison/compute.py` -- how the stored comparison pairs measurements with forecasts and why its totals pool deployments.
- `app/Dockerfile`, `.github/workflows/build-image.yml`, `docker/docker-compose.dev.yaml` -- the worker build, image matrix and the commented second forecaster.
- `docs/plans/2026-12-16-0719-feat-model-contract-1-1-plan.md` -- contract 1.1, which this package adopts.
- `docs/solutions/ml-runtime/seldon-cpu-viability.md` -- thread pinning and memory for forecasters under a CPU quota.
- `docs/solutions/broker-intake/estimating-a-stored-comparison-rebuild.md` -- rebuild cost (about forecasts / 500 minutes on DEV) and why the refresh cap must not be raised to hurry it.
- `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md` -- the 5-second request budget counts Python time; bound per-request work by stored or SQL-side results.
- `docs/solutions/broker-intake/consumer-housekeeping-for-derived-data-must-not-stop-intake.md` -- any new refresh step logs and reschedules on database errors and never stops intake.
- `docs/solutions/integration-issues/hold-writers-switch-over-window-on-dev.md` -- every database writer, the new forecaster included, must stop under `holdWriters`.

**Product Contract preservation:** meaning unchanged. The six Deferred-to-Planning questions are resolved by KTD3, KTD4, KTD6 and KTD7 and removed; the `seldon_core` assumption is now a verified fact.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **The compared deployments are the live deployments that declare a flux head, and that set is stored with the comparison's state.** A deployment counts from registration (before any head is enabled), so the new forecaster's first start, not its later enable, changes the set. When the stored set differs from the current one, the refresh clears and rebuilds exactly as a rules-version change does today. Rows are written only for compared deployments, so retired versions leave the page; with one compared deployment this is R16. With more than two, the two most recently registered are compared and the refresh logs a warning (the fuller behavior is deferred in Scope Boundaries). Governs R11, R16, R17.
- KTD2. **A rules-version bump to 2 carries the change.** Shared-set membership and per-deployment counts are new derived data, so every stored row must be recomputed; the existing rebuild path does that and the page already reports "still being built" meanwhile. Governs R11, R12.
- KTD3. **"Newer" is the later-registered of the two compared deployments; equal absolute errors are ties.** Registration order is stable, needs no new field, and matches how a release arrives. Ties count in neither model's wins and are reported. Governs R13.
- KTD4. **Head-to-head figures come from one stored pair record per shared measurement, aggregated in SQL when read.** Each pair holds the night, band, object and both absolute errors. Win, loss and tie counts and the exact median difference (`percentile_cont`) are computed per band in the database, so Python work per request does not grow with the night range. A verification step measures it against the 5-second budget at DEV volume before release (a stop condition in the Goal Capsule). Governs R13, R14, R15.
- KTD5. **Per-model histograms reuse the per-night counts, keyed additionally by deployment and shared-set membership.** The read sums them as today. With two compared deployments the histograms use shared counts; with one, all of that deployment's counts. Governs R12, R16, R17.
- KTD6. **R12's summary figures per band are count, share within one sigma, and median residual read from the histogram bins.** All three come from the stored counts (the bin edges fall on plus and minus one sigma), so they cost nothing extra per request. Governs R12.
- KTD7. **The backdate window is chosen at enable time: the largest whole number of days, at most 7, whose owed detections drain in at most 6 hours at the measured rate.** The rate comes from the replay drain (U8), not the hand-off's figure, because the hand-off machine is unstated. Governs R8.
- KTD8. **Model-package tests run under pytest, installed in the worker image only, and `worker-test` runs in a one-off container per forecaster.** The modular package's tests are pytest tests; pytest also runs the reference package's unittest tests. A one-off container avoids starting the stack (no `slim_dev up`). Governs R4.
- KTD9. **The DEV forecaster for the new model is a second chart template with its own values block, 1 CPU, `SELDON_TORCH_THREADS=1`, batch 8, and a 3 GiB request and limit.** The hand-off measures 1.9 GiB peak independent of batch size; 3 GiB leaves headroom and fits the free capacity read on 2026-12-23. It is governed by `holdWriters` like the other writers. Governs R9.

### High-Level Technical Design

How the stored comparison is built and read after this change:

```mermaid
flowchart TB
  P[Flux products of compared deployments] --> C[Per-object compute: pair each measurement with each deployment's chosen forecast]
  C --> S{Both chosen forecasts from the same detection?}
  S -->|yes| R1[Rows marked shared, plus one pair record]
  S -->|no| R2[Rows marked outside the shared set]
  R1 --> K[Per-night counts by deployment, band, bin, shared]
  R2 --> K
  K --> H[Read: per-model histograms and summary figures]
  R1 --> Q[Read: SQL aggregates per band for wins, ties, median difference]
  H --> A[JSON API and comparison page]
  Q --> A
  ST[Stored compared-deployment set and rules version] -->|differs from current| RB[Clear and rebuild]
```

The release and rollout order, so the comparison rebuilds once and the reference is proven unchanged before anything goes live:

```mermaid
flowchart TB
  M1[Service PR merged, release cut, both forecaster images published] --> M2[Gitops MR merged: image tag bump plus new forecaster]
  M2 --> D1[Consumer migrates and starts the rebuild; new forecaster registers, changing the compared set once]
  D1 --> V1[Replay a recording with both models; compare_replays shows the reference unchanged; measure drain rate]
  V1 --> V2[Silence the stalled-outcome alert for the new package]
  V2 --> E[Enable three heads backdated per KTD7]
  E --> W[Backlog drains; remove the silence]
```

### Assumptions

- The rebuild after this release takes hours on DEV (at about forecasts / 500 minutes); the page says it is still being built until it finishes.
- The new model's product-latency figures for the enable night include the backlog's days-old detections. This is recorded, not corrected (see Scope Boundaries (planning additions), Considered and not built).

### Scope Boundaries (planning additions)

**Considered and not built**

- Correcting latency figures for backdated work: the distortion is limited to the enable night and is explained in the rollout notes; build it only if a later model rollout needs clean first-night latency.
- Changing lease order so live detections jump the backlog: the backlog is bounded to about six hours by KTD7; revisit if a backdate ever needs to exceed that.
- Counting distinct objects behind head-to-head figures: raised in review as useful; not requested, and R14's measurement count meets the requirement.

### Deferred to Follow-Up Work

- Update the #62 one-year storage projection for a second three-head deployment, after a week of DEV data.

---

## Implementation Units

### U1. Vendor the package and add its image checks

- **Goal:** the repository carries the new package unmodified and a built worker image proves it loads, declares its heads, and passes its own tests.
- **Requirements:** R1, R2, R4.
- **Dependencies:** none.
- **Files:**
  - Create: `packages/seldon-modular-model/` (the tag's directory, byte for byte).
  - Modify: `app/Dockerfile` (install pytest in the worker stage only), `app/seldon/tests/test_packaging.py` (a modular-package test class beside the reference one).
  - Test: `app/seldon/tests/test_packaging.py`.
- **Approach:**
  1. Copy `packages/seldon-modular-model/` from `skai-institute/seldon` at `seldon-modular-model-v1.1.0` (commit `fdeba53`) and name that commit in the PR description.
  2. Add pytest at an exact version to the worker stage, never to `requirements.txt` (KTD8).
  3. Add a test class that skips unless the modular package is installed, checking distribution `seldon-modular-model` 1.1.0, entry point `seldon-modular`, contract 1.1, heads `flux_forecast`, `classification`, `redshift`, and that `SELDON_TORCH_THREADS` is honored.
- **Patterns to follow:** `ReferencePackageImageTests` in `app/seldon/tests/test_packaging.py`.
- **Test scenarios:**
  - In the modular image, the class finds exactly one model package, named `seldon-modular-model` at 1.1.0, declaring the three heads.
  - In the reference image, the modular class skips and the reference class still passes.
  - With `SELDON_TORCH_THREADS=1`, the loaded model's torch thread count is 1.
- **Verification:** both worker images build; in each, the packaging tests pass, `python -m pytest` over `/opt/seldon/model/tests` passes, and the conformance kit passes for that image's package.
- **Execution note:** mostly packaging; prove it with image builds and the in-image test run rather than unit coverage.

### U2. Build, publish and run the second forecaster

- **Goal:** release CI publishes the modular forecaster image, and developers can build, test and run it beside the reference.
- **Requirements:** R2, R3, R4, R5.
- **Dependencies:** U1.
- **Files:**
  - Modify: `.github/workflows/build-image.yml` (matrix entry `forecaster-modular` with `MODEL_PACKAGE=seldon-modular-model` and `SELDON_CORE_REF=v1.3.0` build args; existing entries unchanged), `docker/docker-compose.dev.yaml` (replace the commented `forecaster-seldon-next` template with a real `forecaster-seldon-modular` service in its own profile or opt-in, setting both build args and `SELDON_WORKER_PACKAGE=seldon-modular`), `docker/docker-compose.yml` if the base service list needs it, `run/seldonctl` (`worker-test` takes a forecaster name and runs in a one-off container per KTD8; log list includes the new forecaster).
  - Test: none beyond U1's in-image checks.
- **Approach:** keep the publish gate shared (`vars.PUBLISH_FORECASTER_IMAGE`); the matrix must still pass build args explicitly for the new entry only, since the reference relies on Dockerfile defaults.
- **Patterns to follow:** the `forecaster-reference` matrix entry and the `forecaster-seldon-reference` compose service.
- **Test expectation:** none -- build and compose configuration; proven by U1's verification run through `run/seldonctl worker-test` for each forecaster.
- **Verification:** `run/seldonctl slim_dev worker-test modular` and `... worker-test reference` both pass in one-off containers; a CI run on the branch builds all three images.

### U3. Store the per-model shared-set comparison

- **Goal:** the stored comparison records, for the compared deployments, which rows are in the shared set, one pair record per shared measurement, and per-deployment counts, rebuilt whenever rules or the compared set change.
- **Requirements:** R11, R12, R13, R16; AE1, AE2, AE3.
- **Dependencies:** none.
- **Files:**
  - Modify: `app/seldon/comparison/compute.py` (rules text, `RULES_VERSION = 2`, shared-set marking, pair records, absolute errors), `app/seldon/comparison/refresh.py` (compared-set resolution and rebuild trigger per KTD1, count and pair writes), `app/seldon/models.py` (shared flag and absolute error on rows, deployment and shared keys on counts, the pair model, compared set on state).
  - Create: `app/seldon/migrations/0017_comparison_per_deployment.py`.
  - Test: `app/seldon/tests/test_comparison_compute.py`, `app/seldon/tests/test_comparison_refresh.py`.
- **Approach:**
  1. Resolve the compared set from live deployments whose stored declaration has a flux-series head (KTD1); order by registration so "newer" is the later one (KTD3).
  2. In compute, after the existing per-head pairing, mark a measurement shared when both compared deployments' chosen forecasts share a `forecast_dia_source_id`, and emit one pair record with both absolute flux errors (R11, KTD4).
  3. Extend counts with deployment and shared keys (KTD5) and the state with the compared set; a mismatch takes the existing clear-and-rebuild path (KTD1, KTD2).
  4. New writes follow the refresh's existing per-object transaction and error handling, so a database error logs, reschedules, and never stops intake.
- **Patterns to follow:** `_current_state` and `_replace_rows`/`_add_counts` in `refresh.py`; `test_each_deployment_is_compared_separately` in `test_read_comparison.py` for two deployments forecasting the same detection.
- **Test scenarios:**
  - Two deployments forecast the same detection and a later measurement follows: both rows are shared and one pair record holds both absolute errors.
  - Covers AE1. The new model refused the latest detection and its chosen forecast is from an earlier one: both rows are outside the shared set and no pair record is written.
  - Only the reference forecast an object: its rows are outside the shared set.
  - Covers AE2. Reference 4 nJy off with 4 nJy uncertainty, new model 3 nJy off with 1 nJy: the pair records the new model closer; residuals 1.0 and 3.0 land in their own deployments' bins.
  - Equal absolute errors are recorded as a tie.
  - A retired deployment's forecasts produce no rows.
  - Covers AE3. With one compared deployment, all its rows count toward its histograms and no pair records exist.
  - Three live flux deployments: the two most recently registered are compared and a warning is logged.
  - Retiring a compared deployment, or a new flux deployment registering, clears the stored comparison and starts a rebuild; an unchanged set does not.
  - A rules version of 1 in stored state triggers a rebuild under version 2.
  - A database error while writing pairs leaves the object pending and the refresh returns normally.
- **Verification:** compute and refresh tests pass; the migration applies forward on a copy of the schema with no data loss outside the derived comparison tables.

### U4. Read, API and page for per-model and head-to-head figures

- **Goal:** the comparison API and page show each model's shared-set histograms and summary figures, the outside-shared counts, and per-band head-to-head figures, with the one-model and empty-band states.
- **Requirements:** R12, R13, R14, R15, R16, R17; AE3, AE5.
- **Dependencies:** U3.
- **Files:**
  - Modify: `app/seldon/read/comparison.py` (definition text, per-model histograms, summary figures per KTD6, head-to-head SQL aggregates per KTD4, measurement rows limited to compared deployments), `app/seldon/api/views.py` (response fields; night range unchanged), `app/seldon/web/static/web/comparison.js`, `app/seldon/web/templates/web/comparison.html`.
  - Test: `app/seldon/tests/test_read_comparison.py`, `app/seldon/tests/test_api.py`, `app/seldon/tests/test_web.py`.
- **Approach:** per-model figures replace the pooled histograms and total (R17). Head-to-head aggregates run as one grouped SQL query per request, filtered by night range, returning per band the newer model's wins, the older model's wins, ties, shared count and median difference. The median difference is the median over shared pairs of the newer model's absolute error minus the older model's, in the response's flux unit, so a negative value means the newer model was closer; the page says so beside the figure, naming both deployments. The page leads with one head-to-head table, a row per band. Below it, each band gets one row holding the two models' histograms side by side (stacked on narrow screens), older then newer, on a shared y-axis range, each titled with band and `deployment_label`, with that model's summary figures and outside-shared count beside its chart. Each head-to-head row states its shared count (R14), and a band with none says so; with one compared deployment the page shows the one-model note instead (R16).
- **Patterns to follow:** `stored_comparison` and `_histogram` in `read/comparison.py`; the histogram rendering in `comparison.js`.
- **Test scenarios:**
  - Two compared deployments with shared and unshared rows in the range: each model's histogram counts only shared rows, and each outside-shared count matches.
  - Head-to-head for a band with 3 newer wins, 1 older win and 1 tie returns those counts, a shared count of 5, and the exact median difference, negative because the newer model's errors are smaller.
  - Covers AE5. One night with 40 shared measurements in `u`: the `u` head-to-head figures report 40.
  - A band with no shared measurements reports zero shared and no figures, and the page says so.
  - Covers AE3. One compared deployment: histograms, totals and rows for it alone, no head-to-head block, and the note that a second flux deployment is needed.
  - The night range narrows per-model and head-to-head figures alike.
  - The measurement table holds rows of the two compared deployments only, ordered by absolute residual as before.
  - While the comparison is rebuilding, the API returns `building: true` with no figures, as today.
  - API test: the response carries the per-model and head-to-head fields and `"api_status": "unstable"`.
- **Verification:** read, API and web tests pass; a timing check on a database seeded to DEV-like volume (30 nights, both models) keeps the comparison request under the 5-second budget.

### U5. Documentation and changelog

- **Goal:** operators and model teams can follow the new two-forecaster path and read the new comparison correctly.
- **Requirements:** R6, R7, R8, R10, R16.
- **Dependencies:** U2, U4.
- **Files:**
  - Modify: `CHANGELOG.md` (`[Unreleased]` Added and Changed entries), `README.md` (the second forecaster and `worker-test` usage), `docs/guides/releasing.md` (the third image), `docs/guides/plugging-in-a-model.md` sections 6 and 7 (a real second forecaster, backdating and its alert side effect, the comparison's per-model reading).
- **Approach:** bind to the existing guide sections rather than rewriting them; state only this change's deltas.
- **Test expectation:** none -- documentation.
- **Verification:** every command named in the docs exists with the flags shown.

### U6. Commit this plan and its dossier

- **Goal:** the plan and its grounding dossier ship in the same PR as the code.
- **Requirements:** none (repository convention for compound-engineering artifacts).
- **Dependencies:** U1-U5.
- **Files:** `docs/plans/2026-12-23-0830-feat-seldon-modular-model-side-by-side-plan.md`, `docs/grounding/seldon-modular-model-1-1.md`, `CONCEPTS.md` (the Shared set entry).
- **Approach:** one `docs:` commit, paths in both files repo-relative.
- **Test expectation:** none -- documentation.
- **Verification:** the files contain no machine-local absolute paths or personal data.

### U7. Gitops: the second forecaster on DEV

- **Goal:** DEV runs one seldon-modular-model forecaster beside the two reference replicas.
- **Requirements:** R9.
- **Dependencies:** the seldon-service release from U1-U6 merged, cut, and its `forecaster-modular` image published (deployment wait: the pod would sit in ImagePullBackOff otherwise).
- **Target repo:** `ncsa-caps-rse/seldon-k8s-gitops`.
- **Files:**
  - Create: `apps/seldon-service/templates/deployment-forecaster-modular.yaml`.
  - Modify: `apps/seldon-service/values.yaml` (a `forecasterModular:` block, disabled by default, sized per KTD9), `apps/seldon-service/values-dev.yaml` (enable it, the release tag bump), `ci/check_env_contract.py` (add the new container to the known components), `docs/releasing.md` (the second forecaster in the verify steps).
- **Approach:** mirror `deployment-forecaster.yaml`, including `writerReplicas` so `holdWriters` stops it, `maxSurge: 0`, and CPU, thread and OMP values from one setting. Nothing under `argocd-apps/` changes.
- **Patterns to follow:** `templates/deployment-forecaster.yaml` and its values block.
- **Test scenarios:**
  - The env-contract job checks the new container and passes with values plus values-dev.
  - `helm template` with `holdWriters: true` renders the new forecaster at zero replicas.
  - `helm template` with the block disabled renders no new Deployment.
- **Verification:** the MR pipeline (env-contract and alert-rules) is green; `helm template` output shows one `forecaster-modular` Deployment requesting 1 CPU and 3 GiB.

### U8. Rollout on DEV (operator steps)

- **Goal:** the new model's heads go live only after the reference is proven unchanged, with the backlog bounded and its alert silenced.
- **Requirements:** R6, R7, R8, R10; AE4.
- **Dependencies:** U7 merged and synced by ArgoCD.
- **Files:** none (cluster operations; written as copy-paste steps in `docs/guides/plugging-in-a-model.md` by U5 and handed to the maintainer).
- **Approach:**
  1. Confirm both DEV forecasters are up and the new deployment registered (`model_heads list`).
  2. On the workstation compose stack (database plus one-off `run --rm` containers, per guide section 6), replay a recent recording into a reference-alone database and drain it before the modular forecaster first starts against that database; then replay into a second database with both models seeded and drain both. Run both forecasters at 1 CPU with `SELDON_TORCH_THREADS=1`, so the new model's drain rate matches the DEV pod. Run `compare_replays`; stop if any reference outcome differs (R6). Record the new model's drain rate for KTD7.
  3. Count owed detections per day for the last 7 days and pick the window per KTD7.
  4. Silence the stalled-outcome alert for `package=seldon-modular-model` in Alertmanager for the expected drain time.
  5. Enable `flux_forecast`, `classification` and `redshift` with the same backdated `--from` (R7, R8).
  6. Watch the backlog drain with read-only `kubectl`, then remove the silence.
- **Test expectation:** none -- operations; verified by its outcomes.
- **Verification:** `alert_report coverage` shows all three heads for the new deployment separately from the reference (R10); the comparison page, once rebuilt, shows both models and head-to-head figures.

---

## Verification Contract

| Check | Command or evidence | Applies to |
|---|---|---|
| Service suite | `docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml --env-file env/.env.default --env-file env/.env.dev --profile slim_dev run --rm app bash -c 'python manage.py test seldon.tests -v 2'` with only the database running | U3, U4 |
| Worker images | `run/seldonctl slim_dev worker-test reference` and `run/seldonctl slim_dev worker-test modular` | U1, U2 |
| Formatting | `black --check app packages/seldon-model-contract` (the vendored package is not reformatted) | U1-U4 |
| Request budget | the U4 timing check at DEV-like volume | U4 |
| CI | the PR's build-image run builds all three images; the gitops MR pipeline is green | U2, U7 |
| Reference unchanged | `compare_replays --json` lists no difference for any seldon-reference-model 2.1.0 outcome; its non-zero exit is expected, because the new model's outcomes exist only in the two-model database | U8 |

A PR or MR with no checks reported counts as red.

---

## Definition of Done

- U1-U6 are in one PR on `scimma/seldon-service` from the `bot` remote, every Verification Contract row for them passes, and the merge is pending with the maintainer.
- U7 is an MR on `ncsa-caps-rse/seldon-k8s-gitops` with a green pipeline, opened only after the release image is published.
- U8's steps are written in the guide and handed to the maintainer as copy-paste commands; Claude runs no cluster-changing command.
- The vendored package is byte-identical to the tag.
- No abandoned-attempt code, debug output, or unused migration remains in the diff.
