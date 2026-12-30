"""Stored records: objects, detections, deployments, outcomes, gaps, lag.

Identity follows Rubin: an object is a ``diaObjectId`` and a detection is a
``diaSourceId``. An outcome is identified by its detection, the model
deployment, and the head that produced it, and the database enforces that
triple as unique, so a detection gets at most one product, refusal, or
failure per deployment head however many brokers deliver it and however
many workers run.

Packets and products are stored as JSON, exactly as sent to or returned
from the model package. Caveats are a JSON list with an index, so products
to read with care can be queried by caveat code.
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.db import connection, models

from seldon.domain.intake.light_curve import observed_key

#: Hours after midnight UTC that a night starts (and the previous one ends).
NIGHT_START = timedelta(hours=12)


def night_of(moment: datetime) -> date:
    """Name the night a moment falls in.

    Nights follow Rubin's dayObs: a night runs from 12:00 UTC to 12:00 UTC
    and is named by the date at its start.

    Args:
        moment: An aware time.

    Returns:
        The date at the start of the 12:00-to-12:00 UTC night holding it.
    """
    return (moment.astimezone(UTC) - NIGHT_START).date()


class RubinObject(models.Model):
    """A Rubin ``diaObject`` and the event that qualified it, if any.

    The qualifying fields stay empty until a detection of the object
    qualifies. The broker's reliability cut and SN-like threshold are copied
    in as they were in effect at that moment, so later setting changes do not
    rewrite why the object qualified.

    Attributes:
        dia_object_id: Rubin's ``diaObjectId``.
        qualifying_detection: The detection that qualified the object.
        qualifying_broker: The broker whose scores qualified it.
        qualifying_reliability_score: That broker's reliability score for the
            qualifying detection.
        qualifying_sn_like_score: That broker's SN-like score for it.
        qualifying_reliability_cut: The broker's reliability cut in effect.
        qualifying_sn_like_threshold: The broker's SN-like threshold in effect.
        qualified_at: When the service found the object qualified.
    """

    dia_object_id = models.BigIntegerField(unique=True)
    qualifying_detection = models.OneToOneField(
        "Detection",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="qualified_object",
    )
    qualifying_broker = models.CharField(max_length=64, blank=True)
    qualifying_reliability_score = models.FloatField(null=True, blank=True)
    qualifying_sn_like_score = models.FloatField(null=True, blank=True)
    qualifying_reliability_cut = models.FloatField(null=True, blank=True)
    qualifying_sn_like_threshold = models.FloatField(null=True, blank=True)
    qualified_at = models.DateTimeField(null=True, blank=True)

    def qualifying_event(self) -> dict:
        """The qualifying event as captured when a detection becomes owed.

        Returns:
            The qualifying ``diaSourceId``, broker, its two scores, and its
            cut and threshold in effect.
        """
        return {
            "dia_source_id": self.qualifying_detection.dia_source_id,
            "broker": self.qualifying_broker,
            "reliability_score": self.qualifying_reliability_score,
            "sn_like_score": self.qualifying_sn_like_score,
            "reliability_cut": self.qualifying_reliability_cut,
            "sn_like_threshold": self.qualifying_sn_like_threshold,
        }

    def __str__(self) -> str:
        """Name the object by its Rubin identifier.

        Returns:
            The ``diaObjectId`` as text.
        """
        return f"diaObject {self.dia_object_id}"


class Detection(models.Model):
    """A Rubin ``diaSource`` the service has received.

    A detection is pending until its object qualifies, then owed or missed
    (a pending detection whose object never qualifies is discarded). What
    each model deployment made of an owed detection is not a detection
    state: it is an outcome per deployment and head (a product, a refusal,
    or a service-side failure), at most one each.

    Attributes:
        dia_source_id: Rubin's ``diaSourceId``.
        rubin_object: The object the detection belongs to.
        state: Where the detection stands: pending (delivered, not owed
            yet), owed, or missed.
        observed_mjd: The detection's observation time, as an MJD.
        owed_at: When the detection became owed, on the wall clock (not a
            replay's clock), so deployments agree on which head settings
            cover it; empty until then.
        qualification: The ``thresholds`` and ``qualifying_event`` in effect
            when the detection became owed, so later setting changes or a
            later qualifying event do not rewrite why it was owed.
        light_curve_released_at: When retention released the point sets of
            the detection's deliveries, after its object left the
            forecasting window; empty while they are kept. A released
            detection is never forecast again, so its products' stored
            packets are the record of what it was forecast from. This is a
            marker, not a state, so night figures and coverage keep counting
            the detection as owed or missed.
    """

    class State(models.TextChoices):
        """Where a detection stands on its way to being owed."""

        PENDING = "pending"
        OWED = "owed"
        MISSED = "missed"

    dia_source_id = models.BigIntegerField(unique=True)
    rubin_object = models.ForeignKey(
        RubinObject, on_delete=models.PROTECT, related_name="detections"
    )
    state = models.CharField(max_length=16, choices=State.choices)
    observed_mjd = models.FloatField()
    owed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    qualification = models.JSONField(default=dict)
    light_curve_released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["state"])]

    def __str__(self) -> str:
        """Name the detection by its Rubin identifier.

        Returns:
            The ``diaSourceId`` as text.
        """
        return f"diaSource {self.dia_source_id}"


class LightCurvePoint(models.Model):
    """One ``diaSource`` measurement, stored once however many alerts carry it.

    A measurement is identified by its object, band, and observation time,
    because some brokers send previous detections without their
    ``diaSourceId``. The identifier is kept whenever an alert carries it.

    Attributes:
        dia_object_id: Rubin's ``diaObjectId`` for the measured object.
        dia_source_id: Rubin's ``diaSourceId``, when the alert carried it.
        observed_mjd: Observation time, as an MJD in TAI, as received.
        observed_key: ``observed_mjd`` rounded to the resolution points
            match at; set on save.
        band: The band, as normalized by intake.
        flux: Measured flux.
        flux_err: One-sigma flux uncertainty, same units as ``flux``.
    """

    dia_object_id = models.BigIntegerField()
    dia_source_id = models.BigIntegerField(unique=True, null=True, blank=True)
    observed_mjd = models.FloatField()
    observed_key = models.BigIntegerField(editable=False)
    band = models.CharField(max_length=8)
    flux = models.FloatField()
    flux_err = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["dia_object_id", "band", "observed_key"],
                name="unique_point_per_object_band_time",
            )
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Set the rounded observation time, then save.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.observed_key = observed_key(self.observed_mjd)
        super().save(*args, **kwargs)


class Delivery(models.Model):
    """One broker's delivery of a detection.

    A redelivery from the same broker does not add a row: the first delivery,
    with its times, is the one kept.

    Attributes:
        detection: The detection delivered.
        broker: The configured broker name.
        role: Whether the broker delivered as a qualifying broker or as the
            full-stream source.
        reliability_score: The broker's reliability score, when it sent one.
        sn_like_score: The broker's SN-like score, when it sent one.
        point_ids: The primary keys of the light-curve points the alert
            carried, sorted, so the light curve it delivered can be rebuilt
            exactly. One value per delivery rather than one row per point:
            every alert re-sends its object's history, so per-point rows grew
            with deliveries times light-curve length. Empty for a delivery of
            a released detection.
        published_at: When the broker published the alert.
        received_at: When the service received it.
        schema_version: The broker's alert schema version.
        classifier_version: The broker's classifier version, when it gave one.
    """

    class Role(models.TextChoices):
        """How a broker's deliveries are used."""

        QUALIFYING = "qualifying"
        FULL_STREAM = "full_stream"

    detection = models.ForeignKey(
        Detection, on_delete=models.PROTECT, related_name="deliveries"
    )
    broker = models.CharField(max_length=64)
    role = models.CharField(max_length=16, choices=Role.choices)
    reliability_score = models.FloatField(null=True, blank=True)
    sn_like_score = models.FloatField(null=True, blank=True)
    point_ids = ArrayField(models.BigIntegerField(), default=list, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField()
    schema_version = models.CharField(max_length=64, blank=True)
    classifier_version = models.CharField(max_length=128, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["detection", "broker"], name="unique_delivery_per_broker"
            )
        ]
        indexes = [
            # Finds each broker's newest delivery without scanning the table.
            models.Index(
                fields=["broker", "received_at"], name="seldon_delivery_newest"
            )
        ]


class DeliveryCrossPoint(models.Model):
    """A light-curve point a delivery carried that belongs to another object.

    A delivery's point ids have no foreign key, so the pending sweep may
    delete an object's points only when nothing else names them. Points of
    the delivery's own object are safe because intake and the sweep both
    hold the object's row lock. A point stored under a different object (an
    alert can carry a ``diaSourceId`` already stored for another object) is
    the one reference that crosses objects, so it is also kept here, where
    the database protects the point from deletion.

    Attributes:
        delivery: The delivery that carried the point.
        point: The point, stored under an object other than the one the
            delivery's detection belongs to.
    """

    delivery = models.ForeignKey(
        Delivery, on_delete=models.CASCADE, related_name="cross_points"
    )
    point = models.ForeignKey(
        LightCurvePoint, on_delete=models.PROTECT, related_name="cross_deliveries"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["delivery", "point"], name="unique_cross_point_per_delivery"
            )
        ]


