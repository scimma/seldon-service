---
title: Delivery Point Storage - Plan
type: fix
date: 2026-12-22
topic: delivery-point-storage
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
deepened: 2026-12-22
---

# Delivery Point Storage - Plan

## Goal Capsule

- **Objective:** SELDON's database stops outgrowing its storage. DEV and production each run on a 150Gi database volume without new allocation, and every forecast still uses exactly the light curve its alert carried.
- **Means:** each delivery records its alert's point set as one compact value instead of one row per point, and an owed or missed detection's set is released once its object leaves the forecasting window.
- **Product authority:** the maintainer. This plan covers scimma/seldon-service#62. scimma/seldon-service#58 (intake speed on long light curves) is a check here, not active scope.
- **Execution profile:** one pull request on scimma/seldon-service (U1-U9), released and switched over on DEV in one hold-writers window (KTD7), then one merge request on ncsa-caps-rse/seldon-k8s-gitops for the retention CronJob (U10). Deep plan; data migration.
- **Stop conditions:** stop and ask the maintainer if the conversion's parity check fails on a restored copy, if the rehearsed window is longer than about an hour, or if research during implementation shows a delivery can name points in a way KTD2 does not cover.
- **Who finishes:** Claude implements, opens the PR from the `bot` remote and the gitops MR; the maintainer merges, tags the release and approves the window; Claude runs the DEV checks in the Verification Contract with read-only kubectl.
- **Open blockers:** none. The two merge approvals are recorded under Outstanding Questions.

---

## Product Contract

### Summary

Each delivery keeps the exact set of points its alert carried as one compact value, so a long alert costs one write instead of hundreds. A detection's set is kept only while its object can still be forecast: through the 7-day pending hold as today, and for an owed or missed detection until its object leaves the forecasting window and any outcome still due or being retried has settled. After that, the packets stored with its products are the record.

### Problem Frame

On 2026-12-22 the DEV database volume reached 87% of 50Gi and had to be grown to 150Gi in an unplanned resize. Of the database's 41 GB, 35 GB is the table that records which light-curve points each delivery's alert carried. It holds one row per point per delivery, about 174 bytes each with its indexes.

The table grows with deliveries times light-curve length. Every alert re-sends the object's history. One Babamul object on DEV had 469 stored points and 72 deliveries holding about 31,000 rows. Babamul light curves went from about 12 to 400-800 points per alert this month. Pending deliveries leave after the 7-day hold, but owed deliveries never leave: about 111k of them hold 32M rows today and grow with every qualified object.

The volume comes out of a shared 5 TB allocation across the maintainer's projects, which is being used faster than planned. The same per-point writes also add to intake cost on long alerts (#58).

```mermaid
flowchart TB
  subgraph Today
    D1[Delivery] -->|one row per point, about 400 for a long alert| P1[Light-curve points]
  end
  subgraph Proposed
    D2[Delivery with its point set as one compact value] -.->|names| P2[Light-curve points]
  end
```

### Key Decisions

