"""Copy every delivery's per-point links into its compact point set.

Each delivery's array gets the sorted primary keys of the points it is
linked to (an empty array when it has none), and each link to a point
stored under another object than the delivery's detection also gets a
cross-object row. The work runs in batches of deliveries, each committed on
its own, so a long conversion does not hold one transaction open; every
statement skips what is already converted, so a rerun after an interruption
continues where it stopped.

A parity check ends the migration: every delivery's array must equal its
linked points, and the cross-object rows must equal its links to other
objects' points. Any mismatch raises, the migration stays unapplied, and the
link table is left in place for the next attempt or for a rollback.

Run it with writers held: the consumer applies migrations on start, so
intake waits for this conversion, and no other process may write deliveries
while it runs.
"""

import logging
from typing import Any

from django.db import migrations, transaction

logger = logging.getLogger("seldon.migrations")

#: Deliveries converted per committed batch.
BATCH_SIZE = 5000

FILL_ARRAYS = """
    UPDATE seldon_delivery d
    SET point_ids = COALESCE(
        (SELECT array_agg(t.lightcurvepoint_id ORDER BY t.lightcurvepoint_id)
         FROM seldon_delivery_points t
         WHERE t.delivery_id = d.id),
        '{}'::bigint[])
    WHERE d.id >= %(low)s AND d.id < %(high)s AND d.point_ids IS NULL
"""

#: A link is cross-object when its point is stored under a different
#: object than the one the delivery's detection belongs to.
CROSS_LINKS = """
    SELECT t.delivery_id, t.lightcurvepoint_id
    FROM seldon_delivery_points t
    JOIN seldon_delivery d ON d.id = t.delivery_id
    JOIN seldon_detection x ON x.id = d.detection_id
    JOIN seldon_rubinobject o ON o.id = x.rubin_object_id
    JOIN seldon_lightcurvepoint p ON p.id = t.lightcurvepoint_id
    WHERE p.dia_object_id <> o.dia_object_id
"""

FILL_CROSS = (
    "INSERT INTO seldon_deliverycrosspoint (delivery_id, point_id) "
    + CROSS_LINKS
    + " AND t.delivery_id >= %(low)s AND t.delivery_id < %(high)s"
    + " ON CONFLICT (delivery_id, point_id) DO NOTHING"
)

ARRAY_MISMATCHES = """
    SELECT count(*) FROM seldon_delivery d
    WHERE d.point_ids IS DISTINCT FROM COALESCE(
        (SELECT array_agg(t.lightcurvepoint_id ORDER BY t.lightcurvepoint_id)
         FROM seldon_delivery_points t
         WHERE t.delivery_id = d.id),
        '{}'::bigint[])
"""

CROSS_MISMATCHES = (
    "WITH links AS MATERIALIZED ("
    + CROSS_LINKS
    + "), stored AS (SELECT delivery_id, point_id FROM seldon_deliverycrosspoint)"
    " SELECT (SELECT count(*) FROM (SELECT * FROM links EXCEPT SELECT * FROM stored) m)"
    " + (SELECT count(*) FROM (SELECT * FROM stored EXCEPT SELECT * FROM links) e)"
)


def convert(apps: Any, schema_editor: Any) -> None:
    """Fill every delivery's point set from its links, then check parity.

    Args:
        apps: The historical model registry (unused; the work is SQL).
        schema_editor: The editor whose connection runs the statements.

    Raises:
        RuntimeError: If any array or cross-object row disagrees with the
            links it was copied from.
    """
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT min(id), max(id) FROM seldon_delivery")
        first, last = cursor.fetchone()
        if first is not None:
            for low in range(first, last + 1, BATCH_SIZE):
                bounds = {"low": low, "high": low + BATCH_SIZE}
                with transaction.atomic(using=schema_editor.connection.alias):
                    cursor.execute(FILL_ARRAYS, bounds)
                    cursor.execute(FILL_CROSS, bounds)
            logger.info("Converted point sets for deliveries %s to %s", first, last)
        cursor.execute(ARRAY_MISMATCHES)
        arrays = cursor.fetchone()[0]
        cursor.execute(CROSS_MISMATCHES)
        cross = cursor.fetchone()[0]
    if arrays or cross:
        raise RuntimeError(
            f"Point-set conversion does not match the links: {arrays} deliveries "
            f"with a different set, {cross} cross-object rows missing or extra. "
            "The link table is unchanged."
        )


def unconvert(apps: Any, schema_editor: Any) -> None:
    """Undo the conversion so the previous schema's code can run again.

    Args:
        apps: The historical model registry (unused).
        schema_editor: The editor whose connection runs the statements.
    """
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("DELETE FROM seldon_deliverycrosspoint")
        cursor.execute("UPDATE seldon_delivery SET point_ids = NULL")


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("seldon", "0014_delivery_point_ids"),
    ]

    operations = [
        migrations.RunPython(convert, unconvert),
    ]
