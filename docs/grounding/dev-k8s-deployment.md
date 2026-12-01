# Grounding: SELDON on a DEV Jetstream2 Kubernetes cluster via GitLab GitOps

Verbatim extraction only. Path prefixes: S = /mnt/pophome/CAPS/SCiMMA/SELDON/seldon-service,
G = /mnt/pophome/CAPS/SCiMMA/LSDB/crossmatch-service-k8s-gitops,
A = /mnt/pophome/CAPS/SCiMMA/LSDB/crossmatch-service-wt-release (the other named checkout is a plain file, not a repo).
Values, `.env.dev`, kubeconfigs, ciphertext deliberately not read or quoted.

## 1. SELDON service: compose services and roles
- S/docker/docker-compose.yml:24-28 `# Alert intake: reads the brokers and records which detections are owed a forecast; it runs no model. Same image as app.`
- S/docker/docker-compose.yml:28-32 consumer: `command: bash entrypoints/docker-entrypoint.consumer.sh`, `replicas: ${SELDON_CONSUMER_PROCESSES:-1}`, `restart: unless-stopped`, `stop_grace_period: 30s`
- S/docker/docker-compose.yml:44-47 `# Forecasts for one deployment: the reference model package. Its image is the service plus that one package (the Dockerfile's worker target)... SELDON_FORECASTER_REPLICAS replicas share the owed work through leases.`
- S/docker/docker-compose.yml:50-60 `forecaster-seldon-reference: image: seldon-forecaster-reference:latest`, `command: python manage.py forecast_worker`, env `SELDON_WORKER_PACKAGE: seldon-reference`, `OMP_NUM_THREADS`, `SELDON_TORCH_THREADS`
- S/docker/docker-compose.yml:11-17 app: `command: bash entrypoints/docker-entrypoint.app.sh`; profile `slim_dev` on every service (e.g. :22)
- S/app/entrypoints/docker-entrypoint.app.sh:6-9 `if [[ $DEV_MODE == 1 ]]; then exec python manage.py runserver ... else exec gunicorn seldon_project.wsgi --bind 0.0.0.0:${WEB_APP_PORT:-8000} --workers=${GUNICORN_WORKERS:=1}`
- S/README.md:16-18 `There is no web interface, REST API, or MCP interface yet.` ; S/README.md:126 `http://127.0.0.1:8000/healthz answers 200 while the database...`
- S/docs/guides/running-a-forecast.md:10 `the only HTTP endpoint is /healthz`
- S/docs/guides/running-the-alert-consumer.md:160-163 `**On start**, the consumer: 1. applies database migrations (migrate_locked); 2. starts polling every enabled broker.`
- S/docs/guides/running-the-alert-consumer.md:171 `**Heads are off until enabled.** A new release's heads do nothing on live alerts until an operator runs model_heads enable`
- Management commands present: S/app/seldon/management/commands/{alert_report,capture_alerts,compare_replays,consume_alerts,forecast_worker,migrate_locked,model_heads,replay_alerts}.py
- Scheduling: no cron/nightly/schedule hits in README.md or docs/guides (grep for `nightly|every night|cron|schedule`). Consumer and worker are long-running loops (`restart: unless-stopped`).
- S/env/.env.default:62-64 `SELDON_INTAKE_SILENCE_MINUTES = 60` / `SELDON_INTAKE_NIGHT_START_UTC_HOUR = 23` / `SELDON_INTAKE_NIGHT_END_UTC_HOUR = 11`
- S/docs/guides/running-the-alert-consumer.md:111 `Shared work: replicas apply migrations one at a time under a Postgres advisory lock (migrate_locked). The pending sweep and the silence check run in only one process at a time`

