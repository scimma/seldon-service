"""Add the records of chat tool calls."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("seldon", "0018_class_scores"),
    ]

    operations = [
        migrations.CreateModel(
            name="ToolCall",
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
                ("called_at", models.DateTimeField(db_index=True)),
                ("tool", models.CharField(max_length=64)),
                ("arguments", models.JSONField(default=dict)),
                ("undeclared", models.JSONField(default=list)),
                ("results", models.PositiveIntegerField(blank=True, null=True)),
                ("outcome", models.CharField(max_length=64)),
                ("seconds", models.FloatField()),
            ],
        ),
    ]