class ModelDeployment(models.Model):
    """One model package release the service runs or has run.

    A release is identified by its package name and version; the artifact
    digest pins the exact build, so a different build under the same name
    and version is refused rather than mixed into the same outcomes.
    Outcomes stored before the model contract belong to retired deployments
    named ``seldon-pre-contract``, one per checkpoint, with the digest
    ``pre-contract``.

    Attributes:
        package_name: The package's distribution name.
        package_version: The package's version (for a pre-contract
            deployment, the checkpoint it stood for).
        contract_version: The contract version the package implements.
        artifact_digest: The sha256 of the package's wheel.
        declaration: The package's declaration, as it described itself.
        registered_at: When the deployment was first registered.
        last_heartbeat_at: When a worker for it last reported in.
        retired_at: When it stopped being owed work; empty while live.
    """

    package_name = models.CharField(max_length=128)
    package_version = models.CharField(max_length=255)
    contract_version = models.CharField(max_length=16)
    artifact_digest = models.CharField(max_length=128)
    declaration = models.JSONField()
    registered_at = models.DateTimeField(auto_now_add=True)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["package_name", "package_version"],
                name="unique_deployment_per_release",
            )
        ]

    def __str__(self) -> str:
        """Name the deployment by its release.

        Returns:
            The package name and version.
        """
        return f"{self.package_name} {self.package_version}"