## 2. SELDON: env vars and secrets (names only)
- S/env/.env.default:2-6 `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS = *`, `WEB_APP_PORT = 8000`, `WEB_APP_HOST = app`
- S/app/seldon_project/settings.py:28 `SECRET_KEY = os.environ.get("SECRET_KEY", "django-insecure-seldon-local-development-only-not-a-real-key"`; :79 `SELDON_LOG_LEVEL` (default INFO)
- S/env/.env.default:19-23 `DATABASE_HOST = db`, `DATABASE_PORT = 5432`, `DATABASE_NAME = seldon`, `DATABASE_USER = seldon`, `DATABASE_PASSWORD` (local-dev value); settings.py:49-57 reads the same five names
- S/env/.env.default:~26-27 `Credentials (USERNAME, PASSWORD, GROUP_ID, and Fink's BOOTSTRAP_SERVERS) go in env/.env.dev, never here.`
- S/env/.env.default:32-37 Fink: `SELDON_FINK_ENABLED = false`, `_ROLE = qualifying`, `_TOPICS = fink_most_likely_sn_lsst`, `_RELIABILITY_CUT`, `_SN_LIKE_THRESHOLD`, `_MAX_PARTITION_FETCH_BYTES`
- S/env/.env.default:41-47 Lasair: `SELDON_LASAIR_ENABLED = false`, `_BOOTSTRAP_SERVERS = lasair-lsst-kafka.lsst.ac.uk:9092`, `_GROUP_ID = seldon-service`, `_TOPICS = lasair_366c0efe0df`
- S/env/.env.default:51-56 Babamul: `_ENABLED = false`, `_ROLE = full_stream`, `_BOOTSTRAP_SERVERS = kaboom.caltech.edu:9093`, `_SECURITY_PROTOCOL = SASL_PLAINTEXT`, `_SASL_MECHANISM = SCRAM-SHA-512`, `_TOPICS = ^babamul\.lsst\..*`
- S/docs/guides/running-the-alert-consumer.md:64-66 `SELDON_FINK_BOOTSTRAP_SERVERS`, `SELDON_FINK_GROUP_ID`, `SELDON_FINK_USERNAME`; :72-74 `SELDON_BABAMUL_USERNAME`, `SELDON_BABAMUL_PASSWORD`, `SELDON_BABAMUL_GROUP_ID` (`<Babamul username>-seldon-consumer`)
- S/env/.env.default:71, 77, 95-99, 104 `SELDON_INTAKE_BATCH_SIZE = 100`, `SELDON_CONSUMER_PROCESSES = 1`, `SELDON_WORKER_BATCH_SIZE = 8`, `_POLL_SECONDS = 1.0`, `_ATTEMPTS = 3`, `_LEASE_SECONDS = 300`, `_RETRY_SECONDS = 60`, `SELDON_FORECASTER_REPLICAS = 1`
- Other env: `APP_VERSION`, `DEV_MODE`, `GUNICORN_WORKERS`, `SELDON_IMAGE` (.env.default:9), `SELDON_WORKER_PACKAGE`, `SELDON_WORKER_DIGEST` (override, "normally left unset")
- Files in S/docker/secrets/ (names only): babamul-seldon.env, gcp-seldon-consumer.json, hop-seldon-consumer.csv, lsst_credentials.yml. Grep for `docker/secrets|hop-seldon|gcp-seldon` outside docs/plans and docs/grounding/consumer-intake-throughput.md finds no consumer in compose or code.
- No hopskotch/Kafka-publish settings in SELDON compose or .env.default (SELDON only consumes brokers; `The service publishes forecasts` is STRATEGY.md:49 wording, no Hopskotch variable found).

