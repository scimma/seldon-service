"""Whether the database has been migrated to the code that is running.

Only the consumer applies migrations, when it starts. Other processes on a
new image (forecast workers, scheduled jobs) can start before it has, and
would then read columns or tables that do not exist yet. They check here
first.
"""

import logging
import time
from collections.abc import Callable

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

logger = logging.getLogger("seldon")

#: Seconds between checks while waiting for the consumer to migrate.
WAIT_INTERVAL_SECONDS = 10.0


def unapplied_migrations() -> int:
    """Count the migrations this code has that the database does not.

    Returns:
        How many migrations are still to be applied.
    """
    executor = MigrationExecutor(connection)
    return len(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def wait_for_migrations(
    sleep: Callable[[float], None] = time.sleep,
    interval: float = WAIT_INTERVAL_SECONDS,
) -> None:
    """Return once every migration this code has is applied.

    Args:
        sleep: Waits the given seconds between checks.
        interval: Seconds between checks.
    """
    pending = unapplied_migrations()
    while pending:
        logger.info(
            "Waiting for the consumer to apply %d migrations before starting",
            pending,
        )
        sleep(interval)
        pending = unapplied_migrations()