class HeadRevision(models.Model):
    """One operator change to a deployment head's settings.

    Revisions are only ever added. The revision in effect for a detection
    is the latest one for the deployment and head whose ``effective_at`` is
    at or before the detection's ``owed_at``; the detection is owed an
    outcome from that head only when that revision is enabled.

    Attributes:
        deployment: The deployment the head belongs to.
        head: The head's name, as the package declares it.
        enabled: Whether the head is owed outcomes under this revision.
        inputs: The head's input templates, or empty for the package's own
            defaults.
        effective_at: The earliest ``owed_at`` the revision covers.
        created_at: When the revision was written.
    """

    deployment = models.ForeignKey(
        ModelDeployment, on_delete=models.PROTECT, related_name="head_revisions"
    )
    head = models.CharField(max_length=64)
    enabled = models.BooleanField()
    inputs = models.JSONField(default=dict)
    effective_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["deployment", "head", "effective_at"],
                name="seldon_revision_in_effect",
            )
        ]


class OutcomeClaim(models.Model):
    """One detection's outcome slot for one deployment head.

    The database allows one claim per detection, deployment, and head, so a
    detection gets at most one product, refusal, or failure from each head
    however many workers run. A worker leases the claim before predicting.

    Attributes:
        detection: The detection owed the outcome.
        deployment: The deployment that owes it.
        head: The head's name.
        revision: The head revision the outcome was owed under.
        state: Due, or which kind of outcome was stored.
        attempts: How many times a worker has tried it.
        leased_by: The worker holding the lease, if any.
        lease_expires_at: When the current lease lapses.
        created_at: When the claim was created.
        updated_at: When it last changed.
    """

    class State(models.TextChoices):
        """Whether an outcome is still due, and which kind was stored."""

        DUE = "due"
        PRODUCT = "product"
        REFUSAL = "refusal"
        FAILURE = "failure"

    detection = models.ForeignKey(
        Detection, on_delete=models.PROTECT, related_name="outcome_claims"
    )
    deployment = models.ForeignKey(ModelDeployment, on_delete=models.PROTECT)
    head = models.CharField(max_length=64)
    revision = models.ForeignKey(HeadRevision, on_delete=models.PROTECT)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DUE)
    attempts = models.IntegerField(default=0)
    leased_by = models.CharField(max_length=128, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["detection", "deployment", "head"],
                name="unique_outcome_per_head",
            )
        ]
        indexes = [
            models.Index(fields=["deployment", "state"], name="seldon_claim_state"),
            # The lease query's order, so it reads only the rows it leases.
            models.Index(
                fields=["deployment", "lease_expires_at", "detection", "head"],
                condition=models.Q(state="due"),
                name="seldon_claim_lease",
            ),
        ]