## 3. SELDON: resources, model files, images
- S/docs/solutions/ml-runtime/seldon-cpu-viability.md:52 `Peak resident memory (VmHWM) is 1.6-1.8 GB per process. That bounds workers per container: budget about 2 GB each.`
- S/docs/guides/running-the-alert-consumer.md:130-132 `Each forecaster process holds its model, about 1.6 to 1.8 GB, and has a CPU limit equal to SELDON_TORCH_THREADS.`
- S/docs/solutions/ml-runtime/seldon-cpu-viability.md:47 `The 60-second bar is never crossed`; table row: padded batch of 8: 8 threads on 1 CPU 30.4 s, 1 thread 0.8 s, 2 CPUs/2 threads 0.5 s
- S/docs/solutions/ml-runtime/seldon-cpu-viability.md:57 `Under --cpus=1 the container still sees all 8 host cores, so torch sizes its intra-op pool to 8 threads... 15-40x slower`
- S/docs/guides/running-the-alert-consumer.md:~106-110 `one batched process is expected to take about 45 alerts a second. The intake target of 150 a second, with a margin, needs about four or five.` ; consumer `loads no model`
- S/docker/docker-compose.dev.yaml:30,52,79 `cpus: ${SELDON_TORCH_THREADS:-1}` on app, consumer, forecaster
- S/app/Dockerfile:3-10 `Two images from one file: service ... worker: the service plus exactly one model package, chosen by the MODEL_PACKAGE build argument`
- S/app/Dockerfile:25 `FROM python:3.13-slim AS base`; :39-41 `ARG TORCH_VERSION=2.9.0+cpu`, `LIGHTNING_VERSION=2.5.2`, `SELDON_CORE_REF=v1.2.0`
- S/app/Dockerfile:59-64 private repo via BuildKit secret: `RUN --mount=type=secret,id=gh_token,required=true ... pip install "seldon_core @ git+https://github.com/skai-institute/Transient-Foundation-Model.git@${SELDON_CORE_REF}"`
- S/app/Dockerfile:69-77 `COPY --from=packages ${MODEL_PACKAGE} /src/model` ... `pip wheel` ... `printf 'sha256:%s\n' ... > /opt/seldon/model/wheel.sha256`
- S/app/Dockerfile:82-91 `TORCH_COMPILE_DISABLE=1 MPLBACKEND=Agg OMP_NUM_THREADS=1 SELDON_TORCH_THREADS=1`; :101 `CMD ["python", "manage.py", "forecast_worker"]`; :113 service `CMD ["bash", "entrypoints/docker-entrypoint.app.sh"]`
- S/README.md:9 `with the checkpoint baked into the model's image: no GPU, no HPC allocation, no training data.`
- Checkpoint inside the package tree: S/packages/seldon-reference-model/src/seldon_reference_model/checkpoints/seldon-2.0-roman-elasticc/checkpoints/epoch=1086-val_loss=1.18.ckpt (+ hparams.yaml)
- S/docs/guides/plugging-in-a-model.md:~212-215 a model package must carry its checkpoint `or a stated way for the worker image to obtain them`
- S/docker/docker-compose.dev.yaml:10-16 `The private seldon_core repository is reached at build time through this secret (forecaster images only)... gh_token: environment: GH_BUILD_TOKEN`
- Image publishing today: S/.github/ does not exist; no workflow, registry, or push step found. Compose uses local tags `seldon-service:latest` and `seldon-forecaster-reference:latest`; dev compose `pull_policy: never` on consumer (:51).
- S/run/seldonctl:7-27,37-38 only profile `slim_dev`; `APP_VERSION="${APP_VERSION:-$(git describe --tags --always 2>/dev/null || echo local)}"`; `up` runs `docker compose ... up --build --remove-orphans`

## 4. SELDON: database
- S/docker/docker-compose.yml:68-86 `db: image: postgres:17`; env `POSTGRES_DB/USER/PASSWORD` from `${DATABASE_NAME}/${DATABASE_USER}/${DATABASE_PASSWORD}`; `volumes: - db-data:/var/lib/postgresql/data`; healthcheck `pg_isready -U "$${POSTGRES_USER}" -d "$${POSTGRES_DB}"` interval 5s retries 12
- S/docker/docker-compose.dev.yaml:107-108 `Postgres for forecasts and intake records. Its port is not published`
- Migrations: S/app/entrypoints/docker-entrypoint.consumer.sh:5-8 `# Several consumer replicas may start at once; the lock makes them migrate one after another.` `python manage.py migrate_locked` `exec python manage.py consume_alerts`
- S/docs/guides/plugging-in-a-model.md:379-381 `The consumer's entrypoint runs migrate_locked on start, so starting the new stack does it.`
- S/app/requirements.txt: `Django==5.2.6`, `gunicorn==23.0.0`, `psycopg[binary]==3.2.13`, `confluent-kafka==2.16.1`, `fastavro==1.13.1`, `pydantic==2.9.2`

