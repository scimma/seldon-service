"""Add the compact point set, the cross-object table, and the release marker.

The array starts nullable so the next migration can fill it from the
per-point link table; the one after that drops the links and makes the
array required. Every step here is reversible, so a failed conversion can
be backed out to the previous schema before the previous image runs again.
"""

import django.contrib.postgres.fields
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("seldon", "0013_night_summaries"),
    ]

    operations = [
        migrations.AddField(
            model_name="delivery",
            name="point_ids",
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.BigIntegerField(), blank=True, null=True, size=None
            ),
        ),
        migrations.AddField(
            model_name="detection",
            name="light_curve_released_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="DeliveryCrossPoint",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "delivery",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cross_points",
                        to="seldon.delivery",
                    ),
                ),
                (
                    "point",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cross_deliveries",
                        to="seldon.lightcurvepoint",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("delivery", "point"),
                        name="unique_cross_point_per_delivery",
                    )
                ],
            },
        ),
    ]