class Product(models.Model):
    """What one head returned for one detection.

    Attributes:
        claim: The claim it settles.
        output_kind: The contract output kind of ``payload``.
        payload: The head's output, as the package returned it.
        caveats: Why to read it with care: a list of ``code`` and
            ``detail`` objects. Those the package returned, and the
            service's own ``negative_flux_only``.
        light_curve: The packet the package was given.
        app_version: The service release that stored it.
        stored_at: When it was stored.
    """

    claim = models.OneToOneField(
        OutcomeClaim, on_delete=models.PROTECT, related_name="product"
    )
    output_kind = models.CharField(max_length=32)
    payload = models.JSONField()
    caveats = models.JSONField(default=list)
    light_curve = models.JSONField()
    app_version = models.CharField(max_length=128)
    stored_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [GinIndex(fields=["caveats"], name="seldon_product_caveats")]


class HeadRefusal(models.Model):
    """A head's refusal to produce an outcome for one detection, and why.

    Attributes:
        claim: The claim it settles.
        code: The refusal code, kept verbatim even when outside the
            contract's vocabulary.
        message: The refusal's human-readable reason.
        detail: The code's structured detail.
        app_version: The service release that stored it.
        stored_at: When it was stored.
    """

    claim = models.OneToOneField(
        OutcomeClaim, on_delete=models.PROTECT, related_name="refusal"
    )
    code = models.CharField(max_length=64)
    message = models.TextField()
    detail = models.JSONField(default=dict)
    app_version = models.CharField(max_length=128)
    stored_at = models.DateTimeField(auto_now_add=True)


class ProductFailure(models.Model):
    """A service-side failure to get an outcome for one detection and head.

    Kept apart from refusals: a refusal is the package's answer, a failure
    is the service giving up after repeated errors.

    Attributes:
        claim: The claim it settles.
        reason: The last error's message.
        attempts: How many attempts were made.
        app_version: The service release that stored it.
        stored_at: When it was stored.
    """

    claim = models.OneToOneField(
        OutcomeClaim, on_delete=models.PROTECT, related_name="failure"
    )
    reason = models.TextField()
    attempts = models.IntegerField()
    app_version = models.CharField(max_length=128)
    stored_at = models.DateTimeField(auto_now_add=True)


class IntakeSkip(models.Model):
    """An alert intake could not turn into a forecast request.

    Attributes:
        broker: The configured broker name.
        reason: Why the alert was skipped.
        occurred_at: When it was skipped.
        raw_identifier: The alert's identifier as received, when one could
            be read.
    """

    broker = models.CharField(max_length=64)
    reason = models.CharField(max_length=64)
    occurred_at = models.DateTimeField()
    raw_identifier = models.CharField(max_length=255, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["broker", "occurred_at"]),
            models.Index(
                fields=["broker", "raw_identifier"], name="seldon_skip_identifier"
            ),
        ]


class StreamGap(models.Model):
    """A period a broker's stream could not be read back.

    Attributes:
        broker: The configured broker name.
        started_at: Start of the period.
        ended_at: End of the period.
        kind: Confirmed (the transport shows messages were lost) or
            suspected (downtime or silence that may have lost messages).
    """

    class Kind(models.TextChoices):
        """How sure the service is that messages were lost."""

        CONFIRMED = "confirmed"
        SUSPECTED = "suspected"

    broker = models.CharField(max_length=64)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField()
    kind = models.CharField(max_length=16, choices=Kind.choices)