## 5. Crossmatch GitOps: layout and conventions
- G/README.md:3-5 `GitOps repository for deploying the crossmatch-service to Kubernetes on Jetstream2 using ArgoCD.`
- G/README.md:20-21 DEV `crossmatch-dev.scimma.org` `k3s on Jetstream2`; PROD `crossmatch.scimma.org` `separate k3s on Jetstream2`
- G/README.md:23-25 `DEV and PROD are separate clusters with separate ArgoCD installations. Application names are unsuffixed in both`
- G/README.md:39-52 layout: `apps/` first-party Helm charts (crossmatch-service, dask, monitoring, oauth2-proxy), each `values.yaml (shared) + values-dev.yaml + values-prod.yaml`; `Chart.lock and charts/*.tgz are committed - ArgoCD cannot fetch deps at render time`; `argocd-apps/` `ALL applied by hand`; infra Apps `cert-manager, sealed-secrets, traefik, traefik-prod` use `source.chart` pinned upstream
- G/README.md:75-76 `ArgoCD pulls https://gitlab.com/ncsa-caps-rse/crossmatch-service-k8s-gitops.git`
- G/README.md:82-84 `DEV tracks HEAD; PROD tracks an immutable tag. A merge to main reaches DEV within minutes. PROD moves only when a prod-YYYY-MM-DD[-N] tag is cut`
- G/README.md:89-96 `Nothing under argocd-apps/ is delivered by the promotion tag. No Application sources that directory - there is no app-of-apps.` Editing/adding an Application `requires kubectl apply`
- G/README.md:98-101 `CI does not check values-prod.yaml. The env-contract job renders values.yaml + values-dev.yaml only.`
- G/README.md:103-109 `Sealed secrets are per-cluster.`; :111 `Tag rollback does not revert migrations.`
- G/argocd-apps/crossmatch-service-dev.yaml:9-15,17-18,24-29 `repoURL: https://gitlab.com/ncsa-caps-rse/crossmatch-service-k8s-gitops.git` `targetRevision: HEAD` `path: apps/crossmatch-service` `valueFiles: values.yaml, values-dev.yaml`; `namespace: crossmatch-service`; `syncPolicy: automated: prune: true selfHeal: true`, `CreateNamespace=true`
- G/argocd-apps/crossmatch-service-prod.yaml:16-17 `targetRevision: prod-2026-11-25-2` `path: apps/crossmatch-service`
- G/argocd-apps/cert-manager.yaml:8-15 `chart: cert-manager`, `repoURL: https://charts.jetstack.io`, `targetRevision: "v1.19.1"`, `crds: enabled: true`
- G/argocd-apps/sealed-secrets.yaml:9-16 `chart: sealed-secrets` `repoURL: https://bitnami.github.io/sealed-secrets` `targetRevision: "2.16.1"`, namespace `kube-system`
- G/argocd-apps/traefik.yaml:9-13,19-27 `chart: traefik` `targetRevision: "39.0.5"`, `deployment: kind: DaemonSet`, Service `type: ClusterIP` ("Must NOT be LoadBalancer: k3s servicelb would try to bind hostPort 80/443"); floating IP inline (dev-bootstrap-steps.md:196-198)
- G/apps/crossmatch-service/Chart.yaml:6-10 dependency `valkey` `2.1.x` from `https://groundhog2k.github.io/helm-charts/`
- G/apps/crossmatch-service/templates/ (list): backup-scripts-configmap, clusterissuer, cronjob-backup-restore-test, cronjob-backup, database, deployment-flower, deployment-web, _helpers, ingress, job-restore, local-kafka, middleware-oauth, middleware-ratelimit, sealedsecret-dev, sealedsecret-prod, service-flower, service-metrics, service-web, statefulset
- G/apps/crossmatch-service/values.yaml:7-13 `repo: registry.gitlab.com/ncsa-caps-rse/crossmatch-service-k8s-gitops` `Public image in the GitLab Container Registry (the gitops project's own registry)... Public package -> the cluster pulls anonymously, no pull secret.`
- G/apps/crossmatch-service/values-dev.yaml:4-11 `environment: dev`; `tag: "0.19.1"`; `imagePullPolicy: IfNotPresent` (`bump it in a reviewed commit to roll a new image`)
- G/apps/crossmatch-service/values-dev.yaml:13-16,21-22 `ingress: enabled: true host: crossmatch-dev.scimma.org clusterIssuer: letsencrypt-production`; `oauth2: enabled: true`
- G/apps/crossmatch-service/values.yaml:60-65 consumer resources `requests: cpu '500m' memory 100Mi` / `limits: cpu '2' memory 2Gi`; values-dev.yaml:46-50 `DEV consumer CPU requests: the chart default (500m each) over-reserves the two 4-CPU workers`, overridden to `100m`
- G/apps/crossmatch-service/values-dev.yaml:54-55 `DEV consumer group ids - distinct from prod so DEV does not join prod consumer groups.`
- G/apps/crossmatch-service/templates/clusterissuer.yaml:1-18 ClusterIssuer `acme-v02.api.letsencrypt.org`, `http01: ingress: ingressClassName: traefik`, `argocd.argoproj.io/sync-wave: "1"`
- G/apps/crossmatch-service/templates/middleware-oauth.yaml + values.yaml:30-46 oauth2-proxy gate: Traefik forwardAuth + errors + chain, `authUrl: http://oauth2-proxy.oauth2-proxy.svc.cluster.local:4180/oauth2/auth`, CILogon
- G/README.md:27-34 `/api` public; `/flower` behind CILogon gate; Grafana behind CILogon; `Prometheus and Alertmanager - no Ingress at all. Port-forward only.`
- Monitoring: G/apps/monitoring (`kube-prometheus-stack + our exporters, alerts, dashboards`, README.md:42); G/apps/monitoring/values.yaml:67 `storageClassName: cinder`

