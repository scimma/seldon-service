---
title: A hold-writers migration window on DEV - releasing the hold resumes the nightly dump, and the retain copy can stay in the cluster
date: 2026-12-22
last_updated: 2026-12-22
category: integration-issues
module: dev-cluster
problem_type: workflow_issue
component: infrastructure
severity: medium
applies_when:
  - "A release's migrations run in a hold-writers window (holdWriters true, a pre-window dump, then image.tag and holdWriters false in one change)"
  - "Planning when such a window may start or end relative to the 17:00 UTC nightly dump"
  - "Copying a dump from daily/ to retained/ in the DEV backup bucket"
tags: [dev-cluster, migration, hold-writers, db-dump, backup, retained, rclone, cronjob, gitops]
---

# A hold-writers migration window on DEV - releasing the hold resumes the nightly dump, and the retain copy can stay in the cluster

## Context

The 0.7.0 switch-over (scimma/seldon-service#67, CHANGELOG `### Migration` for 0.7.0) followed the hold-writers pattern: ncsa-caps-rse/seldon-k8s-gitops!28 set `holdWriters: true`, a manual `db-dump` Job took the pre-window dump, the dump was copied to the backup bucket's `retained/` prefix, and !29 set `image.tag` and `holdWriters: false` together so the consumer applied the migrations on start.

The window was planned to end "well before 16:00 UTC because of the 17:00 backup". That reasoning was wrong in both directions:

- While writers are held, the `db-dump` CronJob is suspended (`suspend: {{ .Values.holdWriters }}` in `apps/seldon-service/templates/cronjob-backup.yaml` of ncsa-caps-rse/seldon-k8s-gitops, as for `nights-summary`, `release-light-curves` and `db-restore-test`). A window that is still held at 17:00 does not collide with the nightly dump while it stays held. The CronJob also sets `startingDeadlineSeconds: 3600`, and Kubernetes starts a run missed while suspended as soon as the CronJob is un-suspended within that deadline, so the 17:00 dump is skipped only when the hold is released after 18:00 UTC.
- Releasing the hold un-suspends every CronJob in the same sync that starts the consumer's migrations. The hold was released at 16:53 UTC, the conversion ran 16:56 to 17:21, and the nightly dump started at 17:00 inside it. Dump `20261222T170002Z` therefore holds a half-converted database (0014 applied, 0015 part-way).

The same sync also started a `nights-summary` run on the new image before 0014 was applied; it failed on a missing column (scimma/seldon-service#69, fixed in #70 so scheduled commands skip while migrations are pending).

## Guidance

**Time the release of the hold, not the hold.** The risk is a migration still running when 17:00 UTC arrives after the hold is released. Either release the hold early enough that the migrations finish before 17:00 (allow about twice the workstation rehearsal time: 0.7.0 took 12 min on the workstation and 25 min on DEV, whose DB pod is limited to 2 CPUs), or release it after 18:00 UTC, once the missed 17:00 run is past its one-hour starting deadline, and accept that day's skipped nightly dump, which the pre-window dump replaces. Releasing between 17:00 and 18:00 starts the missed dump at once, inside the migrations. A held window that runs past 17:00 is fine as long as the release waits for that deadline.

**For rollback, use the pre-window dump in `retained/`,** never a nightly dump taken the same evening without checking when it ran against the consumer's `Applying ...` and `... OK` log lines. A mid-conversion dump would still restore (a resumable conversion migration continues where it stopped), but it is not the pre-migration state a rollback needs.

**Copy the dump to `retained/` inside the cluster.** Step 4 of `docs/cutover-from-workstation.md` in ncsa-caps-rse/seldon-k8s-gitops has the operator type the OSN keys and crypt passphrase and salt into a local shell. On DEV, a one-off Job built from the `db-dump` CronJob's own job template gets the same image, rclone init container and `backup` Secret references, so no secret value leaves the cluster:

```bash
TS=<timestamp from the manual dump's "dump complete" line>
kubectl -n seldon-service get cronjob db-dump -o json | jq --arg ts "$TS" '
  {apiVersion: "batch/v1", kind: "Job",
   metadata: {name: ("retain-dump-" + ($ts | ascii_downcase)), namespace: "seldon-service"},
   spec: (.spec.jobTemplate.spec
     | .backoffLimit = 0 | .ttlSecondsAfterFinished = 86400
     | .template.metadata.labels = {"app": "retain-dump"}
     | .template.spec.containers[0].name = "retain"
     | .template.spec.containers[0].env += [{name: "TS", value: $ts}]
     | .template.spec.containers[0].command = ["bash", "-c",
         "source /scripts/common.sh; setup_remotes; for e in dump manifest.json; do \"$RCLONE\" copyto \"crypt:daily/${TS}.${e}\" \"crypt:retained/${TS}.${e}\"; done; \"$RCLONE\" lsl crypt:retained/ | grep \"$TS\"; \"$RCLONE\" cat \"crypt:retained/${TS}.manifest.json\""])}' \
  | kubectl create -f -
kubectl -n seldon-service wait --for=condition=complete job/retain-dump-<ts-lowercase> --timeout=30m
kubectl -n seldon-service logs job/retain-dump-<ts-lowercase> -c retain
# expect: <TS>.dump and <TS>.manifest.json listed, then the manifest read back
```

`setup_remotes` (in the `backup-scripts` ConfigMap's `common.sh`) builds the `s3` and `crypt` remotes from the `BACKUP_*` environment the template already carries. The 0.7.0 copy of a 6.0 GB dump took about a minute. It changes cluster state, so it needs the maintainer's go-ahead like any other `kubectl create`.

## Why This Matters

A rollback after a migration that drops data (0.7.0's 0016 dropped the link table) depends on having the pre-migration state. A wrong belief about when the nightly dump runs can leave the most recent dump half-converted, and typing bucket and crypt secrets into a workstation shell is an avoidable exposure when the cluster already holds them.

## When to Apply

Every future release whose CHANGELOG asks for a hold-writers window on DEV, and production once it runs the same chart. Re-check the CronJob schedules and their `suspend` wiring in the gitops chart first; this note describes them as of ncsa-caps-rse/seldon-k8s-gitops!30.

## Related

- scimma/seldon-service#67 (the 0.7.0 storage change and its rehearsal numbers), #69 and #70 (scheduled commands during migrations)
- `docs/solutions/integration-issues/cinder-volume-resize-needs-reattach-and-resize2fs.md` (the other DEV operations learning)