class IntakeLagCount(models.Model):
    """How many alerts one broker published in one night took a given lag.

    Each alert whose work is newly stored (a new delivery or a new intake
    skip) adds one count, in the same transaction as that work. The lag runs
    from the broker publishing the alert to the consumer committing its
    work, in whole seconds rounded down. The night is the alert's
    publication night (see ``night_of``). These rows outlive the deliveries
    the pending sweep deletes.

    Two values of ``lag_seconds`` are reserved:

    - ``OVERFLOW_SECONDS`` (3600) is the one bucket shared by every lag of an
      hour or more;
    - ``None`` is the unknown-publication bucket: alerts without a
      publication time, counted under the night they were received in.

    A lag can be negative when the broker's clock runs ahead of the
    consumer's; it is stored as measured.

    Attributes:
        broker: The configured broker name.
        night: The publication night (receipt night when unknown).
        lag_seconds: The lag in whole seconds, ``OVERFLOW_SECONDS`` for an
            hour or more, or ``None`` when the publication time is unknown.
        count: How many alerts fell in this bucket.
    """

    #: The bucket shared by every lag of an hour or more, in seconds.
    OVERFLOW_SECONDS = 3600

    broker = models.CharField(max_length=64)
    night = models.DateField()
    lag_seconds = models.IntegerField(null=True, blank=True)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["broker", "night", "lag_seconds"],
                name="unique_intake_lag_bucket",
                nulls_distinct=False,
            )
        ]

    @classmethod
    def bucket(
        cls,
        broker: str,
        published_at: datetime | None,
        received_at: datetime,
        committed_at: datetime,
    ) -> tuple[str, date, int | None]:
        """Name the bucket one alert counts in.

        Args:
            broker: The configured broker name.
            published_at: When the broker published it, if known.
            received_at: When the service received it.
            committed_at: When its work is committed.

        Returns:
            The broker, the night, and the lag in seconds (or ``None``).
        """
        if published_at is None:
            return broker, night_of(received_at), None
        lag = (committed_at - published_at) // timedelta(seconds=1)
        return broker, night_of(published_at), min(lag, cls.OVERFLOW_SECONDS)

    @classmethod
    def add_counts(cls, counts: Mapping[tuple[str, date, int | None], int]) -> None:
        """Add counts to their buckets, one upsert per bucket in sorted order.

        Call it inside the transaction that stores the counted alerts' work,
        so a rollback drops the counts too. The fixed order keeps concurrent
        consumers from deadlocking on these rows.

        Args:
            counts: Bucket (broker, night, lag or ``None``) to count to add.
        """
        table = connection.ops.quote_name(cls._meta.db_table)
        sql = (
            f"INSERT INTO {table} (broker, night, lag_seconds, count) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (broker, night, lag_seconds) "
            f"DO UPDATE SET count = {table}.count + EXCLUDED.count"
        )
        ordered = sorted(
            counts.items(),
            key=lambda item: (
                item[0][0],
                item[0][1],
                item[0][2] is None,
                item[0][2] or 0,
            ),
        )
        with connection.cursor() as cursor:
            for (broker, night, lag), count in ordered:
                cursor.execute(sql, [broker, night, lag, count])