- **The intake plan's exact-light-curve rule stays.** A forecast uses exactly the points the alert carried, with nothing added (R7 of `docs/plans/2026-11-12-0629-feat-alert-intake-and-filtering-plan.md`). Governs R1, R2. (session-settled: user-directed — chosen over relaxing that rule to the object's stored points up to the detection: the exact alert light curve stays the forecasting rule)
- **A compact per-delivery record (approach A).** It is the same data in a smaller form, so the forecast path reads the same set; only the pending sweep's cleanup of unreferenced points has to be rewritten against it. Governs R2, R3, R8. (session-settled: user-approved — chosen over recording each alert's set relative to an earlier delivery and over keeping sets only for each detection's earliest delivery: those save more but risk the exact light curve or change what a delivery records)
- **An owed or missed detection's set lasts only while its object can be forecast.** The science window is from an object's first few detections until about 100 days after its peak; a set an outcome still being retried needs stays until it settles. Governs R4, R5, R6, R7. (session-settled: user-directed — chosen over keeping owed sets permanently: a later model release forecasts only objects still in their window)
- **Stop growth; keep the 150Gi volume.** A Cinder claim cannot shrink, and reclaiming the already-allocated 100Gi is not part of this work. (session-settled: user-directed — chosen over moving the database to a new, smaller volume)
- **The same design must hold production on a 150Gi volume.** Governs R10. (session-settled: user-directed — chosen over a fixed storage ceiling or a multiple of today's busiest night)
- **Science comes first.** No part of forecasting, the exact light curve or intake latency is traded for storage. If the science needs more than 5 TB, the maintainer will find it. Governs R9.
- **#62 is the scope and #58 is a check.** Governs R9. (session-settled: user-approved — chosen over owning #58 end to end and over ignoring intake speed: the storage fix is pressing and its effect on #58 is unmeasured)

### Requirements

**Exact light curve**

- R1. A forecast for an owed detection is built from exactly the points its earliest-received delivery carried: the same points, in the same packet, as before this change.
- R2. Each delivery records exactly which stored points its alert carried, at a cost of one write per delivery rather than one per point.

**Retention**

- R3. A pending detection's delivery point sets are kept through the pending hold and discarded with the detection, as today. A discard deletes an object's light-curve points only when it deletes the object itself, and never deletes a point another object's kept set names; a released set never causes a point to be deleted.
- R4. An owed or missed detection's delivery point sets are released once its object leaves the forecasting window, judged by a stand-in for "about 100 days after peak" that planning proposes (KTD5) and the maintainer approves.
- R5. An owed detection keeps its sets past the window while any outcome for it is still due or being retried.
- R6. Releasing a set removes only that set: the detection, its deliveries and their times, its outcomes, the packets stored with its products, and the object's light-curve points all stay.
- R7. A detection whose sets were released is not forecast again: a later model release, or a head enabled with a past effective time, gets no claim for it rather than a forecast from a partial light curve.

**Existing data**

- R8. Every delivery whose set is still kept when this ships is carried into the new form, so no pending or owed detection loses its exact light curve.

**Intake and capacity**

- R9. Per-alert intake cost on long light curves is no worse than before the change, measured before and after on DEV, with the result recorded on #58.
- R10. Over a horizon the maintainer approves, the whole database stays within a 150Gi volume with room to spare, including the product packets and light-curve points that are kept for good: at DEV's busiest observed rate (the 2026-12-18 night repeated) for DEV, and at production's expected rate for production.

### Acceptance Examples

- AE1. **Covers R1, R8.** Given an owed detection whose delivery was recorded before the change, when a worker claims it after the change, then its packet is identical to the packet built before the change.
- AE2. **Covers R4, R5.** Given an owed detection whose object has left the window but which has an outcome still being retried, when retention runs, then its set is kept until the retry settles, and released on a later run.
- AE3. **Covers R6, R7.** Given an owed detection whose set was released, when a new model deployment is enabled with an effective time before the detection became owed, then no claim is created for it, and its existing products and their packets are unchanged.
- AE4. **Covers R3.** Given a pending detection of an object that never qualified, when the 7-day hold ends, then the detection, its deliveries and their sets are discarded as today.

### Success Criteria

- The table that records delivery point sets on DEV shrinks by roughly an order of magnitude after conversion, and its size levels off rather than growing with owed detections.
- A sample of owed detections rebuilds the same packets before and after conversion.

### Scope Boundaries

- Reclaiming the 100Gi already allocated to `seldon-db-data`, or the restore-test scratch size, by moving to a smaller volume.
- Trimming the light-curve points themselves: the object page and forecast accuracy read them.
- The rest of #58, most likely the per-alert read of all of an object's stored points. That stays its own work, informed by R9's measurement.
- Recording each alert's set relative to an earlier delivery, and keeping sets only for each detection's earliest delivery. These come back only if R10's measured footprint calls for them.
- Changing the 7-day pending hold.
- Reducing the storage of the packets kept with each product: its own work in scimma/seldon-service#66, needed if R10's projection shows 150Gi exceeded within the horizon.

### Dependencies / Assumptions

- Only a product keeps the packet it was computed from. Refusals and service-side failures keep none. Once a set is released, a refusal or failure for that detection can no longer be traced to its exact input; this is accepted.
- The service does not know when an object peaks, so R4's stand-in is a proxy (KTD5).
- A detection past the window with no claim yet, such as one a model enabled later would reach through a past effective time, counts as settled for R5 and is released; R7 then keeps it unforecast.
- An old detection reaches a later deployment only through a past effective time (`model_heads --from`, or the replay command); a default enablement does not reach back.

### Outstanding Questions

**Gates on merging (answered by the maintainer on 2026-12-22)**

- KTD5's stand-in is approved with its default of 150 days.
- R10's horizon is 1 year. At December 2026's average, stored product packets alone add about 110 GB a year on DEV, and at the busiest observed rate they fill 150Gi in about 4-5 months, so the projection (U9) is expected to show the product-packet follow-up, scimma/seldon-service#66, is needed within that horizon.

### Sources / Research

- Grounding dossier: `docs/grounding/delivery-point-storage.md` (models, writers and readers, retention, issue texts).
- The original decision: `docs/plans/2026-11-12-0629-feat-alert-intake-and-filtering-plan.md`, R7 (line 78) and KTD8 (line 218).
- Writers and readers: `_record_delivery`, `_stored_points`, `_rebuilt_delivery`, `owed_packet` and `sweep_pending` in `app/seldon/intake/engine.py`; `ensure_claims` in `app/seldon/forecasting/store.py`; the forecasting worker in `app/seldon/forecasting/worker.py`; `Product.light_curve` in `app/seldon/models.py`.
- Diagnosis and figures: scimma/seldon-service#62 and #58.
- The 2026-12-22 resize: `docs/solutions/integration-issues/cinder-volume-resize-needs-reattach-and-resize2fs.md`.
- Learnings that shape the units: `docs/solutions/broker-intake/consumer-housekeeping-for-derived-data-must-not-stop-intake.md`, `docs/solutions/broker-intake/consumer-upserts-need-their-own-atomic-block.md`, `docs/solutions/broker-intake/consumer-tests-need-a-fixed-clock.md`, `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md`.
- Migration precedent: `app/seldon/migrations/0006_copy_outcomes.py`, `0007_detection_owed_states.py`, `0008_drop_legacy_outcomes.py` (idempotent set-based `RunSQL`, lock before drop); `app/seldon/tests/test_migrations.py` (migrate back, seed, migrate forward).
- External guidance on bigint[] storage, ANY lookups, GIN write cost and expand/contract migration: PostgreSQL 17 docs on TOAST (https://www.postgresql.org/docs/17/storage-toast.html), GIN (https://www.postgresql.org/docs/17/gin.html) and explicit locking (https://www.postgresql.org/docs/17/explicit-locking.html); Django 5.2 `ArrayField` (https://docs.djangoproject.com/en/5.2/ref/contrib/postgres/fields/) and migration operations (https://docs.djangoproject.com/en/5.2/ref/migration-operations/).

**Product Contract preservation:** changed R3 (a discard deletes an object's points only with the object, per KTD3) and R4 (missed detections released too), both approved in the planning synthesis; Outstanding Questions resolved in place by KTD1-KTD9, leaving two merge gates.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **A delivery's point set is a sorted `bigint[]` column on the delivery row, NOT NULL once converted, with default pglz compression and no GIN index.** It costs about 8 bytes per point before compression, against about 174 bytes per link row today, and an intake write becomes part of the delivery's one insert. A GIN index made inserts about 17 times slower in a synthetic test and is not needed, because no query searches inside the arrays (KTD2, KTD3). Instantiates the approach-A Key Decision; governs R2, R8. (session-settled: user-approved — chosen over recording each alert's set relative to an earlier delivery and over keeping sets only for each detection's earliest delivery: those save more but risk the exact light curve or change what a delivery records)
- KTD2. **Points of another object are also recorded as foreign-keyed rows in a narrow cross-object table.** A delivery can name a point stored under a different object, because `_stored_points` matches existing points by `diaSourceId` across objects (`test_same_light_curve_point_from_two_processes`). "Another object" means the point's `dia_object_id` differs from that of the object the delivery's detection belongs to, in intake and conversion alike. These rows keep database-enforced protection (`PROTECT` on the point) for the only references that cross objects, so every other reference check stays inside one object. Governs R3, R8.
- KTD3. **The sweep deletes an object's points only when it deletes the object, and keeps any point a cross-object row names.** Same-object references need no scan: intake and the sweep both hold the object's row lock (`select_for_update` in `_process` and `sweep_pending`), so a point cannot gain a same-object reference while its object is being deleted. A qualified object keeps the few points only discarded alerts carried, which today are deleted. Governs R3, R6.
- KTD4. **Release stamps a nullable `light_curve_released_at` on the detection, empties its deliveries' arrays and deletes their cross-object rows.** A marker, not a new detection state: `state` drives `ensure_claims`, the Nights figures and fingerprints (`COVERED_STATES` in `app/seldon/read/nights.py`) and metrics, which must not change. A later delivery of a released detection stores an empty array and no cross-object rows. Governs R4, R6, R7.
- KTD5. **The window stand-in is the object's qualifying detection being observed at least `RELEASE_AFTER_DAYS` (default 150) before the caller's "now", compared in MJD, and the detection itself having been owed, or for a missed one first delivered, at least `PENDING_HOLD` (7 days) before "now".** The second condition gives live deployments time to claim a newly owed detection of an old object, including across a forecaster outage or a model switch-over. It approximates first detections to about 100 days after peak, needs no peak, and fires for objects alerted continually, which "time since the last detection" never would. A missed detection on an object that never qualified does not exist (the sweep discards it), so missed detections use the same object rule. "Now" comes from the caller's clock, so a replay on an old recording does not release sets before its forecasters run. Governs R4. Approved by the maintainer (Outstanding Questions).
- KTD6. **R5 counts only due claims of live (not retired) deployments; product, refusal and failure count as settled.** A retired deployment's due claims never settle (`worker.py` claims nothing for it), so counting them would keep sets for ever. Governs R5.
- KTD7. **The switch happens in one release during a hold-writers window, with conversion, parity check and removal of the link table inside the migrations.** Under `holdWriters` the consumer and forecasters are scaled to 0 and CronJobs suspended (gitops `_helpers.yaml`), so a long migration cannot stall intake and no old and new code run together. Putting the conversion in migrations also converts replay databases, restored backups and production on their first migrate. Governs R8. (session-settled: user-directed — chosen over three releases with dual writes and a background conversion: fewer states and one PR, at the cost of delaying intake for the window)
- KTD8. **Release and claim creation are serialized by one advisory lock: `ensure_claims` takes it shared, each release transaction takes it exclusive.** Without it, `ensure_claims`'s single `INSERT ... SELECT` can read a detection as unreleased while a release commits, and create a claim that then fails three times. Governs R7.
- KTD9. **Retention runs as a time-capped management command on a CronJob, shaped like `summarize_nights`.** It has its own non-blocking session lock, one object per transaction under the object's row lock, a re-check of every condition after taking the lock, and a cap clock that starts after the scan. It writes intake-owned state and a large first run, which the consumer-housekeeping learning places outside the consumer loop. On DEV the first live releases come about 150 days after intake began (mid-April to May 2027); the first large run is rehearsed on a restored copy (U7). It exits with an error while migrations are unapplied, as `summarize_nights` does for a missing table. Governs R4, R5.

### High-Level Technical Design

Lifecycle of one delivery's point set after this change:

```mermaid
stateDiagram-v2
  [*] --> Kept: intake stores the delivery with its sorted point ids (and cross-object rows)
  [*] --> Empty: intake stores a late delivery of a released detection
  Kept --> Discarded: sweep, pending detection 7 days after first delivery, object never owed it
  Kept --> Kept: detection becomes owed or missed
  Kept --> Released: retention, object past the window and no live due claim
  Released --> Empty: array emptied, cross-object rows deleted, detection marked released
  Discarded --> [*]: delivery deleted; object's points deleted only with the object
```

The switch-over on DEV, in one window:

```mermaid
sequenceDiagram
  participant M as Maintainer (gitops)
  participant K as Cluster
  participant DB as Postgres
  M->>K: holdWriters true (consumer and forecasters to 0, CronJobs suspended)
  M->>K: run the db-dump Job on demand and wait for it to finish
  M->>K: image tag to the new release, holdWriters false
  K->>DB: consumer runs migrate_locked: add column, table, marker
  K->>DB: convert every delivery's links in batches, write cross-object rows
  K->>DB: parity check (migration fails on any mismatch)
  K->>DB: drop the link table, set the column NOT NULL
  K->>K: consumer starts consuming; forecasters start once no migration is unapplied
  M->>K: gitops MR adds the retention CronJob (U10)
```

### Assumptions

- The conversion of about 600k deliveries and 215M link rows takes tens of minutes on DEV. U2 rehearses it on a restored copy before the window is scheduled.
- Equal-time points in one packet are rare enough that a deterministic order (U4) reproduces today's packets; AE1's check confirms it on DEV data.
- Points of an object that is deleted while another object's kept set still names them stay behind after that set goes. This leak is a handful of rows and is not cleaned up.

### System-Wide Impact

- **Readers that stay unchanged:** latency figures, broker last-delivery metrics, the object page and the comparison read delivery rows' times and brokers or an object's points, never a delivery's set, so they keep working as long as KTD3 and KTD4 hold.
- **Readers that change (U6):** the coverage figures behind the Nights page and stored night summaries (`_outcomes_by_head` in `app/seldon/read/nights.py`) and the oldest-unclaimed gauge (`_oldest_unclaimed` in `app/seldon/metrics.py`) infer "due" for an owed detection with no claim; without a change they would count a released detection as due for ever after a backdated head.
- **Replay databases and restored backups:** they migrate on first start, so U2's conversion runs there too; a replay database is small enough for that to be quick.
- **Backups:** the nightly dump and the weekly restore test shrink by about 33 GB once the link table is gone; the restore-test scratch volume (160Gi) needs no change.
- **Production:** it gets the same window procedure from the CHANGELOG `### Migration` section when it is first deployed.
- **#63 (the hourly sweep stall):** the sweep stops running its link-table delete, which may shorten the stall; this plan measures that but does not depend on it.

### Risks and Rollback

- **Rollback after the window needs a restore.** Once 0016 drops the link table, the previous image cannot run against the database. Mitigation: take the manual dump only after writers are held (the db-dump CronJob can be run on demand while suspended), so it contains everything Kafka will not redeliver, and keep it until DEV has run a full night cleanly. The restore Job refuses a database that has tables, so rolling back means: hold writers, drop and recreate the `seldon` database (the one destructive step, run and approved by the maintainer), set `restore.dumpPath` to the pre-window dump for one sync, then revert the image tag and clear `dumpPath` in the change that releases the hold. U9 writes these as copy-paste steps.
- **CronJobs resume while migrations run.** Releasing the hold restarts the backup and nights-summary CronJobs, and a dump started mid-conversion would hold locks that 0016 waits behind. Mitigation: start the window so that its rehearsed duration ends well before the 17:00 UTC backup, and not on a Sunday near the 19:00 UTC restore test.
- **A window longer than expected delays intake.** Kafka keeps 7 days of alerts, so nothing is lost; the consumer catches up after the hold, and broker-silence alerts during the window are expected. Mitigation: U2's rehearsal sets the expected duration; the stop condition in the Goal Capsule applies above about an hour.
- **A parity failure during the window.** The migration fails and leaves the link table, so the consumer does not start. The cross-object rows 0015 already wrote would stop an old consumer's sweep (their foreign keys are unknown to the old code), so 0014 and 0015 are reversible. Mitigation: keep writers held, run `migrate seldon 0013` from the new image in a one-off pod, confirm 0014 and 0015 are gone from `django_migrations`, then revert the image tag and investigate.
- **Disk headroom during conversion.** Filling the arrays rewrites delivery rows before the link table is dropped, adding a few GB of temporary growth. The volume has about 105 GB free, so this is accepted.
- **The stand-in releases a set that a later release wanted.** Accepted by the window decision; the 150-day default is generous against "about 100 days after peak", and the value is configurable.

### Sequencing

U1, then U2 (it migrates the U1 structures). U3-U8 depend on U1 and may land in any order inside the PR. U9 runs its "before" measurement before the release and its "after" measurement after the window. U10 waits on the release being deployed.

---

## Implementation Units

### U1. Add the compact set, the cross-object table and the release marker

**Goal:** the schema for KTD1, KTD2 and KTD4 exists beside the old link table.

**Requirements:** R2, R4, R8.

**Dependencies:** none.

**Files:**
- `app/seldon/models.py` (Delivery gains the nullable sorted id array; a new cross-object model with a foreign key to Delivery, cascade, and to LightCurvePoint, protect; Detection gains `light_curve_released_at`)
- `app/seldon/migrations/0014_delivery_point_ids.py`
- `app/seldon/tests/test_models.py`

**Approach:**
- The array column starts nullable so U2 can fill it; U2's last step makes it NOT NULL.
- The cross-object model is unique per (delivery, point).
- `django.contrib.postgres` is not in `INSTALLED_APPS`; add it if the `ArrayField` lookups need it, which is to be checked when the code is written.

**Patterns to follow:** `Product.caveats` already imports from `django.contrib.postgres` (`models.py`); migration style of `0013_night_summaries.py`.

**Test scenarios:**
- A delivery saved with a list of point ids reads back the same sorted list.
- Deleting a delivery deletes its cross-object rows.
- Deleting a point that a cross-object row names raises a protected error.

**Verification:** the migration applies on an empty database and on a copy of DEV's schema.

### U2. Convert existing links, check parity and remove the link table

**Goal:** every existing delivery carries its exact set in the new form, and the link table is gone (R8).

**Requirements:** R1, R8. KTD2, KTD7.

**Dependencies:** U1.

**Files:**
- `app/seldon/migrations/0015_convert_delivery_points.py`
- `app/seldon/migrations/0016_drop_delivery_points.py`
- `app/seldon/models.py` (remove `Delivery.points`)
- `app/seldon/tests/test_migrations.py`
- `app/seldon/tests/test_alert_report.py`, `app/seldon/tests/test_compare_replays.py` (they list `Delivery.points.through` in their database fingerprints)

**Approach:**
1. 0015 is non-atomic and set-based: it fills the array for deliveries in id batches, one transaction each, with ids sorted, and an empty array for a delivery with no links. Each statement skips deliveries already converted, so a rerun continues.
2. 0015 then inserts cross-object rows for links whose point belongs to another object (KTD2's definition).
3. 0015 ends with a parity check: for every delivery, the array equals the set of linked point ids, and the cross-object rows equal the linked points of other objects. Any mismatch raises, so the migration fails and the link table stays.
4. 0016 removes the `points` field, which drops the link table, and makes the array NOT NULL.
5. 0014 and 0015 are reversible: 0015's reverse deletes the cross-object rows and nulls the arrays, and 0014's reverse drops the table, column and marker.

**Execution note:** write the migration test first, seeded with pending, owed and missed detections, a shared cross-object point and a delivery with no points.

**Patterns to follow:** the idempotent `RunSQL` statements of `0006_copy_outcomes.py` and the lock-then-drop of `0008_drop_legacy_outcomes.py`; the `MigrationExecutor` harness in `test_migrations.py`.

**Test scenarios:**
- Covers AE1. A delivery with three linked points of its own object ends with exactly those three ids, sorted, and no cross-object row.
- A delivery whose links include a point of another object gets that id in its array and one cross-object row for it.
- A delivery with no links ends with an empty array.
- Rerunning the conversion after an interrupted run produces the same arrays and no duplicate cross-object rows.
- A deliberately corrupted array (seeded after conversion, before the check) makes the migration fail and leaves the link table in place.
- After 0016, the link table does not exist and the array column rejects NULL.
- After a failed parity check, migrating back to 0013 leaves no cross-object table, array column or marker.

**Verification:**
- The conversion is rehearsed on a restored copy of DEV's latest dump, recording its duration, peak disk use and final table sizes.
- The window is not scheduled until the rehearsal passes the parity check.

### U3. Record new deliveries in the compact form

**Goal:** intake writes one array per delivery and cross-object rows only when needed (R2).

**Requirements:** R2, R9. KTD1, KTD2, KTD4.

**Dependencies:** U1.

**Files:**
- `app/seldon/intake/engine.py` (`_record_delivery`, `_stored_points`)
- `app/seldon/tests/test_intake_engine.py`, `app/seldon/tests/test_intake_concurrency.py`

**Approach:**
- `_stored_points` returns the matched or created points with their object ids, so `_record_delivery` can split same-object and cross-object ids without another query.
- The delivery is created with its sorted array in the same insert. Cross-object rows are bulk-inserted.
- A delivery of a detection already marked released stores an empty array and no cross-object rows (KTD4).

**Patterns to follow:** the existing one-query read and one bulk write in `_stored_points`.

**Test scenarios:**
- A full-stream delivery of three points stores those three ids sorted (adapt `test_full_stream_detection_uses_only_its_own_alert_points`).
- A redelivery from the same broker changes nothing, as today.
- Two processes storing the same point under two objects (`test_same_light_curve_point_from_two_processes`) leave one point, and one cross-object row on the delivery whose object differs.
- A delivery arriving for a released detection stores an empty array and creates no cross-object row.

**Verification:** intake writes one row to the delivery table and none to any link table per alert carrying only same-object points.

### U4. Rebuild packets from the compact set

**Goal:** a forecast's packet comes from the earliest delivery's array and equals today's packet (R1).

**Requirements:** R1. KTD1.

**Dependencies:** U1.

**Files:**
- `app/seldon/intake/engine.py` (`_rebuilt_delivery`, `owed_packet`)
- `app/seldon/tests/test_intake_engine.py`, `app/seldon/tests/test_forecast_worker.py`

**Approach:**
- `_rebuilt_delivery` fetches the array's points by id in a deterministic order (time, band, id).
- It raises a `ValueError` when any id is missing, since the array has no foreign key.
- `owed_packet` raises a `ValueError` for a released detection, so no path builds a packet from an emptied set.

**Patterns to follow:** the packet-equality assertion in `test_two_enabled_heads_store_one_product_each_under_their_revision`.

**Test scenarios:**
- Covers AE1. A worker's product stores a light curve equal to `owed_packet` for the detection, built from the array.
- A packet whose array names an id with no point raises `ValueError`, and intake records the detection as an intake skip, as for any unbuildable packet today.
- `owed_packet` for a released detection raises `ValueError`.
- Two points at the same time in different bands come out in the same order on every rebuild.

**Verification:** existing intake and worker tests pass unchanged apart from the setup that wrote links directly.

### U5. Rewrite the sweep's point cleanup

**Goal:** discarding a pending detection never deletes a point a kept set needs (R3).

**Requirements:** R3, R6. KTD3.

**Dependencies:** U1.

**Files:**
- `app/seldon/intake/engine.py` (`sweep_pending`)
- `app/seldon/tests/test_intake_engine.py` (`SweepTests`)

**Approach:** the `deliveries__isnull=True` delete goes. When the object has no detection left, the sweep deletes its points except those a cross-object row names, then deletes the object.

**Patterns to follow:** the existing per-object savepoint and row lock in `sweep_pending`.

**Test scenarios:**
- Covers AE4. A never-qualified object's pending detection is discarded after 7 days with its deliveries, points and object, as in `test_seven_day_old_pending_missed_if_qualified_else_discarded`.
- A qualified object whose early pending detection is discarded keeps all its points, including one only the discarded delivery carried.
- An object deleted by the sweep keeps a point that another object's kept delivery names through a cross-object row, and deletes its other points.
- The sweep never touches owed detections (`test_sweep_never_touches_owed_detections` still passes).

**Verification:** no query in the sweep reads the delivery arrays.

### U6. Keep released detections out of claim creation

**Goal:** a released detection never gets a new claim (R7, AE3).

**Requirements:** R7. KTD4, KTD8.

**Dependencies:** U1.

**Files:**
- `app/seldon/forecasting/store.py` (`ensure_claims`)
- `app/seldon/read/nights.py` (`_outcomes_by_head`)
- `app/seldon/metrics.py` (`_oldest_unclaimed`)
- `app/seldon/intake/retention.py` (defines the KTD8 lock key in the `0x5E1D0_xxxxx` family, as each lock's owner module does today)
- `app/seldon/tests/test_forecast_worker.py`, `app/seldon/tests/test_read_nights.py`, `app/seldon/tests/test_metrics.py`

**Approach:** `ensure_claims` adds `d.light_curve_released_at IS NULL` to its selection and takes the KTD8 lock shared for its transaction. The coverage inference and the oldest-unclaimed gauge skip released detections when they infer "due" without a claim.

**Patterns to follow:** `test_detection_owed_before_a_head_was_enabled_is_not_claimed`; the lock keys and helpers in `app/seldon/management/commands/consume_alerts.py` and `app/seldon/read/night_store.py`.

**Test scenarios:**
- Covers AE3. A released owed detection gets no claim when a new deployment is enabled with an effective time before it became owed, and its existing products are unchanged.
- An unreleased owed detection under the same backdated head gets its claim, as today.
- While a release transaction holds the lock exclusively, `ensure_claims` waits and then skips the detection it released.
- Under AE3, coverage shows no due entry for the released detection under the backdated head, and the oldest-unclaimed gauge ignores it.

**Verification:** the full and incremental scans both exclude released detections.

### U7. Add the retention command

**Goal:** owed and missed detections' sets are released once their object is past the window, and kept while a live due claim needs them (R4, R5, R6).

**Requirements:** R4, R5, R6. KTD4, KTD5, KTD6, KTD8, KTD9.

**Dependencies:** U1, U6.

**Files:**
- `app/seldon/management/commands/release_light_curves.py`
- `app/seldon/intake/retention.py` (the release logic, callable with an explicit `now`)
- `app/seldon/tests/test_retention.py`

**Approach:**
1. Scan for detections that are owed or missed, not yet released, that meet both conditions of KTD5.
2. Start the cap clock after the scan.
3. Per object, in one transaction: take the object's row lock and the KTD8 lock exclusively, re-check every condition, skip detections with a due claim of a live deployment (KTD6), then empty the arrays, delete the cross-object rows and stamp the marker (KTD4).
4. A lock conflict skips that object to the next run; a run that exceeds the cap stops and reports what is left.
5. The command takes `--time-cap` and passes the current time; only the release function takes an explicit `now`, for tests and rehearsal. It exits with an error while migrations are unapplied.

**Execution note:** write the condition tests with a fixed clock, per the consumer-tests learning.

**Patterns to follow:** `app/seldon/management/commands/summarize_nights.py` and `app/seldon/read/night_store.py` (time cap, non-blocking lock, per-unit transaction, `CommandError` on a missing table).

**Test scenarios:**
- An owed detection of an object qualified 151 days before `now`, with every claim settled, is released: empty arrays, no cross-object rows, marker set.
- The same detection with an object qualified 149 days before `now` is kept.
- Covers AE2. A detection past the window with a due claim of a live deployment that is being retried is kept, and released on the next run after the claim settles.
- A due claim of a retired deployment does not keep a set.
- A missed detection of a qualified object past the window is released.
- Release keeps the detection, its deliveries' times, its claims, its products' packets and the object's points (R6).
- The release function called with `now` set to a replay's clock releases nothing for detections newer than the window on that clock.
- A detection owed one hour before `now`, on an object qualified 151 days before, with no claim yet, is kept.
- A run that hits the time cap releases some objects, reports the rest, and the next run finishes them.
- The command exits with an error when a migration is unapplied.

**Verification:**
- On U2's restored DEV copy, after the conversion, the release function is run with `now` at least `RELEASE_AFTER_DAYS` past the oldest qualifying detection, repeatedly until it finishes. The record covers the release count, run time against the cap and the delivery table's size afterward, with spot checks that a live due claim keeps its set (R5) and that deliveries, products' packets and points are unchanged (R6).
- On DEV, the CronJob's runs complete within the cap; live releases begin about 150 days after intake began.

### U8. Make forecasters wait for migrations

**Goal:** a forecaster on a new image never reads a column the consumer has not migrated yet.

**Requirements:** R1, R8. KTD7.

**Dependencies:** U1.

**Files:**
- `app/seldon/management/commands/forecast_worker.py`
- `app/seldon/tests/test_forecast_worker.py`

**Approach:** at start, before registering or claiming, the worker checks for unapplied migrations and waits with a logged message until there are none.

**Patterns to follow:** the table check in `summarize_nights.py`.

**Test scenarios:**
- With an unapplied migration, the worker claims nothing and logs that it is waiting.
- With every migration applied, the worker starts as today.

**Verification:** during the DEV window, forecasters start only after the consumer's migrations finish, with no failed claims.

### U9. Operator notes, vocabulary and measurements

**Goal:** the window can be run from the docs, and R9 and R10 have their numbers.

**Requirements:** R9, R10. KTD7.

**Dependencies:** U2, U7.

**Files:**
- `CHANGELOG.md` (`### Migration` section: the hold-writers window in order, with the dump taken after writers are held, its timing against the 17:00 UTC backup, expected duration, the parity-failure and post-window rollback steps as copy-paste commands, and the retention CronJob, which every environment, production included, must enable)
- `docs/guides/running-the-alert-consumer.md` (the retention command and its settings)
- `CONCEPTS.md` (refine **Delivery**: its light curve is kept while its detection can still be forecast; add the released marker's meaning to **Detection** without a new state)

**Approach:**
1. Before the release, record DEV's intake timing ("engine database" ms per alert) for a busy Babamul night.
2. After the window, record the same for a comparable night, plus the size of each table and the arrays' total size.
3. Post both on #58 (R9), and the R10 projection on #62: the approved horizon at the 2026-12-18 rate for DEV and at production's expected rate, covering every table that is kept for good, with a link to #66 when it does not fit.

**Test expectation:** none -- documentation and measurement.

**Verification:** the projection and the before/after figures are posted on the issues.

### U10. Schedule the retention CronJob (gitops)

**Target repo:** ncsa-caps-rse/seldon-k8s-gitops.

**Goal:** retention runs on DEV on a schedule after the release (R4).

**Requirements:** R4. KTD9.

**Dependencies:** U7, released and deployed.

**Files:**
- `apps/seldon-service/templates/cronjob-release-light-curves.yaml`
- `apps/seldon-service/values.yaml` (a `releaseLightCurves` block, off by default)
- `apps/seldon-service/values-dev.yaml` (enabled)

**Approach:** mirror `cronjob-nights-summary.yaml`: `concurrencyPolicy: Forbid`, `suspend` tied to `holdWriters`, an `activeDeadlineSeconds` above the time cap, hourly. The `releaseLightCurves` block is the one a production values file must enable; gitops has no production environment yet.

**Patterns to follow:** `apps/seldon-service/templates/cronjob-nights-summary.yaml` and its `nightsSummary` values.

**Test expectation:** none -- the MR pipeline's chart render and contract checks.

**Verification:** after ArgoCD syncs, the first job completes and later runs finish within the cap. When production is created, its values enable the block and its first run is checked the same way.

---

## Verification Contract

| Gate | Command or check | Applies to |
|---|---|---|
| Unit and migration tests | bring up the compose `db` service, then `docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml --env-file env/.env.default --env-file env/.env.dev --profile slim_dev run --rm --no-deps app python manage.py test --noinput seldon` | U1-U8 |
| Formatting | `black` on the host over changed Python files | U1-U8 |
| Conversion rehearsal | restore DEV's latest dump into the compose `db`, run `migrate_locked`, record duration, peak disk and sizes; parity check passes | U2 |
| DEV window | after the switch: `df` in the `seldon-db` pod, table sizes, no NULL or orphaned ids, a sample of owed detections rebuilds the packets their products stored | U2-U8 |
| Intake cost | DEV intake timing before and after (R9) | U3, U9 |
| Retention | rehearsal on the restored copy (U7 verification); on DEV, CronJob runs complete within the cap; `ensure_claims` creates no claim for a released detection | U6, U7, U10 |
| Gitops pipeline | env-contract and alert-rules jobs pass on the MR | U10 |

Never run the broker consumer or `run/seldonctl slim_dev up` on the workstation; the compose `db` plus one-off `run --rm` containers is enough.

---

## Definition of Done

- Every unit's verification holds and the test suite passes.
- On DEV, the link table is gone, the database has returned its space, and no forecast failed during the window.
- The R9 figures are on #58, and the after measurement is no worse than the before one, or the maintainer has accepted a recorded explanation.
- The R10 projection, for DEV and production, is on #62, and either it fits 150Gi with room to spare over the approved horizon or the product-packet follow-up (scimma/seldon-service#66) is open and linked from #62.
- The two merge gates in Outstanding Questions have the maintainer's answers recorded in this plan.
- No code from abandoned approaches is left in the diff.
