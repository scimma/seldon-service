---
title: DEV Cluster Deployment and Team Web View - Plan
type: feat
date: 2026-12-01
topic: dev-cluster-deployment
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# DEV Cluster Deployment and Team Web View - Plan

## Goal Capsule

- **Objective:** Forecasting runs every night on a DEV Kubernetes cluster on Jetstream2 without anyone tending it, the team hears about it when it stops, and the SELDON and SkAI TEMPI team can see in a web browser how the model is performing.
- **Product authority:**
  - `STRATEGY.md`: the Serving and operations track ("running it reliably on CPU, capacity, and uptime") and, for the read API and web pages only, the Distribution track's rule that every interface is a view of one forecast output.
  - The SCiMMA Crossmatch GitOps repository (`ncsa-caps-rse/crossmatch-service-k8s-gitops`) as the pattern to follow, with the deltas recorded under Key Decisions.
  - Not active scope: PROD, Hopskotch publication, and the stable REST and MCP interfaces of the Distribution track (see How This Work Fits Together).
- **Means:** a Helm chart and ArgoCD Applications in `ncsa-caps-rse/seldon-k8s-gitops` modeled on Crossmatch (KTD1), images published by CI from `scimma/seldon-service` (KTD2), and a read API with browser-rendered pages inside the existing service (KTD5, KTD6).
- **Open blockers:** none for planning. Publishing the first forecaster image waits on the SkAI team's agreement (see Dependencies / Assumptions); the operator prerequisites under Dependencies / Assumptions gate the GitLab merge requests.
- **Execution profile:** Deep. Ships as two pull requests on `scimma/seldon-service` and two merge requests on `ncsa-caps-rse/seldon-k8s-gitops`, grouped under Implementation Units. Cluster changes and the cutover are operator steps run from the runbooks the plan writes.
- **Stop conditions:** stop and ask before changing any Product Contract requirement, before any step that writes to the workstation database or deletes DEV data, before changing anything under `argocd-apps/` beyond the files this plan creates, and if the SkAI team declines public forecaster images.
- **Who finishes:** an implementing agent builds each PR and MR and opens it per the project CLAUDE.md (GitHub) and the GitLab machine-account rules; the maintainer reviews and merges each one, applies `argocd-apps/` by hand, and runs the bootstrap and cutover runbooks.
- **Product Contract preservation:** unchanged, except that the Deferred to Planning questions answered by KTD3, KTD7, KTD8, KTD9 and KTD10 were removed in place.

---

## Product Contract

### Summary

The service moves from one workstation to a DEV k3s cluster on Jetstream2, deployed from a new GitLab GitOps repository laid out like Crossmatch's. It gains a public read-only JSON API and four anonymous web pages built on it, so the team can judge the model's forecasts. Monitoring emails the team when the service stalls, the database is backed up nightly, and the workstation's history moves to DEV once at cutover.

### Problem Frame

Since the November 16 cutover to the model integration contract, the service has run only on one workstation, under one operator's eye. On November 20 its database filled the disk and shut down; intake and forecasting stopped and nobody noticed for 11 days. Even while it ran, the forecasts lived in a database only that operator could query.

The people who need to judge the model are not that operator. Jack O'Brien and the SkAI TEMPI team build SELDON and decide what the next release changes, and they cannot see how the current release is doing on live Rubin alerts. The service's only HTTP endpoint today is `/healthz`.

### Actors

- A1. Team member: anyone who looks at forecasts to judge model performance, including the maintainer (also A2), Jack O'Brien, and other SkAI TEMPI members.
- A2. Operator: the maintainer, who provisions the cluster, merges GitOps changes, seals secrets, and receives failure email.
- A3. SkAI team: owners of `seldon_core` and the checkpoint, whose agreement governs publishing the forecaster image.
- A4. Anonymous visitor: anyone on the internet who finds the DEV pages or API.
- A5. Alert brokers: Fink, Lasair, and Babamul, whose streams the consumer reads.

### Key Decisions