class ConsumerLastCommit(models.Model):
    """When one consumer instance last committed a batch from one broker.

    Several consumer processes share each broker's partitions, so a process
    may hold none of a broker's partitions and hear nothing from it while
    the others take its alerts. The silence check therefore reads each
    broker's latest commit across every instance here, not one process's
    own activity. Each batch updates its instance's row inside the batch's
    transaction, just before it commits. A broker no instance has ever
    committed gets a baseline row when a consumer starts reading it (see
    ``baseline``), so its silence is measured from then rather than not at
    all.

    Attributes:
        broker: The configured broker name.
        instance: The consumer instance: host name and process id.
        committed_at: When that instance's latest batch from the broker
            committed, on the consumer's clock; for a baseline row, when the
            instance started reading the broker.
    """

    broker = models.CharField(max_length=64)
    instance = models.CharField(max_length=255)
    committed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["broker", "instance"], name="unique_last_commit_per_instance"
            )
        ]

    @classmethod
    def record(cls, broker: str, instance: str, committed_at: datetime) -> None:
        """Set an instance's last-commit time for a broker.

        Call it inside the batch's transaction, so a rollback drops it too.

        Args:
            broker: The configured broker name.
            instance: The consumer instance.
            committed_at: When the batch commits.
        """
        cls.objects.bulk_create(
            [cls(broker=broker, instance=instance, committed_at=committed_at)],
            update_conflicts=True,
            unique_fields=["broker", "instance"],
            update_fields=["committed_at"],
        )

    @classmethod
    def baseline(cls, brokers: list[str], instance: str, started: datetime) -> None:
        """Record a start time for each broker no instance has committed yet.

        Without a row a broker has no last-commit age at all, so a broker
        that never delivers could never be reported silent. A broker that
        already has a row, from any instance, is left alone.

        Args:
            brokers: The configured broker names the instance reads.
            instance: The consumer instance.
            started: When the instance started reading them.
        """
        committed = set(
            cls.objects.filter(broker__in=brokers).values_list("broker", flat=True)
        )
        cls.objects.bulk_create(
            [
                cls(broker=broker, instance=instance, committed_at=started)
                for broker in brokers
                if broker not in committed
            ],
            ignore_conflicts=True,
        )

    @classmethod
    def latest(cls, brokers: list[str]) -> dict[str, datetime]:
        """Each broker's latest commit across every instance.

        Args:
            brokers: The configured broker names to look up.

        Returns:
            Broker name to its latest commit time; a broker no instance has
            committed is absent.
        """
        rows = (
            cls.objects.filter(broker__in=brokers)
            .values("broker")
            .annotate(latest=models.Max("committed_at"))
        )
        return {row["broker"]: row["latest"] for row in rows}


class ConsumerHeartbeat(models.Model):
    """When one consumer instance last reported that its loop is running.

    A broker's last commit says when its alerts last arrived, not whether
    the consumer is still reading: when Rubin sends nothing, every broker
    goes quiet while the consumer is healthy. The heartbeat is written
    at the start of a cycle, at most once a heartbeat interval, whether or
    not anything arrived, so a stale one means the consumer itself has
    stopped.

    Attributes:
        instance: The consumer instance: host name and process id.
        beat_at: When it last recorded a heartbeat, on the consumer's clock.
    """

    instance = models.CharField(max_length=255, unique=True)
    beat_at = models.DateTimeField()

    @classmethod
    def beat(cls, instance: str, beat_at: datetime) -> None:
        """Set an instance's heartbeat time.

        Args:
            instance: The consumer instance.
            beat_at: The time to record.
        """
        cls.objects.bulk_create(
            [cls(instance=instance, beat_at=beat_at)],
            update_conflicts=True,
            unique_fields=["instance"],
            update_fields=["beat_at"],
        )


class ComparisonRow(models.Model):
    """One later measurement compared with the forecast made before it.

    Rows are derived data: the comparison refresh rebuilds an object's rows
    whenever its forecasts or measurements change. Each row copies what it
    shows, so reading the comparison never joins back to detections, points
    or forecast payloads. It holds no reference to the light-curve point, so
    deleting a point is never blocked by a stored comparison.

    Attributes:
        dia_object_id: The object's ``diaObjectId``.
        band: The measurement's band.
        observed_mjd: When the measurement was observed, MJD TAI.
        observed_flux: The measured flux, nJy.
        observed_flux_err: Its uncertainty, nJy.
        deployment: The deployment whose forecast it is compared with.
        head: That forecast's head.
        forecast_dia_source_id: The forecast detection's ``diaSourceId``.
        forecast_night: The night the forecast detection was observed.
        forecast_flux: The forecast flux at the measurement, nJy.
        forecast_flux_err: The forecast uncertainty there, nJy.
        residual: Observed minus forecast, over the forecast uncertainty.
        abs_residual: The residual's absolute value, for ordering.
        bin: The residual's histogram bin; ``-1`` below the plotted range and
            the bin count above it.
        abs_error: How far the forecast flux is from the measured flux, nJy.
        shared: Whether the measurement is in the shared set of the two
            compared deployments.
    """

    dia_object_id = models.BigIntegerField()
    band = models.CharField(max_length=8)
    observed_mjd = models.FloatField()
    observed_flux = models.FloatField()
    observed_flux_err = models.FloatField()
    deployment = models.ForeignKey(ModelDeployment, on_delete=models.PROTECT)
    head = models.CharField(max_length=64)
    forecast_dia_source_id = models.BigIntegerField()
    forecast_night = models.DateField()
    forecast_flux = models.FloatField()
    forecast_flux_err = models.FloatField()
    residual = models.FloatField()
    abs_residual = models.FloatField()
    bin = models.IntegerField()
    abs_error = models.FloatField()
    shared = models.BooleanField()

    class Meta:
        indexes = [
            models.Index(fields=["dia_object_id"], name="seldon_comparison_object"),
            models.Index(
                models.F("abs_residual").desc(),
                models.F("id").asc(),
                name="seldon_comparison_worst",
            ),
            models.Index(fields=["forecast_night"], name="seldon_comparison_night"),
        ]


