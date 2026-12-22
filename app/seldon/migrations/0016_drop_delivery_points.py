"""Drop the per-point link table and make the compact point set required.

The previous migration copied every link into the deliveries' arrays and
checked them, so the link table can go. Dropping it returns its space to
the operating system at once. This step is not reversible: going back needs
the dump taken before the window.
"""

import django.contrib.postgres.fields
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("seldon", "0015_convert_delivery_points"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="delivery",
            name="points",
        ),
        migrations.AlterField(
            model_name="delivery",
            name="point_ids",
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.BigIntegerField(),
                blank=True,
                default=list,
                size=None,
            ),
        ),
    ]