- **This plan owns the DEV deployment and a team web view; the rest of Distribution is deferred.** The deployment is the prerequisite for every view, and one view gives the team something on day one. (session-settled: user-directed - chosen over a deployment-only scope and over building all of web, REST, and MCP now: the team needs to see model performance as soon as DEV runs, and the web view is the first need.) Governs R9-R15.
- **The web pages are clients of a read-only JSON API built now.** REST and MCP later become a stabilized version of that API and a wrapper around it, so all three stay views of one output. (session-settled: user-directed - chosen over pages rendered directly by the service with an internal read layer: one API now avoids a second source of truth when REST and MCP arrive.) Governs R9, R10.
- **The web pages and the API are anonymous.** (session-settled: user-directed - chosen over gating the team view behind CILogon: public viewing is acceptable on DEV for now; CILogon for team views and authorization arrive later.) Governs R15.
- **CILogon is used only where Crossmatch uses it: the gate in front of operator dashboards.** (session-settled: user-directed - chosen over Grafana's built-in login and over port-forward-only access: match the Crossmatch deployment exactly.) Governs R18.
- **Both images are public, as in Crossmatch.** (session-settled: user-directed - chosen over a private forecaster image with a pull secret: keep the Crossmatch pattern, subject to the SkAI team's agreement to publish `seldon_core` and the checkpoint in image form.) Governs R6.
- **The workstation's history moves to DEV once, and the workstation stops taking alerts.** (session-settled: user-approved - chosen over DEV starting empty and over running both stacks: the accuracy page needs history, and two stacks on the same broker identities would split alerts.) Governs R20, R21.
- **Monitoring and alert email follow Crossmatch, with mail delivered through AWS SES.** Crossmatch's own SES email delivery is in progress; SELDON follows the same design, and whichever lands first sets it. (session-settled: user-approved - chosen over a summary page people must check and over deferring monitoring to PROD: the November 20 crash went unnoticed for 11 days.) Governs R17.
- **Backups follow Crossmatch: nightly encrypted dump to OSN with a scheduled restore test.** (session-settled: user-approved - chosen over dumps without a restore test and over no DEV backups: DEV will hold the only copy of the carried-over history.) Governs R19.

### Requirements

**Running on DEV**

- R1. The intake consumer, the reference forecaster, the web and API process, and the database run continuously on a DEV k3s cluster on Jetstream2, and forecasts are produced on every night Rubin sends alerts without an operator acting.
- R2. The consumer reads the same broker streams it reads today (Fink, Lasair, Babamul) under consumer identities that belong to DEV.
- R3. The cluster's resources fit the forecaster's needs as the service documents them (about 2 GB of memory per forecaster process, torch threads equal to its CPU limit; `README.md`).

**GitOps repository**

- R4. Everything ArgoCD deploys to DEV is declared in `ncsa-caps-rse/seldon-k8s-gitops`, following the Crossmatch repository's layout and conventions: first-party Helm charts with shared and DEV values and a place for PROD values, per-application ArgoCD Applications applied by hand, pinned upstream charts for cluster infrastructure, and DEV tracking `main`.
- R5. Secrets are committed only as SealedSecrets sealed locally, never as plaintext in git or CI, with a secret inventory that lists names and keys only, as in Crossmatch's `docs/kubeseal-workflow.md` and `docs/secret-inventory.md`.
- R6. The service and forecaster images are built by CI from `scimma/seldon-service` on release tags and published as public images in the GitOps project's GitLab registry; DEV pins an image tag in its values, changed by a reviewed commit.
- R7. The forecaster image build reaches the private `skai-institute/Transient-Foundation-Model` repository without the credential appearing in the image, its layers, or build logs.
- R8. The repository carries a DEV bootstrap runbook that takes an operator from provisioned Jetstream2 VMs to a running service, modeled on Crossmatch's `docs/dev-bootstrap-steps.md`, plus a release runbook for moving DEV to a new image.

**Read API and web pages**

- R9. The service offers a read-only JSON API covering objects, their photometry and forecasts, forecast-versus-later-data comparisons, and nightly activity. On DEV it is labeled unstable; the stable REST contract belongs to the Distribution track.
- R10. Every page is a client of the API: each number or plot on a page can be obtained from the API.
- R11. An object list shows recently forecast objects, is searchable by `diaObjectId`, and links to each object's page.
- R12. An object page shows the object's observed light curve per band with each forecast's flux and uncertainty overlaid, its class probabilities, and any refusal or caveat, each labeled with the model deployment and version that produced it.
- R13. A forecast-versus-later-data page shows, for objects that gained photometry after a forecast, how far each later observation fell from the forecast in the same band, measured in units of the forecast's uncertainty.
- R14. A nightly summary page shows, per night, alerts taken in per broker, detections forecast, refused, and still owed, and the time from alert arrival to forecast.
- R15. Pages and API are reachable by anyone over HTTPS at a public DEV hostname without signing in, with per-client rate limiting on the API as Crossmatch applies to its public API.

**Operations**

- R16. DEV runs monitoring modeled on Crossmatch's monitoring application.
- R17. An alert list that includes at least the operator receives email through AWS SES when intake stops taking alerts while brokers are sending, when owed detections stop being forecast, when the database is unavailable, when a persistent volume nears full, or when the nightly dump or the restore test fails.
- R18. Grafana is reached through an oauth2-proxy CILogon gate keyed on a roster of identities, as in Crossmatch; Prometheus and Alertmanager have no ingress.
- R19. The database is dumped nightly, encrypted, to an OSN S3 bucket, and a scheduled job proves a dump restores, as in Crossmatch.

**Cutover from the workstation**

- R20. The workstation database (intake, detections, forecasts, and deployment history since the model integration cutover) is recovered and loaded into DEV once, so forecasts made on the workstation appear on DEV's pages. DEV's CI-built forecaster then starts against that loaded history without being refused by the release already registered there, and carried-over forecasts keep the deployment label that made them.
- R21. After the load, the workstation consumer and forecaster stop taking alerts, leaving DEV as the only stack consuming the broker streams.

```mermaid
flowchart TB
  T[Release tag on scimma/seldon-service] --> CI[CI builds service and forecaster images]
  CI --> REG[Public images in the GitOps project's GitLab registry]
  REG --> BUMP[Reviewed commit bumps the DEV image tag]
  BUMP --> ARGO[ArgoCD syncs DEV from main]
  ARGO --> RUN[Consumer, forecaster, web and API, database on DEV]
  RUN --> API[Read-only JSON API]
  API --> PAGES[Anonymous web pages]
  RUN --> MON[Monitoring]
  MON --> MAIL[Email via AWS SES]
  RUN --> BAK[Nightly encrypted dump to OSN]
```

### Key Flows

- F1. A night on DEV
  - **Trigger:** Rubin sends alerts and a broker forwards them.
  - **Actors:** A5, A1
  - **Steps:** The consumer takes alerts in and records owed detections; the forecaster works through them; the pages show the night's activity and the new forecasts the next morning.
  - **Covered by:** R1, R2, R11-R14
- F2. Releasing to DEV
  - **Trigger:** The maintainer tags a release of `scimma/seldon-service`.
  - **Actors:** A2
  - **Steps:** CI publishes both images; the operator merges a commit that bumps the DEV tag; ArgoCD rolls DEV forward.
  - **Covered by:** R6, R8
- F3. Something stops
  - **Trigger:** Intake, forecasting, the database, or storage fails.
  - **Actors:** A2
  - **Steps:** Monitoring detects the condition and sends email; the operator looks at Grafana through the CILogon gate and acts.
  - **Covered by:** R16-R18
- F4. Cutover
  - **Trigger:** DEV is bootstrapped and healthy.
  - **Actors:** A2
  - **Steps:** The operator recovers the workstation database, stops the workstation consumer and forecaster, takes the final snapshot, loads it into DEV, and then starts DEV's consumer.
  - **Covered by:** R20, R21

### Acceptance Examples

- AE1. **Covers R12.** Given an object forecast by two model deployments, when a team member opens its page, then both forecasts appear, each labeled with its deployment and version.
- AE2. **Covers R12.** Given a detection the model refused, when its object's page is opened, then the refusal and its reason appear instead of a forecast for that detection.
- AE3. **Covers R13.** Given an object with no photometry after any of its forecasts, then it does not appear in the forecast-versus-later-data comparison.
- AE4. **Covers R17.** Given brokers are sending alerts and the forecaster has stopped, then the operator receives an email without having to look at anything.
- AE5. **Covers R20.** Given a forecast made on the workstation on November 16, after cutover it appears on its object's DEV page.
- AE6. **Covers R10.** Given any figure on the nightly summary page, the same figure is returned by an API call.

### Success Criteria

- DEV produces forecasts on every night Rubin sends alerts for two consecutive weeks with no operator action beyond merging releases.
- Jack and at least one other SkAI TEMPI member use the pages to form a view of the model's performance without asking for database access.
- A forecaster stopped on purpose produces an alert email, and a scheduled restore test passes.

### Scope Boundaries

**Deferred for later**

- PROD: a separate cluster, PROD values, and tag-based promotion. The repository layout leaves room for them.
- Publishing forecasts to Hopskotch, and the stable REST contract and MCP server of the Distribution track.
- CILogon sign-in for team views, and any authorization on views.
- Backfilling alerts missed between November 20 and DEV start. DEV's new consumer groups start at each broker's newest message, so none of those alerts arrive.
- Running a second model version side by side on DEV.

**Outside this plan**

- Provisioning the Jetstream2 VMs, DNS records, and network access; the operator does these and the runbook starts from them.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan covers the DEV deployment and the team web view. The breakdown below is the current understanding, not a committed roadmap.

- Distribution track (Hopskotch broadcast, stable REST, MCP)
  - Depends on this plan's DEV deployment.
  - Shares this plan's read API (R9): stable REST stabilizes it and MCP wraps it.
  - Still to decide: whether DEV publishes to Hopskotch or to an in-cluster Kafka, as Crossmatch DEV does.
- PROD deployment
  - Depends on this plan's GitOps repository and runbooks.
  - Still to decide: CILogon for team views and authorization, which arrive with or before PROD.
- Crossmatch alert email via AWS SES
  - Shares the email delivery design (R17); can proceed independently of this plan.

### Dependencies / Assumptions

- The SkAI team agrees to publish `seldon_core` and the checkpoint inside a public forecaster image. Until they do, no forecaster image is pushed.
- The operator provisions the k3s VMs on Jetstream2, a public DNS name for DEV, and inbound ports 80 and 443 so TLS can be issued, as Crossmatch's DEV requires.
- AWS SES SMTP details are available (the maintainer has them).
- An OSN bucket prefix and credentials, a CILogon client for the DEV gate, broker consumer identities for DEV, and the CI secrets for the GitLab registry and the private TFM repository are set up by the maintainer.
- The workstation database recovers cleanly now that its disk has space.
- Before the first GitLab merge request, the maintainer makes `ncsa-caps-rse/seldon-k8s-gitops` public (the registry inherits the project's visibility), pushes an initial commit to its `main`, and creates the `skoranda-agent` fork with a `bot` remote and an untracked `CLAUDE.local.md`, as for Crossmatch.
- Alerts from November 20 to DEV start are accepted as lost, including later photometry for forecasts made November 16-20.
- The read API can change on DEV without notice; anyone using it before the Distribution track accepts that.

### Outstanding Questions

**Resolve Before Planning**

- None.

**Deferred to Planning**

- Whether the accuracy measure in R13 is enough for Jack, or he wants an added summary statistic. The plan ships the default in KTD8; Jack's answer can change it after DEV runs.

### Sources / Research

- `docs/grounding/dev-k8s-deployment.md`: quotes from the SELDON service, the Crossmatch GitOps and service repositories, and the DEV bootstrap steps (untracked).
- `docs/plans/2026-11-16-0635-feat-model-integration-contract-plan.md`: the contract, deployments, refusals, and caveats the pages display.
- Crossmatch GitOps (`ncsa-caps-rse/crossmatch-service-k8s-gitops`): `README.md`, `docs/dev-bootstrap-steps.md`, `docs/kubeseal-workflow.md`, `docs/secret-inventory.md`, `apps/monitoring/values.yaml` (Alertmanager receiver stubbed; email is the next increment), `apps/oauth2-proxy/values.yaml`, `apps/crossmatch-service/templates/middleware-ratelimit.yaml`.
- Crossmatch service: `.github/workflows/build-image.yml` (public image to the GitLab registry on semver tags; the scimma GitHub org forbids public GHCR packages).
- `app/Dockerfile`: the private `seldon_core` install through a build secret and the checkpoint packaged into the forecaster image.

---

## Planning Contract

**Target repositories:** `scimma/seldon-service` (this repository; paths below without a prefix) and `ncsa-caps-rse/seldon-k8s-gitops` (paths prefixed `gitops:`). Crossmatch paths are prefixed `crossmatch-gitops:` and `crossmatch:` for the service.

### Key Technical Decisions

- KTD1. **The GitOps repository copies Crossmatch's layout and pinned infrastructure versions.** One first-party chart per workload under `gitops:apps/` (`seldon-service`, `monitoring`, `oauth2-proxy`), each with `values.yaml` and `values-dev.yaml`; one ArgoCD Application per app under `gitops:argocd-apps/`, applied by hand, tracking `HEAD`; cert-manager, sealed-secrets and Traefik as pinned upstream charts at the versions Crossmatch DEV runs. Copying keeps one operating model across SCiMMA services and lets the Crossmatch runbooks transfer. Implements R4, R5.
- KTD2. **CI builds both images on release tags and pushes them to the GitOps project's GitLab registry.** A GitHub Actions workflow modeled on `crossmatch:.github/workflows/build-image.yml` builds the `service` and `worker` targets of `app/Dockerfile` as `registry.gitlab.com/ncsa-caps-rse/seldon-k8s-gitops/service` and `.../forecaster-reference`, tagged with the semver and the commit SHA. It passes the `packages` named build context and the `gh_token` build secret. Secrets: `GITLAB_REGISTRY_USER` and `GITLAB_REGISTRY_TOKEN` (a deploy token scoped to `write_registry`) and `SELDON_CORE_READ_TOKEN` (a fine-grained token with read-only contents access to `skai-institute/Transient-Foundation-Model` alone). The scimma GitHub organization forbids public GHCR packages, which is why Crossmatch uses GitLab. Implements R6, R7 and the public-image Key Decision (Governs R6).
- KTD3. **DEV's first forecaster is reference package 2.0.1, with no model change, and the build backend is pinned.** The deployment registry refuses a release whose name and version are registered under a different wheel digest (`app/seldon/deployments.py`), and a CI build of 2.0.0 cannot be shown to reproduce the workstation's wheel. A new version registers cleanly; the cutover retires the carried-over 2.0.0 deployment and enables 2.0.1's heads from the recorded workstation stop time, so carried-over forecasts keep their 2.0.0 label. Pinning `setuptools` exactly in the package's build requirements makes later CI rebuilds of one version reproduce. Rejected: setting `SELDON_WORKER_DIGEST` to the registered digest, which defeats the provenance check. Implements R20.
- KTD4. **The service exports its own health signals as Prometheus metrics from a sidecar process.** A new `serve_metrics` management command serves a `prometheus_client` collector that queries the database on each scrape: the age of the oldest due claim per enabled deployment and head, the age of the oldest detection owed in the last 24 hours that no non-retired deployment has claimed, seconds since each broker's latest consumer commit (`ConsumerLastCommit`, which keeps growing whether the broker or the consumer went quiet), whether now falls inside the configured intake night window, seconds since the last delivery per broker, and seconds since each live deployment's last heartbeat. Stream-gap rows are not used: the consumer writes them only once, when it notices silence, and writes nothing if it dies. It runs as a second container in the web pod on port 9110, like Crossmatch's app metrics, and is never routed by the ingress. Rejected: custom queries in the postgres exporter, whose role Crossmatch deliberately limits to `pg_monitor`. Implements R17.
- KTD5. **The read API is plain Django under `/api/v0/`, guarded like Crossmatch's public API.** Views are thin adapters over a read module lifted out of `alert_report`, so the command and the API return the same numbers. Every request runs in a read-only transaction with a statement timeout and a wall-clock budget (`crossmatch:crossmatch/api/guard.py`), list endpoints cap page size at 200 and date ranges at 31 nights, and every response carries `"api_status": "unstable"`. `v0` and that field are how R9's unstable label shows. No DRF: the repository has none and Crossmatch's API shows plain views suffice. Implements R9, R15 and the read-API Key Decision (Governs R9, R10).
- KTD6. **Pages are Django templates whose JavaScript fetches the API and draws plots with a vendored Plotly.js.** Plotly draws error bars and multi-series overlays natively, and serving it from the image through WhiteNoise avoids a CDN and a JavaScript build toolchain. Pages share one navigation bar; the object list is the landing page at `/`. Bands and deployments are told apart by marker shape as well as color. Implements R10-R14.
- KTD7. **Default page windows.** The object list shows objects with a settled outcome in the last 3 nights, 50 per page, and its search covers all history. The nightly summary shows the last 14 nights. The comparison covers the last 30 nights. These sit inside KTD5's caps.
- KTD8. **The comparison measures each later observation against the most recent forecast made before it.** For each light-curve point observed after the last point in a forecast's input packet, in a band the forecast covers, the forecast flux and uncertainty are interpolated linearly in time between grid points; points outside the forecast grid are skipped. The residual is (observed minus forecast) divided by the forecast uncertainty, per R13. Fluxes are compared in one unit, converting through the zero point the product records. The page shows a per-band histogram of residuals above a table sorted by largest absolute residual that links to object pages, and states that the sample is limited to objects whose later detections the brokers delivered. Implements R13 and AE3.
- KTD9. **Initial alert thresholds.** Broker silence: a broker's latest consumer commit older than 30 minutes while the night-window gauge is 1. Forecasting stalled: the oldest due claim for an enabled head older than 30 minutes, an owed detection unclaimed by any non-retired deployment for more than 30 minutes inside the night window, or a live deployment's heartbeat older than 10 minutes. Database down for 5 minutes. A persistent volume under 15% free. Backups: Crossmatch's rules (dump older than 26 hours, restore test older than 8 days, or either failed). Thresholds live in `gitops:apps/monitoring/values-dev.yaml`. Implements R17.
- KTD10. **Alert email goes through one Alertmanager route for every SELDON alert to an AWS SES SMTP smarthost.** The route sends to an alert list held in values, with the SES SMTP password in a sealed `alertmanager-smtp` secret. Crossmatch has no working email route yet; its backup-only route (`crossmatch-gitops:apps/monitoring/templates/alertmanagerconfig-backup.yaml`) is the template to widen. Implements R17 and the monitoring Key Decision (Governs R17).
- KTD11. **Hostnames follow Crossmatch's convention:** `seldon-dev.scimma.org` for the service and `grafana.seldon-dev.scimma.org` for Grafana. The operator creates the DNS records.
- KTD12. **The database is plain PostgreSQL 17 in a single-replica Deployment on a Cinder volume, with writers held until cutover.** It mirrors `crossmatch-gitops:apps/crossmatch-service/templates/database.yaml`; version 17 matches the workstation, so its dump restores without a major-version step. A `holdWriters` value keeps the consumer and forecaster at zero replicas and suspends the dump CronJob (web stays up, unready, so TLS issuance can be checked), because Crossmatch's restore refuses a database that already has tables and the consumer migrates on start. Implements R1, R20.
- KTD13. **The cutover restores the workstation dump through Crossmatch's restore path.** The workstation's database is dumped with `pg_dump -Fc --no-owner`, uploaded through the same encrypted rclone remote under `retained/` with a row-count manifest, and restored by the restore Job that the `restore.dumpPath` value renders. The backup scripts' list of counted tables names SELDON's tables that are never deleted. Implements R19, R20, R21.
- KTD14. **DEV uses its own broker consumer groups.** Each broker's group id in DEV values differs from the workstation's, so offsets never collide and the workstation can be stopped cleanly. New groups start at each broker's newest message (`app/seldon/infrastructure/brokers/kafka.py`). Implements R2.

### High-Level Technical Design

DEV cluster topology:

```mermaid
flowchart TB
  subgraph ext[Outside the cluster]
    B[Fink, Lasair, Babamul]
    U[Team browsers and API clients]
    SES[AWS SES]
    OSN[OSN S3 bucket]
    CIL[CILogon]
  end
  subgraph ns[namespace seldon-service]
    C[consumer]
    F[forecaster-reference 2.0.1]
    W[web: gunicorn pages and /api/v0]
    M[metrics sidecar :9110]
    DB[(PostgreSQL 17 on Cinder)]
    BK[dump CronJob and restore test]
  end
  subgraph mon[namespace monitoring]
    P[Prometheus]
    AM[Alertmanager]
    G[Grafana]
  end
  T[Traefik with rate limit] --> W
  T --> OP[oauth2-proxy] --> G
  OP --> CIL
  U --> T
  B --> C --> DB
  F --> DB
  W --> DB
  M --> DB
  P --> M
  P --> AM --> SES
  BK --> OSN
```

Release to DEV:

```mermaid
sequenceDiagram
  participant Dev as Maintainer
  participant GH as scimma/seldon-service
  participant CI as GitHub Actions
  participant Reg as GitLab registry
  participant Ops as seldon-k8s-gitops
  participant Argo as ArgoCD on DEV
  Dev->>GH: push tag vX.Y.Z
  GH->>CI: build service and worker targets
  CI->>Reg: push service and forecaster-reference images
  Dev->>Ops: merge MR bumping image tag in values-dev
  Argo->>Ops: sync HEAD
  Argo->>Argo: roll web, consumer, forecaster
```

Cutover states:

```mermaid
stateDiagram-v2
  [*] --> Held: MR3 deployed, holdWriters true, database empty
  Held --> Restoring: workstation stopped, dump uploaded, restore.dumpPath set
  Restoring --> Restored: restore Job checks manifest counts
  Restored --> Registered: holdWriters false, 2.0.1 forecaster registers
  Registered --> Live: retire 2.0.0 heads, enable 2.0.1 heads from CUTOVER_AT
  Live --> [*]
```

### Assumptions

- The Jetstream2 cluster allows outbound SMTP on port 587 to SES; if not, the alert route is the first thing to fail its smoke test.
- The workstation database recovers, after its disk-full crash, far enough to produce a complete dump.
- Plotly.js under its MIT license may be vendored into a public image.

### Risks

| Risk | Mitigation |
|---|---|
| SkAI declines public forecaster images | Stop condition: work stops and the decision returns to the maintainer before anything deploys to DEV. |
| The first comparison numbers mislead because of broker selection | KTD8 states the sample on the page. |
| The anonymous API slows intake through expensive queries | KTD5's read-only budget, statement timeout, and caps, plus Traefik rate limits. |
| Cutover restore fails partway | The restore Job refuses a non-empty database and checks counts; the workstation dump stays in `retained/` for a retry. |

---

## Implementation Units

| U-ID | Title | Key files | Depends on |
|---|---|---|---|
| U1 | Release image build | `.github/workflows/build-image.yml`, `deploy-contract.yaml`, `CHANGELOG.md` | - |
| U2 | Reference package 2.0.1 | `packages/seldon-reference-model/pyproject.toml` | - |
| U3 | Metrics sidecar | `app/seldon/metrics.py`, `serve_metrics.py` | - |
| U4 | Read module | `app/seldon/read/` | - |
| U5 | Forecast comparison | `app/seldon/read/comparison.py` | U4 |
| U6 | Read API | `app/seldon/api/` | U4, U5 |
| U7 | Team pages | `app/seldon/web/` | U6 |
| U8 | GitOps scaffold and CI | `gitops:.gitlab-ci.yml`, `gitops:ci/` | U1 |
| U9 | Cluster infrastructure apps | `gitops:argocd-apps/` | U8 |
| U10 | Service chart | `gitops:apps/seldon-service/` | U8, U9 |
| U11 | Bootstrap and release runbooks | `gitops:docs/`, `gitops:README.md` | U10 |
| U12 | Backups and restore | `gitops:apps/seldon-service/templates/cronjob-*` | U10 |
| U13 | Monitoring, alert email, CILogon gate | `gitops:apps/monitoring/`, `gitops:apps/oauth2-proxy/` | U3, U10 |
| U14 | Cutover runbook | `gitops:docs/cutover-from-workstation.md` | U12, U13 |

### PR1: Release images and metrics (scimma/seldon-service)

### U1. Release image build

- **Goal:** Tagging a release publishes both images where the cluster can pull them.
- **Requirements:** R6, R7; KTD2.
- **Dependencies:** none.
- **Files:** `.github/workflows/build-image.yml` (new), `deploy-contract.yaml` (new), `CHANGELOG.md` (new), `docs/guides/releasing.md` (new), `README.md`.
- **Approach:**
  1. Copy the Crossmatch workflow's trigger, login, metadata and build steps; build twice, once per target and image name.
  2. Pass `build-contexts: packages=packages` and the `gh_token` secret from `SELDON_CORE_READ_TOKEN` to the worker build only.
  3. Write `deploy-contract.yaml` in Crossmatch's format listing every env var the service, consumer, forecaster, and metrics sidecar read, with plain or secret source and components `web`, `consumer`, `forecaster`, `metrics`.
  4. Start a Keep-a-Changelog `CHANGELOG.md`; document the release steps and the three GitHub secrets, with the token scopes from KTD2, in `docs/guides/releasing.md`, and link it from `README.md`.
- **Patterns to follow:** `crossmatch:.github/workflows/build-image.yml`, `crossmatch:deploy-contract.yaml`, `crossmatch:CHANGELOG.md`.
- **Test expectation:** none -- CI configuration; proven by a `workflow_dispatch` run that publishes both images.
- **Verification:** a test tag produces both images with semver and SHA tags, anonymously pullable; the build log shows no token value.

### U2. Reference package 2.0.1

- **Goal:** The CI-built forecaster registers as a new release and rebuilds of it reproduce.
- **Requirements:** R20; KTD3.
- **Dependencies:** none.
- **Files:** `packages/seldon-reference-model/pyproject.toml`, the package's changelog or version notes if present, `app/seldon/tests/test_packaging.py`.
- **Approach:** bump the version to 2.0.1 with no code or checkpoint change; pin `setuptools` exactly in `[build-system]`; note in the package README that 2.0.1 repackages 2.0.0 for CI builds.
- **Execution note:** prove reproducibility by building the wheel twice from clean checkouts and comparing digests.
- **Test scenarios:**
  - Two wheel builds from the same tree with the pinned backend produce the same sha256.
  - The packaged declaration reports version 2.0.1 and the same heads as 2.0.0.
- **Verification:** `run/seldonctl slim_dev worker-test` passes, including the conformance kit.

### U3. Metrics sidecar

- **Goal:** Monitoring can see when intake or forecasting stalls.
- **Requirements:** R17; KTD4, KTD9.
- **Dependencies:** none.
- **Files:** `app/seldon/metrics.py` (new collector), `app/seldon/management/commands/serve_metrics.py` (new), `app/requirements.txt` (add `prometheus_client`), `app/seldon/tests/test_metrics.py` (new).
- **Approach:** a custom collector yields gauges labeled by deployment and head, or by broker, computed by bounded queries over `OutcomeClaim`, `HeadRevision`, `Detection`, `ConsumerLastCommit`, `Delivery` and `ModelDeployment`, with the night window from the intake settings; the command serves it on `SELDON_METRICS_PORT` (default 9110). A database error yields an up-gauge of 0 rather than a crash.
- **Patterns to follow:** `app/seldon/views.py` `healthz` for heartbeat age; `app/seldon/forecasting/store.py` for how claims are created.
- **Test scenarios:**
  - With two due claims for an enabled head, created 40 and 5 minutes ago, the oldest-due-age gauge reads about 2400 seconds for that head.
  - A due claim for a disabled head is not reported.
  - Lasair's last-commit age reflects the newest `ConsumerLastCommit.committed_at` across instances for that broker.
  - The night-window gauge is 1 at 03:00 UTC and 0 at 15:00 UTC with the default intake hours.
  - An owed detection from the last 24 hours with only a retired deployment's claim, or with no claim, sets the unclaimed-owed age gauge; one claimed by a live deployment does not.
  - Seconds since last delivery reflects the newest `Delivery.received_at` per broker, and is absent for a broker with no deliveries.
  - A retired deployment produces no heartbeat series.
  - With the database unreachable, the scrape returns the up-gauge at 0.
- **Verification:** `run/seldonctl slim_dev test` passes; a local scrape of port 9110 shows every gauge.

### PR2: Read API and team pages (scimma/seldon-service)

Waits on: PR1, merge order only (both change `app/requirements.txt` and settings). Kept separate because the project CLAUDE.md has the maintainer review each PR, and the API with four pages is a full review on its own.

### U4. Read module

- **Goal:** One query path serves the command line and the API.
- **Requirements:** R9, R11, R12, R14.
- **Dependencies:** none.
- **Files:** `app/seldon/read/__init__.py`, `app/seldon/read/objects.py`, `app/seldon/read/nights.py` (new), `app/seldon/management/commands/alert_report.py`, `app/seldon/tests/test_read_objects.py`, `app/seldon/tests/test_read_nights.py` (new), `app/seldon/tests/test_alert_report.py`.
- **Approach:** move `_object_report`, `_outcome_fields`, and the coverage, latency, gaps and intake-lag computations into the read module as functions returning plain dictionaries; `alert_report` calls them and keeps its output. Add a recent-objects query (objects with a settled outcome in a night range, ordered by newest outcome) and a per-object light-curve query over `LightCurvePoint`.
- **Execution note:** keep `test_alert_report.py` passing unchanged before adding new tests; it is the characterization of the queries being moved.
- **Test scenarios:**
  - The object detail for an object with a product, a refusal and a failure returns all three, each labeled with package name, version and head.
  - Covers AE1. An object forecast by two deployments returns two outcome series with distinct deployment labels.
  - Covers AE2. A refused detection returns its refusal code and message and no flux series.
  - The recent-objects query for the last 3 nights excludes an object whose only outcome is older.
  - The nightly summary for a night with no alerts returns zero counts, not an error.
  - Night boundaries follow Rubin dayObs (an observation at 11:59 UTC belongs to the previous night).
- **Verification:** existing and new tests pass; `alert_report --json` output is byte-identical for the fixtures.

### U5. Forecast comparison

- **Goal:** Compute how far later observations fell from forecasts.
- **Requirements:** R13; KTD8; AE3.
- **Dependencies:** U4.
- **Files:** `app/seldon/read/comparison.py` (new), `app/seldon/tests/test_read_comparison.py` (new).
- **Approach:** for each product with a flux series, select the object's points observed after the last point of the product's input packet, keep only the most recent product before each point, interpolate per KTD8, convert units through the recorded zero point, and return per-observation residuals plus per-band histogram bins.
- **Execution note:** implement test-first; the interpolation and unit conversion are where a silent error would mislead the team.
- **Test scenarios:**
  - An observation midway between two grid times compares against the linear interpolation of flux and uncertainty.
  - An observation outside the forecast grid is skipped.
  - An observation in a band the forecast does not cover is skipped.
  - With forecasts at t1 and t2 and an observation after t2, only the t2 forecast is used.
  - Covers AE3. An object with photometry after its first forecast but not after its second still appears, compared against the first.
  - Covers AE3. An object with no photometry after any forecast does not appear.
  - Residual sign: observed brighter than forecast gives a positive residual.
  - A forecast with zero uncertainty at the comparison time is skipped rather than dividing by zero.
- **Verification:** tests pass; a hand-checked example from the workstation data matches the computed residual.

### U6. Read API

- **Goal:** A public, read-only, unstable JSON API serves everything the pages show.
- **Requirements:** R9, R10, R15; KTD5, KTD7.
- **Dependencies:** U4, U5.
- **Files:** `app/seldon/api/__init__.py`, `app/seldon/api/urls.py`, `app/seldon/api/views.py`, `app/seldon/api/guard.py` (new), `app/seldon_project/urls.py`, `app/seldon_project/settings.py`, `app/seldon/tests/test_api.py` (new).
- **Approach:** routes under `/api/v0/`: `objects` (recent list and `?dia_object_id=` search, with `limit`, `offset` and a total count), `objects/<dia_object_id>` (detail with light curve and outcomes), `comparison`, `nights`, `nights/<date>`. Views validate parameters, call the read module inside the guard, and return JSON with `api_status`. Errors use one JSON shape with a code.
- **Patterns to follow:** `crossmatch:crossmatch/api/guard.py`, `crossmatch:crossmatch/api/views.py`, `app/seldon/views.py` style.
- **Test scenarios:**
  - `GET /api/v0/objects/<id>` for a known object returns its light curve and labeled outcomes with `api_status` "unstable".
  - An unknown `dia_object_id` returns 404 with code `object_not_found`.
  - `?limit=1000` is clamped to 200, and a 60-night range is rejected with 400 `range_too_large`.
  - A query cancelled by the statement timeout returns 400 `query_too_expensive`.
  - With the database unreachable, the API returns 503.
  - A POST to any API route returns 405, and the request runs in a read-only transaction (a write attempted inside the guard fails).
  - Covers AE6. A nightly summary figure equals the value the `nights/<date>` endpoint returns.
- **Verification:** tests pass; manual requests against the compose stack return the expected shapes.

### U7. Team pages

- **Goal:** Team members judge model performance in a browser.
- **Requirements:** R10-R14; KTD6, KTD7.
- **Dependencies:** U6.
- **Files:** `app/seldon/web/__init__.py`, `app/seldon/web/urls.py`, `app/seldon/web/views.py`, `app/seldon/web/templates/web/*.html`, `app/seldon/web/static/web/*.js`, `app/seldon/web/static/vendor/plotly.min.js`, `app/seldon_project/settings.py` (templates, staticfiles, WhiteNoise), `app/requirements.txt` (add `whitenoise`), `app/Dockerfile` (collectstatic in the service target), `app/seldon/tests/test_web.py` (new).
- **Approach:** four server-rendered shells (object list at `/`, object page, comparison, nightly summary) with shared navigation; each page's script fetches `/api/v0/` and renders. The object page plots observed points with error bars per band and overlays the most recent forecast per deployment by default, with a list of earlier forecasts by detection time that toggles each one on; class probabilities and refusals or caveats show for the selected forecasts, labeled by deployment and version. The nightly summary shows the latency statistics `alert_report`'s latency report already computes (median and 90th percentile), and each night links to its `nights/<date>` view. Submitting a search replaces the object list with matches across all history, with a control to return to the recent view and a 'no object with that id' message for no match. Empty, unknown-object and API-error states each show a plain message.
- **Execution note:** this is mostly presentation; prove it with view tests plus a browser check against the compose stack loaded with workstation data.
- **Test scenarios:**
  - Each of the four pages returns 200 and includes the navigation and its script.
  - The object page for an unknown id returns 404 with a "no such object" message.
  - Static files, including Plotly, are served with a cache header after collectstatic.
  - Pages make no request to any host other than the service.
- **Verification:** tests pass; in a browser, an object with two deployments shows two labeled forecast series, and the comparison page shows histograms and the selection note.

### MR3: Platform and service on DEV (ncsa-caps-rse/seldon-k8s-gitops)

Waits on: PR1 merged and a release tagged, needed before this group's verification can start (the chart deploys the published images and CI checks the env contract). A separate repository, so it is necessarily a separate merge request. Prerequisites in Dependencies / Assumptions and the operator steps below must be done first.

### U8. GitOps scaffold and CI

- **Goal:** The repository exists in Crossmatch's shape with its CI check.
- **Requirements:** R4, R5.
- **Dependencies:** U1.
- **Files:** `gitops:README.md`, `gitops:CONCEPTS.md`, `gitops:LICENSE`, `gitops:.gitignore`, `gitops:.gitlab-ci.yml`, `gitops:ci/check_env_contract.py`, `gitops:docs/kubeseal-workflow.md`, `gitops:docs/secret-inventory.md`.
- **Approach:** copy and adapt from Crossmatch; extend the env-contract checker's known components to `web`, `consumer`, `forecaster` and `metrics`, and pin `CONTRACT_REF` to the release commit of U1.
- **Patterns to follow:** the Crossmatch repository's files of the same names.
- **Test expectation:** none -- repository scaffolding; proven by the `env-contract` CI job passing on the MR.
- **Verification:** the MR pipeline runs `env-contract` green.

### U9. Cluster infrastructure apps

- **Goal:** cert-manager, sealed-secrets and Traefik install from pinned charts.
- **Requirements:** R4.
- **Dependencies:** U8.
- **Files:** `gitops:argocd-apps/cert-manager.yaml`, `gitops:argocd-apps/sealed-secrets.yaml`, `gitops:argocd-apps/traefik.yaml`.
- **Approach:** copy Crossmatch's DEV files with repo URLs pointing at this repository where they reference it; keep chart versions identical.
- **Test expectation:** none -- pinned upstream charts; proven by Synced/Healthy in ArgoCD.
- **Verification:** all three report Synced and Healthy on DEV.

### U10. Service chart

- **Goal:** The web pages, API and database run on DEV, with intake held.
- **Requirements:** R1, R2, R3, R5, R6, R15; KTD1, KTD11, KTD12, KTD14.
- **Dependencies:** U8, U9.
- **Files:** `gitops:apps/seldon-service/Chart.yaml`, `values.yaml`, `values-dev.yaml`, `templates/_helpers.yaml`, `templates/database.yaml`, `templates/deployment-web.yaml` (with the metrics sidecar), `templates/service-web.yaml`, `templates/service-metrics.yaml`, `templates/deployment-consumer.yaml`, `templates/deployment-forecaster.yaml`, `templates/ingress.yaml`, `templates/middleware-ratelimit.yaml`, `templates/clusterissuer.yaml`, `templates/sealedsecret-dev.yaml`, `gitops:argocd-apps/seldon-service-dev.yaml`.
- **Approach:**
  1. Database per KTD12 (PostgreSQL 17, Recreate strategy, PGDATA subdirectory).
  2. Consumer replicas and forecaster replicas from values, forced to 0 while `holdWriters` is true; forecaster resources request 2 GiB and set `SELDON_TORCH_THREADS` equal to its CPU limit (R3).
  3. Web Deployment runs gunicorn plus the `serve_metrics` sidecar, with `/healthz` as the readiness probe and a TCP liveness probe on the gunicorn port. While writers are held the database has no tables, so the pod stays unready by design until the cutover restores the schema; a later database outage likewise takes it out of service without restart loops.
  4. Ingress at `seldon-dev.scimma.org` for `/` with the rate-limit middleware and a stricter one on `/api/v0/`; `/metrics` is not routed.
  5. Sealed secrets for `django` (`SECRET_KEY`), `database`, `fink`, `babamul`, and `lasair` group settings, with DEV group ids per KTD14.
  6. `values-dev.yaml` sets `holdWriters: true`, the image tags from U1's release, and `APP_VERSION`.
- **Patterns to follow:** `crossmatch-gitops:apps/crossmatch-service/templates/` files of the same roles and its `writerReplicas` helper.
- **Test scenarios:**
  - `helm template` with DEV values renders consumer and forecaster at 0 replicas while `holdWriters` is true and at their configured counts when false.
  - The rendered ingress has no path for `/metrics`.
  - The env-contract check passes against the rendered manifests.
- **Verification:** on DEV, the cert-manager Certificate for `seldon-dev.scimma.org` is Ready, the web pod is Running and unready, `/healthz` reports 503 with the database not ready, and no consumer or forecaster pod exists. The 200 and page checks move to U14.

### U11. Bootstrap and release runbooks

- **Goal:** An operator can rebuild DEV and ship a release from the documents alone.
- **Requirements:** R8.
- **Dependencies:** U10.
- **Files:** `gitops:docs/dev-bootstrap-steps.md`, `gitops:docs/releasing.md`, `gitops:README.md`.
- **Approach:** adapt Crossmatch's bootstrap sections (k3s base install, Cinder CSI, ArgoCD, CoreDNS rewrite, repository registration, infrastructure apps, sealed-secrets key backup, sealing, deploy, verify) with an `# expect:` line under every command. The release runbook covers tagging, checking the images, bumping tags in `values-dev.yaml`, and enabling heads with `model_heads enable` when a release changes the model package.
- **Test expectation:** none -- documentation; proven by bootstrapping DEV from it.
- **Verification:** the maintainer reaches U10's verification by following the runbook without other help.

### MR4: Operations and cutover (ncsa-caps-rse/seldon-k8s-gitops)

Waits on: MR3, merge order only. Kept separate because the maintainer reviews each GitLab merge request, and monitoring, alerting, backups and the cutover are a full review apart from the platform.

### U12. Backups and restore

- **Goal:** The database is dumped nightly to OSN, restores are proven weekly, and a dump can be restored into DEV.
- **Requirements:** R19; KTD13.
- **Dependencies:** U10.
- **Files:** `gitops:apps/seldon-service/files/backup/{common.sh,dump.sh,restore.sh,restore-test.sh}`, `templates/backup-scripts-configmap.yaml`, `templates/cronjob-backup.yaml`, `templates/cronjob-backup-restore-test.yaml`, `templates/job-restore.yaml`, `values.yaml`, `values-dev.yaml`, `templates/sealedsecret-dev.yaml` (`backup` secret), `gitops:ci/test_backup_scripts.sh`.
- **Approach:** copy Crossmatch's backup chart pieces; set the prefix to `seldon-service/dev` in the shared bucket; replace the counted-table list with `seldon_outcomeclaim`, `seldon_product`, `seldon_headrefusal`, `seldon_productfailure`, `seldon_modeldeployment`, and `seldon_headrevision`, which are never deleted (the pending sweep in `app/seldon/intake/engine.py` deletes detections, light-curve points and objects, so those are not counted); keep the CronJob suspended while `holdWriters` is true.
- **Test scenarios:**
  - `ci/test_backup_scripts.sh` passes with the SELDON counted tables.
  - `helm template` renders the restore Job only when `restore.dumpPath` is set.
  - The restore script refuses a database that has any table.
- **Verification:** after cutover, a manual run of the dump job writes a dump and manifest under the DEV prefix, and the restore test job passes.

### U13. Monitoring, alert email, and CILogon gate

- **Goal:** The operator's alert list gets email when DEV stops working, and Grafana is reachable through CILogon.
- **Requirements:** R16, R17, R18; KTD4, KTD9, KTD10.
- **Dependencies:** U3, U10.
- **Files:** `gitops:apps/monitoring/` (Chart.yaml, values.yaml, values-dev.yaml, templates for the postgres exporter, rules, ServiceMonitor for the metrics sidecar, AlertmanagerConfig for SES, Grafana ingress and oauth middleware, dashboards, sealed `grafana-admin`, `pg-exporter`, `alertmanager-smtp`), `gitops:apps/oauth2-proxy/` (chart, roster ConfigMap, sealed client and cookie secrets), `gitops:argocd-apps/monitoring-dev.yaml`, `gitops:argocd-apps/oauth2-proxy-dev.yaml`.
- **Approach:** copy Crossmatch's monitoring and oauth2-proxy apps; add SELDON rules for KTD9's conditions over U3's gauges, keep the symptom and backup rules, and widen the email route to every SELDON alert per KTD10. Grafana gets one dashboard for intake, forecasting backlog and heartbeats.
- **Test scenarios:**
  - `helm template` renders one AlertmanagerConfig route matching all SELDON alerts with the SES smarthost.
  - Each KTD9 condition renders as a PrometheusRule with its threshold from values.
  - Grafana's ingress carries the oauth middleware; Prometheus and Alertmanager have none.
- **Verification:** Covers AE4. On DEV, scaling the forecaster to 0 while a head has due claims produces an email to the alert list within the KTD9 window; a CILogon identity on the roster reaches Grafana and one not on it is refused.

### U14. Cutover runbook

- **Goal:** The workstation's history moves to DEV once, and DEV starts forecasting.
- **Requirements:** R20, R21; F4; AE5; KTD3, KTD13.
- **Dependencies:** U12, U13; PR2 released and deployed to DEV in step 1.
- **Files:** `gitops:docs/cutover-from-workstation.md`.
- **Approach:** an ordered runbook with an `# expect:` line per step:
  1. Release PR2 and merge a `values-dev.yaml` change pinning DEV to that release; confirm ArgoCD has rolled the web pod to it.
  2. Recover the workstation database and confirm row counts.
  3. Stop the workstation consumer and forecaster, and record the UTC stop time as `CUTOVER_AT`.
  4. Dump with `pg_dump -Fc --no-owner`, write the manifest, upload both through the crypt remote under `retained/`.
  5. Set `restore.dumpPath`; let ArgoCD run the restore Job; confirm counts.
  6. Clear `restore.dumpPath`; set `holdWriters: false` with the 2.0.1 forecaster image.
  7. After the forecaster registers, retire the 2.0.0 deployment's heads and enable each 2.0.1 head with `model_heads enable` and `--from` set to `CUTOVER_AT`, so detections owed since the workstation stopped are claimed.
  8. Verify `/healthz` returns 200, `/` lists carried-over objects, new forecasts appear, and the dump CronJob is active.
- **Test expectation:** none -- an operational runbook; proven by the cutover itself.
- **Verification:** Covers AE5. A forecast made on the workstation on November 16 appears on its DEV object page, labeled 2.0.0, and the next night's forecasts appear labeled 2.0.1.

### Scope additions considered and not built

- A test workflow for `scimma/seldon-service` in GitHub Actions: not requested, and the maintainer runs tests locally; add when outside contributors arrive.
- A dedicated read-only database role for the API: Crossmatch enforces read-only through the transaction mode, which KTD5 copies; revisit if the API gains a write path.
- An MCP server: belongs to the Distribution track.

---

## Verification Contract

| Gate | Command or check | Applies to |
|---|---|---|
| Service tests | `run/seldonctl slim_dev test` | U3-U7 |
| Worker tests | `run/seldonctl slim_dev worker-test` | U2 |
| Formatting | `black` on every changed Python file | U2-U7 |
| Image build | `workflow_dispatch` run of `build-image.yml` publishing both images | U1 |
| Chart render | `helm template` of each chart with `values.yaml` and `values-dev.yaml` | U10, U12, U13 |
| GitOps CI | `env-contract` job green on each MR | U8, U10 |
| Backup scripts | `ci/test_backup_scripts.sh` | U12 |
| DEV smoke | `healthz` 200 over TLS; pages render; forecaster stop produces email | U10, U13 |
| Cutover | AE5 holds on DEV | U14 |

---

## Definition of Done

- Every unit's verification holds and every gate above passes.
- Both images publish from a release tag and pull anonymously; no token appears in logs or image layers.
- DEV runs the consumer, the 2.0.1 forecaster, the web pages and API, and the database, with backups and alert email active.
- The workstation consumer and forecaster are stopped and its history is visible on DEV.
- The bootstrap, release and cutover runbooks reproduce what DEV runs.
- No abandoned-attempt or experimental code remains in any diff.