class ComparisonCount(models.Model):
    """How many stored comparison rows fall in one night, deployment, band, bin.

    Kept in step with :class:`ComparisonRow` by the comparison refresh, so a
    request totals and draws histograms from at most a few hundred counts
    per night rather than from every stored row.

    Attributes:
        forecast_night: The forecast detection's night.
        deployment: The deployment whose forecasts the rows compare.
        band: The measurement's band.
        bin: The histogram bin, as on :class:`ComparisonRow`.
        shared: Whether the rows are in the shared set.
        count: How many rows.
    """

    forecast_night = models.DateField()
    deployment = models.ForeignKey(ModelDeployment, on_delete=models.PROTECT)
    band = models.CharField(max_length=8)
    bin = models.IntegerField()
    shared = models.BooleanField()
    count = models.IntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["forecast_night", "deployment", "band", "bin", "shared"],
                name="unique_comparison_count_per_key",
            )
        ]


class ComparisonPair(models.Model):
    """One shared measurement, as both compared deployments forecast it.

    Derived data, rebuilt with the object's :class:`ComparisonRow` rows.

    Attributes:
        dia_object_id: The object's ``diaObjectId``.
        forecast_night: The night the shared forecast detection was observed.
        band: The measurement's band.
        older_deployment: The earlier-registered compared deployment.
        newer_deployment: The later-registered compared deployment.
        older_abs_error: The older deployment's absolute error, nJy.
        newer_abs_error: The newer deployment's absolute error, nJy.
    """

    dia_object_id = models.BigIntegerField()
    forecast_night = models.DateField()
    band = models.CharField(max_length=8)
    older_deployment = models.ForeignKey(
        ModelDeployment, on_delete=models.PROTECT, related_name="+"
    )
    newer_deployment = models.ForeignKey(
        ModelDeployment, on_delete=models.PROTECT, related_name="+"
    )
    older_abs_error = models.FloatField()
    newer_abs_error = models.FloatField()

    class Meta:
        indexes = [
            models.Index(fields=["dia_object_id"], name="seldon_comparison_pair_obj"),
            models.Index(
                fields=["forecast_night", "band"], name="seldon_comparison_pair_night"
            ),
        ]


class ComparisonFingerprint(models.Model):
    """What an object's comparison rows were computed from.

    The refresh recomputes an object when its current fingerprint differs.
    Ids come from sequences, so any new forecast or point raises a largest
    id and any deletion lowers a count.

    Attributes:
        dia_object_id: The object's ``diaObjectId``.
        product_count: How many flux forecasts it had.
        product_max_id: The largest of their ids.
        point_count: How many light-curve points it had.
        point_max_id: The largest of their ids.
        refreshed_at: When its rows were last computed.
    """

    dia_object_id = models.BigIntegerField(unique=True)
    product_count = models.IntegerField()
    product_max_id = models.BigIntegerField()
    point_count = models.IntegerField()
    point_max_id = models.BigIntegerField()
    refreshed_at = models.DateTimeField()


class ComparisonState(models.Model):
    """The stored comparison's rules version and freshness; one row.

    Attributes:
        rules_version: The comparison rules the stored rows follow.
        compared: The compared deployments' ids, earlier-registered first.
        complete: Whether every object has been computed under those rules.
        updated_at: When a refresh last ended with nothing left to compute.
    """

    rules_version = models.IntegerField()
    compared = models.JSONField(default=list)
    complete = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)


