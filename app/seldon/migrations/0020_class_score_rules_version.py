"""Record which rules the stored class scores were read by.

Rows already there get version 1, so the next ``summarize_nights`` run of
this release reads every product again and marks those whose light curve has
only negative flux.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("seldon", "0019_tool_calls"),
    ]

    operations = [
        migrations.AddField(
            model_name="classscorestate",
            name="rules_version",
            field=models.PositiveSmallIntegerField(db_default=1, default=1),
        ),
    ]
