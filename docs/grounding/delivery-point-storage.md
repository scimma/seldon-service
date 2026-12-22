# Grounding: delivery point storage and per-alert intake cost

Extraction only. Quotes are verbatim (... marks omitted text). Pointers are repo-relative `file:line` as of 2026-12-22. This file is untracked; it is only as durable as the next commit.

## 1. Models and migration

`app/seldon/models.py:154` (LightCurvePoint):
> One ``diaSource`` measurement, stored once however many alerts carry it.
> A measurement is identified by its object, band, and observation time,
> because some brokers send previous detections without their ``diaSourceId``.

`app/seldon/models.py:199-211` (Delivery), in part:
> One broker's delivery of a detection.
> A redelivery from the same broker does not add a row: the first delivery,
> ...
> points: The light-curve points the alert carried, so the light curve
>     it delivered can be rebuilt exactly.

`app/seldon/models.py:233`:
```python
points = models.ManyToManyField(LightCurvePoint, related_name="deliveries")
```


Migration: `app/seldon/migrations/0001_initial.py:97` creates `LightCurvePoint`; `:258-268` creates `Delivery.points` in the same initial migration. No later migration (0002-0013) touches it.

## 2. Writers and readers

`_record_delivery`, `app/seldon/intake/engine.py:564`. Docstring (`:565-570`):
> Store a broker's first delivery of a detection and the points it carried.
> A redelivery from the same broker changes nothing: the first delivery,
> with its times and points, is kept.

Body, in part (`:590-596`):
```python
if created:
    stored.points.add(
        *_stored_points(
            delivery.dia_object_id, (delivery.detection, *delivery.previous)
        )
    )
```

`_stored_points`, `engine.py:599`: "Find or store an alert's measurements, identified as intake identifies them." Writes: `engine.py:660` `LightCurvePoint.objects.bulk_create(new)`.

`_earliest_delivery`, `engine.py:785`: "The delivery a detection's products are made from." Body: `return detection.deliveries.order_by("received_at", "pk").first()`

`owed_packet`, `engine.py:797`. Docstring (`:798-812`, in part):
> The packet holds the light curve its earliest-received delivery carried,
> rebuilt from the points stored for that delivery. ...
> ValueError: If the stored delivery has no point for the detection,
> or the packet cannot otherwise be built.

Body (`:818-821`):
```python
delivery = _rebuilt_delivery(source or _earliest_delivery(detection), detection)
points = light_curve_points(delivery)
check_span(points[0].observed_mjd, points[-1].observed_mjd)
return build_packet(delivery)
```

`_rebuilt_delivery`, `engine.py:824`: `rows = list(source.points.all())` (`:836`); the detection's own row is matched by `dia_source_id` (`:847-851`); if absent it raises (`:852-855`): "Delivery of diaSource {detection.dia_source_id} has no point for it."

Intake call site, `_owe_pending` (`engine.py:702`): `:733` `if detection.first_received <= now - PENDING_HOLD:`; `:737-739` `source = _earliest_delivery(detection)` then `owed_packet(detection, source)`.

`engine.py:33-35` (module docstring): "A detection's products are made from the light curve carried by the alert that delivered it, rebuilt from the points stored for that delivery."

Forecasting worker, `app/seldon/forecasting/worker.py:243`: `items.append((owed_packet(group[0].detection), group))`. It passes no `source`, so `_earliest_delivery` and `_rebuilt_delivery` run again for each claimed detection.

Read and comparison readers (no reader of `Delivery.points` found):
- `app/seldon/read/objects.py:412-414`: `LightCurvePoint.objects.filter(dia_object_id=dia_object_id)`, no join through `deliveries`.
- `app/seldon/comparison/refresh.py:245-254` (count and max id, fingerprint) and `:307-310` (`LightCurvePoint.objects.filter(dia_object_id=object_id)`).

## 3. Retention: `sweep_pending` and `PENDING_HOLD`

`app/seldon/intake/engine.py:85`: `PENDING_HOLD = timedelta(days=7)`

`engine.py:26-31` (module docstring):
> A detection waits (pending) until its object qualifies on a detection
> observed at or before it. Every pending detection is held for seven days
> from its first delivery: ... or ``sweep_pending`` records it as missed
> ... or discards it (object never qualified). The sweep never
> touches an owed detection.

`engine.py:435-447` (docstring, in part): "Close every pending detection first delivered seven or more days ago." "...is discarded with its deliveries, the points no other delivery carried, and the object itself when it has no detection left."

