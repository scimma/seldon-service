"""Add each object's latest class scores, and where their refresh stands.

Both tables start empty; ``summarize_nights`` fills them.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("seldon", "0017_comparison_per_deployment"),
    ]

    operations = [
        migrations.CreateModel(
            name="ClassScoreState",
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
                ("watermark", models.BigIntegerField(default=0)),
                ("complete", models.BooleanField(default=False)),
                ("refreshed_at", models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name="ClassScore",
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
                ("head", models.CharField(max_length=64)),
                ("dia_source_id", models.BigIntegerField()),
                ("observed_mjd", models.FloatField()),
                ("probabilities", models.JSONField()),
                ("predicted_class", models.CharField(max_length=128)),
                ("n_points", models.PositiveIntegerField()),
                ("caveats", models.JSONField(default=list)),
                ("sparse", models.BooleanField()),
                (
                    "deployment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="seldon.modeldeployment",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="seldon.product",
                    ),
                ),
                (
                    "rubin_object",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="class_scores",
                        to="seldon.rubinobject",
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["deployment", "head", "observed_mjd"],
                        name="seldon_class_score_period",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("rubin_object", "deployment", "head"),
                        name="unique_class_score_per_head",
                    )
                ],
            },
        ),
    ]
