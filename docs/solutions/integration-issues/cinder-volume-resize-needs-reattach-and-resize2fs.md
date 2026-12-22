---
title: Growing an in-use Cinder volume on DEV - Kubernetes reports the new size but Postgres keeps the old one
date: 2026-12-22
category: integration-issues
module: dev-cluster
problem_type: integration_issue
component: infrastructure
symptoms:
  - "The PVC's status.capacity shows the new size and its FileSystemResizePending condition clears, but df inside the pod still shows the old size"
  - "The Cinder CSI node plugin logs \"Device /dev/sdb resized successfully\" although nothing grew"
  - "/sys/block/sdb/size inside the pod still holds the old sector count"
  - PersistentVolumeLow and KubePersistentVolumeFillingUp keep firing after the resize
root_cause: missing_workflow_step
resolution_type: environment_setup
severity: high
tags: [cinder, csi, pvc, volume-expansion, resize2fs, postgres, openstack, dev-cluster]
---

# Growing an in-use Cinder volume on DEV - Kubernetes reports the new size but Postgres keeps the old one

## Problem

On 2026-12-22 the DEV database volume `seldon-db-data` was raised from 50Gi to 150Gi by
changing `database.storage.size` in the gitops repo's `apps/seldon-service/values.yaml`
(ncsa-caps-rse/seldon-k8s-gitops!25). Kubernetes reported the claim at 150Gi, but the VM
running Postgres kept seeing a 50 GiB disk. The volume was 87% full at the time
(scimma/seldon-service#62), so the resize that looked finished bought no space at all.

## Symptoms

- About a minute after the ArgoCD sync, `kubectl get pvc seldon-db-data` showed
  `spec.resources.requests.storage` and `status.capacity.storage` both at 150Gi. The
  `Resizing` and `FileSystemResizePending` conditions appeared and then cleared, and the
  event `FileSystemResizeSuccessful` was recorded.
- The Cinder CSI node plugin (`cinder-csi-plugin` v1.36.0) logged
  `Device /dev/sdb resized successfully`.
- Inside the `seldon-db` pod, `df -h /var/lib/postgresql/data` still showed `49G` at 87%,
  and `/sys/block/sdb/size` was `104857600` sectors (exactly 50 GiB).
- The volume alerts kept firing.

## What Didn't Work

- **Trusting the claim's status.** `status.capacity` and the success event only mean
  that Cinder grew the volume and that the plugin ran a filesystem grow. The grow ran
  against a device the kernel still saw as 50 GiB, so it had nothing to add.
- **A SCSI rescan on the node.** From a `kubectl debug node/<node> --profile=sysadmin`
  pod, `echo 1 > /sys/block/sdb/device/rescan` left the disk at 50G. The hypervisor
  itself was still presenting the old size to the VM, so no rescan inside the VM could
  find more.
- **`kubectl rollout restart deploy/seldon-db`.** The new pod landed on the same worker
  in 13 s, and the volume's `VolumeAttachment` (created 2026-12-06) was kept, so the
  volume never detached and the VM never re-read its size.

## Solution

Force a detach and re-attach by moving the pod to the other worker, then grow the
filesystem by hand:

```bash
export KUBECONFIG=<DEV kubeconfig>

# 1. Move Postgres off its current worker; cordon stops scheduling there, evicts nothing.
kubectl -n seldon-service get pods -o wide | grep seldon-db   # note the node
kubectl cordon <current-worker>
kubectl -n seldon-service rollout restart deploy/seldon-db
kubectl -n seldon-service rollout status deploy/seldon-db
kubectl uncordon <current-worker>

# 2. The new VM sees the full disk, but the filesystem is still the old size.
kubectl -n seldon-service exec deploy/seldon-db -- sh -c 'cat /sys/block/sdb/size; df -h /var/lib/postgresql/data'

# 3. Grow ext4 online from a debug pod on the new worker. Check the device first:
#    /dev/disk/by-id has scsi-0QEMU_QEMU_HARDDISK_<cinder volume id> -> ../../sdb
#    (the volume id is the PV's spec.csi.volumeHandle).
kubectl debug node/<new-worker> -n kube-system --profile=sysadmin --image=busybox:1.36 -- sleep 600
kubectl -n kube-system exec <debug-pod> -- chroot /host sh -c 'ls -l /dev/disk/by-id/ | grep <volume id prefix>; lsblk /dev/sdb'
kubectl -n kube-system exec <debug-pod> -- chroot /host resize2fs /dev/sdb
kubectl -n kube-system delete pod <debug-pod>
```

On 2026-12-22 the move took 19 s (10:41:33 to 10:41:52 UTC), with Postgres down for
about that long. The new worker saw `314572800` sectors (150 GiB). `resize2fs` reported
`on-line resizing required ... now 39321600 (4k) blocks long`, and `df` then showed
148G at 29%. The consumer retried its database connection and recovered without a
restart. Both forecasters restarted once per database restart.

## Why This Works

Cinder grew the volume while it was attached, but the hypervisor did not pass the new
size to the running VM. Some OpenStack clouds don't support growing an attached volume.
That this cloud is one of them is this session's inference, since we have no OpenStack
access to confirm it. Re-attaching makes the hypervisor present the volume at its
current size. The CSI plugin's filesystem grow had already been recorded as done, so it
did not run again on the new attach, and `resize2fs` had to be run by hand. Growing a
mounted ext4 filesystem is supported and does not stop Postgres.

## Prevention

- After any PVC resize on DEV, check the size the pod actually sees
  (`df` and `/sys/block/<dev>/size` inside the pod), not the claim's status.
- Plan every database volume resize as including one Postgres move between workers:
  a short outage, best done in the Chilean daytime when intake is light.
- When raising `database.storage.size`, raise `backup.restoreTest.volumeSize` with it,
  so the weekly restore test still fits a full restore.
- Scaling `seldon-db` to 0 and back is not a reliable way to force the detach: ArgoCD's
  `selfHeal` restores the replica count, possibly on the same worker before the volume
  detaches. This is untested, reasoned from the Application's sync policy.

## Related Issues

- scimma/seldon-service#62 - why the volume was filling (per-delivery light-curve links).
- ncsa-caps-rse/seldon-k8s-gitops!25 - the 50Gi to 150Gi change.