class NightSummary(models.Model):
    """One night's stored Nights summary, as the live summary computed it.

    Rows are derived data: the ``summarize_nights`` job recomputes a night
    whenever its fingerprint (the counts its figures are computed from)
    changes, so a Nights request reads stored figures instead of every
    product, delivery and detection of the nights it covers. Alert counts
    are not stored here; a request sums them from :class:`IntakeLagCount`.

    Attributes:
        night: The night, named by its start date.
        figures: The night's detections, heads and latency, exactly as the
            live summary gives them.
        fingerprint: The counts the figures were computed from.
        rules_version: The summary rules the figures follow.
        summarized_at: When the figures were computed.
    """

    night = models.DateField(unique=True)
    figures = models.JSONField()
    fingerprint = models.JSONField()
    rules_version = models.IntegerField()
    summarized_at = models.DateTimeField()


class NightSummaryState(models.Model):
    """Where the stored Nights summaries stand; one row.

    Attributes:
        first_night: The earliest night with data, from which every night
            through the current one gets a stored summary.
        checked_at: When a ``summarize_nights`` run last ended with every
            night's stored summary up to date.
    """

    first_night = models.DateField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)


class ClassScore(models.Model):
    """One deployment head's latest class probabilities for one object.

    Rows are derived data: the ``summarize_nights`` job keeps, per object,
    deployment and head, the class product of the latest detection, so a
    class search ranks one small row per object instead of every product.
    Latest means the latest ``(observed_mjd, dia_source_id)``, not the last
    product stored.

    Attributes:
        rubin_object: The object scored.
        deployment: The deployment that scored it.
        head: The head's name.
        product: The product the scores come from.
        dia_source_id: The ``diaSourceId`` of the detection it was run on.
        observed_mjd: That detection's observation time, an MJD in TAI.
        probabilities: Class name to probability.
        predicted_class: The class with the highest probability.
        n_points: How many light-curve points the packet held.
        caveats: The product's caveats.
        sparse: Whether they include the sparse-light-curve caveat.
    """

    rubin_object = models.ForeignKey(
        RubinObject, on_delete=models.CASCADE, related_name="class_scores"
    )
    deployment = models.ForeignKey(ModelDeployment, on_delete=models.CASCADE)
    head = models.CharField(max_length=64)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="+")
    dia_source_id = models.BigIntegerField()
    observed_mjd = models.FloatField()
    probabilities = models.JSONField()
    predicted_class = models.CharField(max_length=128)
    n_points = models.PositiveIntegerField()
    caveats = models.JSONField(default=list)
    sparse = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rubin_object", "deployment", "head"],
                name="unique_class_score_per_head",
            )
        ]
        indexes = [
            models.Index(
                fields=["deployment", "head", "observed_mjd"],
                name="seldon_class_score_period",
            )
        ]


class ClassScoreState(models.Model):
    """Where the stored class scores stand; one row.

    Attributes:
        watermark: Every product with this id or a lower one has been read,
            including any whose transaction was still open at the time.
        complete: Whether a run has ever read every product.
        refreshed_at: When the last run that read every product started.
        rules_version: Which version of the rules the products up to the
            watermark were read by; see ``seldon.read.class_store``.
    """

    watermark = models.BigIntegerField(default=0)
    complete = models.BooleanField(default=False)
    refreshed_at = models.DateTimeField(null=True, blank=True)
    # The database default lets the release before this field insert a row.
    rules_version = models.PositiveSmallIntegerField(default=1, db_default=1)


class ToolCall(models.Model):
    """One call of a chat tool, kept to learn how the tools are used.

    Nothing here says who called: no address, header, client name or session.
    ``summarize_nights`` deletes a row after
    ``settings.API_LIMITS.tool_call_retention_days``.

    Attributes:
        called_at: When the call was answered.
        tool: The tool.
        arguments: The arguments the tool declares, each cut to a fixed
            length.
        undeclared: The names, not the values, of any other arguments.
        results: How many objects or nights the answer held; ``None`` for an
            error or an answer that is not a list.
        outcome: ``ok``, or the error's code.
        seconds: How long the answer took.
    """

    called_at = models.DateTimeField(db_index=True)
    tool = models.CharField(max_length=64)
    arguments = models.JSONField(default=dict)
    undeclared = models.JSONField(default=list)
    results = models.PositiveIntegerField(null=True, blank=True)
    outcome = models.CharField(max_length=64)
    seconds = models.FloatField()