## 6. Crossmatch GitOps: database, storage, backups
- G/apps/crossmatch-service/templates/database.yaml:17-39 database is a plain Deployment, not an operator: `kind: Deployment`, `replicas: 1`, `strategy: type: Recreate`, `image: postgres:{{ .Values.database.imageTag | default "18.3" }}`; :23-24 `# Recreate: a single RWO Cinder PVC cannot be mounted by two pods during a rolling update.`
- G/apps/crossmatch-service/templates/database.yaml:52-55 `PGDATA is a subdirectory of the mount so the Cinder volume's lost+found at the mount root does not collide with initdb.`
- G/apps/crossmatch-service/values.yaml:563-583 `database: ... clusterName: "django-db"`, `storage: storageClass: ""` (`Empty string uses the cluster's default Cinder StorageClass`), `size: "200Gi"`; comment :578-582 `5Gi filled in ~21h of alert ingestion and Postgres crash-looped on a full volume`
- G/apps/crossmatch-service/templates/cronjob-backup.yaml:2-3 `# Nightly encrypted pg_dump to this cluster's prefix in the outside bucket.`; `kind: CronJob name: db-dump`, `timeZone: "Etc/UTC"`, `concurrencyPolicy: Forbid`, image `postgres:...` running `bash /scripts/dump.sh`
- G/apps/crossmatch-service/values.yaml:647 `schedule: "0 17 * * *"`; :661 `schedule: "0 19 * * 0"` (restore test); retention :629-632 `dailyDays: 7`, `weeklyDays: 28`
- G/apps/crossmatch-service/values-dev.yaml:112-122 `backup: prefix: "crossmatch-service/dev"`, `enabled: true`, `s3: endpoint: "https://umn1.osn.mghpcc.org"`, `bucket: "scimma-backup"`, `provider: "Ceph"`; restoreTest `volumeSize: "40Gi"`
- G/README.md (alerts table) `DjangoDbPvcNearFull | PVC under 15% free ... a full volume crash-looped Postgres in ~21h once`
- G/apps/crossmatch-service/values.yaml:668 restore volume `storageClass: "csi-cinder-sc-delete"`
- G/docs/disaster-recovery-runbook.md exists (rebuild from dump); not quoted.