Point deletion, `engine.py:478-484`:
```python
StoredDelivery.objects.filter(detection_id__in=discard_ids).delete()
Detection.objects.filter(pk__in=discard_ids).delete()
...
LightCurvePoint.objects.filter(
    dia_object_id=rubin_object.dia_object_id, deliveries__isnull=True
).delete()
```
Called from `app/seldon/management/commands/consume_alerts.py:544`.

`docs/plans/2026-12-08-0622-fix-forecast-comparison-precompute-plan.md:95`:
> The pending sweep deletes only points of discarded detections, which are observed before the object's qualifying detection, while every forecast's packet ends at or after an owed detection.

## 4. Why exact rebuild was required

`docs/plans/2026-11-12-0629-feat-alert-intake-and-filtering-plan.md:78` (R7):
> R7. A forecast uses the light curve carried by the alert that delivered the detection, with nothing added from other sources.

`...-plan.md:218` (KTD8), the decision containing "rebuilt exactly":
> - KTD8. **"Later" is observation time, and every unforecast delivery is held for 7 days.** ... To keep the full stream affordable, light-curve points are stored once per `diaSourceId` and each pending delivery records only which points its alert carried, so the light curve each alert delivered can be rebuilt exactly (R7).

`...-plan.md:216` (KTD6): "...The light curve, zero point, and grid stored under R10 are exactly what was passed."

`...-plan.md:296`: "Pending storage is bounded by the 7-day window: points are stored once per `diaSourceId`, so at a few million detections a night the window holds a few gigabytes."

`...-plan.md:176`: "Babamul's points carry no identifiers ... Either broker therefore needs a fallback key, such as (object, band, time), before it can be added."

`docs/plans/2026-11-15-0411-feat-consumer-intake-throughput-plan.md:143`:
> - **Then:** it gets exactly one forecast, built from the light curve of the delivery committed first under the object's lock. With one process, that is the earlier-received delivery.

`CONCEPTS.md:27` (Delivery): "One broker's sending of one detection, with the light curve that alert carried and its publication and receipt times. A forecast is made from the earliest-received delivery's light curve."

No other scanned document (`docs/plans/*.md`, `docs/grounding/*.md`, `docs/solutions/**/*.md`, `CONCEPTS.md`, `STRATEGY.md`) states this rebuild requirement further; their "rebuild" hits concern comparison-store or model-team work.

## 5. Intake throughput grounding

`docs/grounding/consumer-intake-throughput.md`:
- `:55` (section 2): "A redelivery from the same broker changes nothing: the first delivery, with its times and points, is kept."


`docs/solutions/broker-intake/broker-silence-must-count-only-while-another-broker-delivers.md:70`:
> From about 05:10 UTC the consumer could not keep up with Babamul (intake database time per alert rose from about 8 ms to 80-160 ms as its alerts grew from about 12 to 400-800 light-curve points; scimma/seldon-service#58).

## 6. Object page: stored light curves

`docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md` (`:55-58`) concerns `Product.light_curve`, the forecast input packets, and says "`_object_records` ... loads ... `.select_related(...)`. That selects every column of `Product`, including `Product.light_curve`." It does not mention `Delivery.points` or `LightCurvePoint`.

## 7. GitHub issues

### scimma/seldon-service#58: "Consumer falls hours behind Babamul when alerts carry long light curves"
Open questions (verbatim):
> - Where the time goes per alert: light-curve point inserts and the many-to-many rows, lookups per point, or something else. A profile of one large Babamul batch would settle it.
> - Whether the cost scales with points per alert as the numbers suggest, and what a full night at peak volume needs.


### scimma/seldon-service#62: "DEV database volume fills up, mostly seldon_delivery_points"
"Why it grows" (verbatim):
> Each delivery links every light-curve point the alert carried, and Babamul alerts now carry hundreds of points (see #58). The same point is linked again by every later delivery of the same object, so link rows grow with deliveries times light-curve length, not with new points. Nothing appears to prune them (not yet confirmed in code).

Measured (verbatim): "`seldon_delivery_points` ... is 35 GB of it: 215M live rows and 44M dead rows for about 574k deliveries, so roughly 375 point links per delivery."

Open question (verbatim): "Whether SELDON needs the full per-delivery point set, or only the points that were new in that delivery (or none, if `LightCurvePoint` already records first receipt)."
