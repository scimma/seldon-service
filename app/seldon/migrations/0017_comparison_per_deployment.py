"""Split the stored comparison by deployment and add the shared set.

The stored comparison is derived data and its rules version changes with
this release, so the refresh would clear and rebuild it anyway. Clearing it
here first lets the new required columns go in without defaults; the
comparison reads as still being built until the consumer's refresh has
recomputed every object. Going back clears it again first, because two
deployments' counts would break the previous release's unique key.
"""

import django.db.models.deletion
from django.db import migrations, models


def clear_comparison(apps, schema_editor) -> None:
    """Delete every stored comparison row, count, pair, fingerprint and state.

    Args:
        apps: The historical app registry.
        schema_editor: The schema editor (unused).
    """
    for name in (
        "ComparisonRow",
        "ComparisonCount",
        "ComparisonFingerprint",
        "ComparisonState",
        "ComparisonPair",
    ):
        try:
            model = apps.get_model("seldon", name)
        except LookupError:
            continue
        model.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("seldon", "0016_drop_delivery_points"),
    ]

    operations = [
        migrations.RunPython(clear_comparison, migrations.RunPython.noop),
        migrations.AddField(
            model_name="comparisonrow",
            name="abs_error",
            field=models.FloatField(),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="comparisonrow",
            name="shared",
            field=models.BooleanField(),
            preserve_default=False,
        ),
        migrations.RemoveConstraint(
            model_name="comparisoncount",
            name="unique_comparison_count_per_night_band_bin",
        ),
        migrations.AddField(
            model_name="comparisoncount",
            name="deployment",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                to="seldon.modeldeployment",
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="comparisoncount",
            name="shared",
            field=models.BooleanField(),
            preserve_default=False,
        ),
        migrations.AddConstraint(
            model_name="comparisoncount",
            constraint=models.UniqueConstraint(
                fields=("forecast_night", "deployment", "band", "bin", "shared"),
                name="unique_comparison_count_per_key",
            ),
        ),
        migrations.AddField(
            model_name="comparisonstate",
            name="compared",
            field=models.JSONField(default=list),
        ),
        migrations.CreateModel(
            name="ComparisonPair",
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
                ("dia_object_id", models.BigIntegerField()),
                ("forecast_night", models.DateField()),
                ("band", models.CharField(max_length=8)),
                ("older_abs_error", models.FloatField()),
                ("newer_abs_error", models.FloatField()),
                (
                    "older_deployment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="seldon.modeldeployment",
                    ),
                ),
                (
                    "newer_deployment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="seldon.modeldeployment",
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["dia_object_id"], name="seldon_comparison_pair_obj"
                    ),
                    models.Index(
                        fields=["forecast_night", "band"],
                        name="seldon_comparison_pair_night",
                    ),
                ],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, clear_comparison),
    ]