## 7. Crossmatch GitOps: secrets and hopskotch/Kafka credentials
- G/docs/kubeseal-workflow.md:3-5 `Secrets are encrypted locally with kubeseal and only the encrypted YAML is committed; plaintext never enters git or CI.`
- G/docs/kubeseal-workflow.md:14-15 `kubeseal --controller-name sealed-secrets --controller-namespace kube-system --scope namespace-wide --format yaml < secret.yaml > sealedsecret.yaml`
- G/docs/kubeseal-workflow.md:28 `Run kubeseal locally, not in CI.`; :46 `No registry pull secret is needed: the image is a public GitLab package`
- G/apps/crossmatch-service/templates/sealedsecret-dev.yaml:1-9 (header) `Secret-key names are load-bearing and must match the chart's secretKeyRef: django: DJANGO_SECRET_KEY, DJANGO_SUPERUSER_PASSWORD / database: password / antares: ANTARES_API_KEY, ANTARES_API_SECRET / hopskotch: HOPSKOTCH_USERNAME, HOPSKOTCH_PASSWORD / gcp-pittgoogle: key.json, GOOGLE_CLOUD_PROJECT / tns: TNS_BOT_ID, TNS_BOT_NAME, TNS_BOT_API_KEY / babamul: BABAMUL_KAFKA_USERNAME, BABAMUL_KAFKA_PASSWORD`
- G/apps/crossmatch-service/templates/sealedsecret-dev.yaml:~11-12 gated `{{- if eq .Values.environment "dev" }}`; each `kind: SealedSecret` carries `sealedsecrets.bitnami.com/namespace-wide: "true"`; secrets: django, database, antares, hopskotch, gcp-pittgoogle, tns, babamul, backup
- G/docs/secret-inventory.md:26 `backup | S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, CRYPT_PASSPHRASE, CRYPT_SALT`; :1-4 `This file holds names and keys only, never values.`
- G/docs/secret-inventory.md `oauth2-proxy | client-secret, cookie-secret`; `grafana-admin | admin-user, admin-password`; `alertmanager-smtp | password`; `pg-exporter | password`
- G/docs/dev-bootstrap-steps.md:317-331 `Back up the sealed-secrets controller key` ... `-l sealedsecrets.bitnami.com/sealed-secrets-key=active` ... `store OUT OF BAND, do not commit`
- G/apps/crossmatch-service/values.yaml:515-519 `hopskotch: broker_url: "kafka://kafka.scimma.org" topic: "" username: "" password: ""`
- G/apps/crossmatch-service/values-dev.yaml:80-90 `Publish results to an in-cluster plaintext Kafka instead of the DEV Hopskotch service... the DEV hopskotch SealedSecret must be sealed with EMPTY HOPSKOTCH_USERNAME/HOPSKOTCH_PASSWORD - impl_hopskotch.py uses Stream(auth=False) when the username is empty.` `hopskotch: broker_url: "kafka://local-kafka:9092"` `topic: "crossmatch-test"`; `local_kafka: enabled: true replicas: 1`
- G/apps/crossmatch-service/templates/statefulset.yaml:84-96 initContainer `hopskotch-cred-guard`: `FATAL: HOPSKOTCH_USERNAME is empty on PROD; refusing to start the publisher (R12 fail-closed).`
- G/apps/crossmatch-service/values.yaml:125-127 babamul `Needs the 'babamul' secret (BABAMUL_KAFKA_USERNAME, BABAMUL_KAFKA_PASSWORD)`; :134 `kafka_server: "kaboom.caltech.edu:9093"`; :136 `Suffix; the consumer prefixes it with '<username>-' as Babamul requires.`
- G/README.md:104-107 `PROD ships deliberately invalid placeholder ciphertext until re-sealed, so dependent pods refuse to start rather than run unauthenticated.`

