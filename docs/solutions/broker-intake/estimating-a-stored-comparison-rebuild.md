---
title: Estimate a stored comparison rebuild from pending forecasts, not from objects per cycle
date: 2026-12-08
category: broker-intake
module: broker-intake
problem_type: workflow_issue
component: background_job
severity: low
applies_when:
  - "Watching the first build of the stored forecast comparison after a deploy"
  - "Watching a rebuild after a comparison rules version change"
  - "Watching a rebuild after a flux deployment registers or retires (the compared deployments changed)"
  - "Deciding whether a slow-looking comparison build needs intervention"
tags: [comparison, refresh, rebuild, consumer, dev, estimate, payload, deploy]
---

# Estimate a stored comparison rebuild from pending forecasts, not from objects per cycle

## Context

Release 0.2.2 (scimma/seldon-service#31) serves the forecast comparison from stored rows. The alert consumer builds and maintains those rows itself: every 2 minutes it spends up to 10 s recomputing objects whose forecasts or measurements changed (`_refresh_if_due` in `app/seldon/management/commands/consume_alerts.py`, calling `refresh_comparison` in `app/seldon/comparison/refresh.py`). After the first deploy, and after any change to `RULES_VERSION` in `app/seldon/comparison/compute.py`, every object has to be computed. Until that finishes, the API reports `building: true` and the page says the comparison is still being built.

The plan estimated about three cycles for this. A local scale run suggested 5 to 9 cycles, or about 10 to 18 minutes. On DEV, the first build on 2026-12-08 covered 8,308 objects and about 22,000 flux forecasts. It ran from 16:32 to 17:20 UTC: 48 minutes, about 24 cycles, with no failed objects.

The consumer log was misleading partway through. Its line looks like `Comparison refresh: 11 refreshed, 0 failed, 884 rows, 8129 pending, 10.1 s`. The first cycle computed 168 objects, and the next two computed only 11 and 15. Dividing the 8,129 pending objects by 13 objects per cycle predicted about 20 hours. Later cycles computed 230 to 616 objects each, and the build finished in under an hour.

## Guidance

**The work is set by forecasts, not objects.**
- On DEV, computing an object costs about 10 ms per flux forecast it has. Measured objects with 40, 73, 74 and 102 forecasts took 0.40, 0.74, 0.74 and 1.14 s.
- The cost is mostly reading data per forecast. Each payload read took about 6 to 11 ms. The forecasts' `light_curve` metadata is also large: about 18 MB for one object with 102 forecasts.
- Locally, payload reads are several times faster. Local scale runs therefore understate DEV build time.

**Objects per cycle swing widely, because the refresh takes objects in ascending `diaObjectId` order.**
- Forecast counts are very skewed. On DEV the median object had 1 forecast and the largest had 112. The 124 objects with 20 or more forecasts held about 7,000 of the 20,700 forecasts still pending at the time.
- A stretch of the queue with heavy objects gives cycles of 10 to 50 objects, and a stretch of single-forecast objects gives cycles of hundreds.
- So extrapolating from the objects-per-cycle figure of a few cycles can be off by more than an order of magnitude.

**To estimate the remaining time:**
1. Count the pending flux forecasts, not the pending objects.
2. Multiply by about 10 ms.
3. Divide by the 10 s cap to get the cycles left, and multiply by the 2-minute interval.

On DEV, 20,700 pending forecasts gave 21 cycles, or about 42 minutes. The build actually took about 43 more minutes.

This read-only snippet counts the pending objects and forecasts. Run it in the web container, through `python manage.py shell`. It uses the refresh module's private `_current_fingerprints`, so check that the name still exists first.

```python
from seldon.comparison import refresh
from seldon.models import ComparisonFingerprint

current = refresh._current_fingerprints(refresh.compared_deployments())
stored = dict(
    (row[0], tuple(row[1:]))
    for row in ComparisonFingerprint.objects.values_list(
        "dia_object_id", "product_count", "product_max_id",
        "point_count", "point_max_id",
    )
)
pending = [oid for oid, fp in current.items() if stored.get(oid) != fp]
print(len(pending), "objects,", sum(current[o][0] for o in pending), "forecasts")
```

**What is healthy during a build:**
- Each cycle lasts 10 to 11 s. The cap is checked before each object is taken, so a cycle can run over by one object.
- The failed count stays 0.
- The pending count falls every cycle, even when only by a few objects.
- The consumer's memory stays flat: about 60 to 70 MiB on DEV, because payloads are decoded one at a time.

**Signs of a real problem:**
- Pending does not fall for several cycles.
- Objects fail, which the log shows as `Comparison refresh failed for object`.
- The log warns that finding changed objects took longer than the time cap.

A slow but steady build only delays the page and costs intake nothing. Do not shorten the interval or raise the cap (`consume_alerts --comparison-refresh-minutes` and `--comparison-refresh-seconds`) just to finish sooner. The cap is what keeps the refresh from holding up broker polling (see `consumer-housekeeping-for-derived-data-must-not-stop-intake.md` in this directory).

## When to Apply

- After a deploy that adds or rebuilds the stored comparison, including a bump of `RULES_VERSION`.
- Whenever objects or forecasts per cycle are used to judge build progress.
- Before a change to the time cap or the refresh interval meant to speed up a rebuild.