## 8. Crossmatch GitOps: CI and tag promotion
- G/.gitlab-ci.yml:1-3 `Render-diff guardrail: fail if the chart drifts from the application's deploy env-var contract. Static analysis only (helm template + diff) - no cluster access required.`
- G/.gitlab-ci.yml:5-10,15-17 one stage `validate`, job `env-contract`, `image: alpine:3.20`, `CONTRACT_REF: "e708796b..."` (pinned app-repo SHA), `APP_REPO: "https://github.com/scimma/crossmatch-service.git"`
- G/.gitlab-ci.yml:31-35 `python3 ci/check_env_contract.py --contract /tmp/app/deploy-contract.yaml --chart apps/crossmatch-service --values apps/crossmatch-service/values.yaml --values apps/crossmatch-service/values-dev.yaml`
- G/ci/ also holds `test_backup_scripts.sh`
- A/.github/workflows/build-image.yml:3-11 `Builds the crossmatch-service container image and publishes it to the GitLab Container Registry on semver release tags... Why GitLab and not GHCR: the scimma GitHub org denies the Actions GITHUB_TOKEN from pushing org packages (and forbids public GHCR packages). The image is a PUBLIC package in the gitops project's GitLab registry, so the Jetstream2 cluster pulls it anonymously - no pull secret.`
- A/.github/workflows/build-image.yml:13-16 `Required GitHub Actions secrets (a GitLab deploy token scoped write_registry...): GITLAB_REGISTRY_USER, GITLAB_REGISTRY_TOKEN`
- A/.github/workflows/build-image.yml:18-22 `on: push: tags: "v*.*.*"` ; `workflow_dispatch: {}   # manual run; produces a sha-<shortsha> tag only`
- A/.github/workflows/build-image.yml:34-37,45-49,54-64 `docker/login-action@v3 registry: registry.gitlab.com`; `images: registry.gitlab.com/ncsa-caps-rse/crossmatch-service-k8s-gitops`; tags `type=semver,pattern={{version}}`, `{{major}}.{{minor}}`, `type=sha`; `context: crossmatch`, `file: docker/Dockerfile`, `platforms: linux/amd64`, `push: true`
- A also has .github/workflows/test.yml and lock-drift.yml (not read).
- G/docs/dev-bootstrap-steps.md:411-441 `Releasing a new image (ongoing)`: 1 `git tag v0.1.0 && git push origin v0.1.0` (builds, pushes tags `0.1.0`, `0.1`, `latest`); 2 `Ensure the GitLab package is public`; 3 `Bump the pinned tag in values-dev.yaml ... Commit and push. ArgoCD syncs the changed manifest and rolls the deployment`
- G/docs/dev-bootstrap-steps.md:~440 `Because the tag is immutable and pullPolicy: IfNotPresent, a new image only deploys when this value changes - never silently. To roll back, set the tag to a prior released version and push.`
- G/docs/prod-promotion-runbook.md:123-128 `Image bumps (KTD5): Bumping common.image.tag in apps/crossmatch-service/values-prod.yaml ... takes effect only after the release tag advances`
- G/docs/dev-bootstrap-steps.md:223-224 prerequisite: `This must be a dedicated/fresh DEV cluster with only the section 0 base install - not the shared astrodash-dev cluster.`

## 9. DEV cluster bootstrap on Jetstream2 (G/docs/dev-bootstrap-steps.md)
- :3-4 `Bring up a fresh crossmatch-service DEV deployment on a Jetstream2 k3s cluster. Start from a bare k3s cluster: section 0 installs the pieces that live outside this repo, ArgoCD included.`
- :11-13 `## 0. Cluster base install (outside gitops) None of this is managed by ArgoCD, so redo it by hand on every new cluster`
- :27-28 `| Control (k3s server) | 1 x m3.small (2 vCPU / 6 GB) | 100 GB |` / `| Worker (k3s agent) | 3 x m3.quad (4 vCPU / 15 GB) | 150 GB each |`
- :33-34 `k3s v1.35.5+k3s1 on Ubuntu 22.04. Server flags: --disable traefik --tls-san <floating IP> (Traefik comes from ArgoCD).`
- :35-36 `One floating IP, on the control node. Traefik listens on hostPorts 80/443 on every node.`
- :37-38 `Security groups: 80 and 443 from anywhere (Let's Encrypt HTTP-01 needs it), 6443 and 22 from admin IPs only, all traffic between the cluster nodes.`
- :39-41 `Volume quota: the boot volumes, plus 200 GB for django-db-data, 10 GB for Prometheus and the weekly restore-test volume (40 GB on DEV, 60 GB on PROD).`
- :49-55 `Create a dedicated application credential for it` (Horizon `https://js2.jetstream-cloud.org`, name `<cluster name>-cinder-csi`); creates `secret/cloud-config`
- :90-96 `helm upgrade --install cinder-csi cpo/openstack-cinder-csi --version 2.36.0 -n kube-system --set secret.enabled=true --set secret.name=cloud-config`
- :100-102 `The chart creates csi-cinder-sc-delete and csi-cinder-sc-retain. The charts in this repo also need a default class named cinder ... and k3s's local-path must stop being the default`
- :107-118 StorageClass `cinder`: `is-default-class: "true"`, `provisioner: cinder.csi.openstack.org`, `reclaimPolicy: Retain`, `volumeBindingMode: WaitForFirstConsumer`, `allowVolumeExpansion: true`
- :161 `### 0.4 ArgoCD` (installed by hand; pods application-controller, applicationset-controller, dex-server, notifications-controller, redis, repo-server, server)
- :175-176 `### 0.5 CoreDNS rewrite: The in-cluster rewrite of the public host names to Traefik, which cert-manager's HTTP-01 self-check needs on Jetstream2.` ; `rewrite name crossmatch-dev.scimma.org traefik.traefik.svc.cluster.local`
- :228-231 `DNS: crossmatch-dev.scimma.org A record resolves to the cluster ingress, and inbound 80/443 is reachable from the public internet... If the cluster is campus/VPN-gated, TLS cannot be issued.`
- :239-248 `Register this repo with ArgoCD ... This git repo is public, so no deploy token or SSH key is required`; `argocd repo add https://gitlab.com/ncsa-caps-rse/crossmatch-service-k8s-gitops.git`
- :281-289 `## 2. Bootstrap cluster infrastructure`: `kubectl apply -f argocd-apps/sealed-secrets.yaml`, `.../traefik.yaml`, `.../cert-manager.yaml`; `Wait for all three to report Synced/Healthy`
- :340-376 steps 5-6: `kubectl apply -f argocd-apps/dask-dev.yaml` then `kubectl apply -f argocd-apps/crossmatch-service-dev.yaml`; `Cross-Application ordering (Dask before the app) is operational ... not an ArgoCD sync-wave`
- :195-197 `argocd-apps/traefik.yaml (DEV) and argocd-apps/traefik-prod.yaml (PROD) carry the floating IP inline.`
- G/README.md:20-21 table: `k3s on Jetstream2` (no Magnum/kubeadm/RKE2 in these docs; cluster is k3s on OpenStack instances). Last redone `2026-11-28, when DEV moved to the PHY260484 allocation` (dev-bootstrap-steps.md:8-9).
- G/docs/solutions/ names (README.md): `architecture-patterns/jetstream2-traefik-cert-manager-le-hairpin-nat.md`, `performance-issues/control-plane-diskpressure-undersized-cinder-boot-volume.md`

## 10. Comparison repos
- /mnt/pophome/CAPS/SCiMMA/SELDON/seldon-k8s-gitops: `git log` -> `your current branch 'main' does not have any commits yet`; remote `origin git@gitlab.com:ncsa-caps-rse/seldon-k8s-gitops.git`; only `.git` present (no apps/, argocd-apps/, ci/, docs/, CLAUDE.local.md).
- /mnt/pophome/CAPS/SCiMMA/DASH/astrodash-k8s-gitops top level: `apps` (astrodash, monitoring), `argocd-apps` (astrodash-dev, astrodash-prod, cert-manager, monitoring-dev, monitoring-prod, sealed-secrets, traefik), `ci`, `CLAUDE.local.md`, `docs`, `infrastructure`, `README.md`, `LICENSE` (a `kubeconfig.dev` file also present; not read).
- G/ crossmatch top level: `apps argocd-apps ci CLAUDE.local.md CONCEPTS.md docs infrastructure (empty) LICENSE README.md .gitlab-ci.yml`; G/CONCEPTS.md is an alert-lifecycle glossary (37 lines).
- G/docs/brainstorms/2026-06-23-dev-dask-deployment-requirements.md; G/docs/plans/{2026-06-23-001-feat-dev-dask-deployment-plan, 2026-07-14-001-feat-prod-gitops-deployment-plan, 2026-07-21-001-docs-readme-operational-handoff-plan}.md
- G/CLAUDE.local.md:1-12 machine-account remotes: `bot -> https://gitlab.com/skoranda-agent/crossmatch-service-k8s-gitops.git`, `upstream -> git@gitlab.com:ncsa-caps-rse/crossmatch-service-k8s-gitops.git` (`ArgoCD watches its main`).
