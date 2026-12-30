"""Read-only queries over the stored records, returning plain dictionaries.

The ``alert_report`` command and the web API both call these, so they report
the same numbers. Nothing here writes.

Nights follow Rubin's dayObs, as the SCiMMA crossmatch service does: a night
runs from 12:00 UTC to 12:00 UTC and is named by the date at its start.
A detection's night comes from its observation time, an MJD in TAI, turned
into UTC by subtracting the 37-second TAI-UTC offset in force since 2017.

Light-curve fluxes are stored in nJy, whose AB zero point is 31.4. A
forecast states the zero point of its own flux, so a forecast is converted
to nJy through that zero point before it is set beside measurements.

This module holds the helpers the query modules share.
"""

import math
import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.db.models import QuerySet

from seldon.domain.intake.light_curve import LSST_ZERO_POINT
from seldon.domain.intake.time_scales import TAI_MINUS_UTC_SECONDS
from seldon.models import (
    NIGHT_START,
    Delivery,
    Detection,
    HeadRefusal,
    OutcomeClaim,
    Product,
    ProductFailure,
)

#: MJD zero, as a UTC time.
MJD_EPOCH = datetime(1858, 11, 17, tzinfo=UTC)

MAX_INTEGER = 2**63 - 1

TAI_MINUS_UTC = timedelta(seconds=TAI_MINUS_UTC_SECONDS)

#: The unit light-curve fluxes are stored in.
FLUX_UNIT = "nJy"

#: Claim states that settle an outcome, with the name each is counted under.
SETTLED = {
    OutcomeClaim.State.PRODUCT: "products",
    OutcomeClaim.State.REFUSAL: "refusals",
    OutcomeClaim.State.FAILURE: "failures",
}


#: What :func:`parse_whole` accepts, for the errors that refuse an identifier.
IDENTIFIER_RULE = "1 to 19 decimal digits, below 2^63"


def parse_whole(text: str) -> int | None:
    """Read a whole number, such as a Rubin identifier, in decimal digits.

    Args:
        text: The text.

    Returns:
        The number, or ``None`` when the text is not decimal digits or the
        number does not fit in a signed 64-bit integer, the largest that a
        Rubin identifier or a database offset can be.
    """
    if not re.fullmatch(r"[0-9]{1,19}", text) or int(text) > MAX_INTEGER:
        return None
    return int(text)


@dataclass
class HeadTimeline:
    """When a deployment head was enabled, and when it was retired.

    Attributes:
        times: When each of its revisions took effect, oldest first.
        states: Whether each revision enabled it.
        retired_at: When its deployment was retired, or ``None``.
    """

    times: list[datetime] = field(default_factory=list)
    states: list[bool] = field(default_factory=list)
    retired_at: datetime | None = None

    def owes(self, state: str, owed_at: datetime | None, released: bool) -> bool:
        """Say whether the head owes a detection it has no claim for.

        Args:
            state: The detection's state.
            owed_at: When the detection became owed, or ``None``.
            released: Whether its light curve was released; such a
                detection is never claimed.

        Returns:
            Whether the detection is owed, can still be claimed, and became
            owed while the head was enabled and before it was retired.
        """
        if state != Detection.State.OWED or owed_at is None or released:
            return False
        if self.retired_at is not None and owed_at >= self.retired_at:
            return False
        in_effect = bisect_right(self.times, owed_at) - 1
        return in_effect >= 0 and self.states[in_effect]


def head_timelines(revisions: QuerySet) -> dict[tuple[int, str], HeadTimeline]:
    """Read when deployment heads were enabled.

    Args:
        revisions: The head revisions to read, as a query.

    Returns:
        The timeline of each (deployment id, head).
    """
    timelines: dict[tuple[int, str], HeadTimeline] = defaultdict(HeadTimeline)
    for deployment, head, effective_at, enabled, retired_at in revisions.order_by(
        "effective_at", "pk"
    ).values_list(
        "deployment_id", "head", "effective_at", "enabled", "deployment__retired_at"
    ):
        timeline = timelines[(deployment, head)]
        timeline.times.append(effective_at)
        timeline.states.append(enabled)
        timeline.retired_at = retired_at
    return dict(timelines)


def brokers_by(key: str, **filters: Any) -> dict[int, list[str]]:
    """Group the brokers that delivered detections.

    Args:
        key: The delivery field to group by, such as ``detection_id``.
        **filters: Filters on the deliveries.

    Returns:
        The brokers per value of the key; an empty list for any other.
    """
    found: dict[int, list[str]] = defaultdict(list)
    for value, broker in Delivery.objects.filter(**filters).values_list(key, "broker"):
        found[value].append(broker)
    return found


def mjd_to_utc(mjd_tai: float) -> datetime:
    """Turn an MJD on the TAI scale into a UTC time.

    Args:
        mjd_tai: The MJD, in TAI.

    Returns:
        The aware UTC datetime.
    """
    return MJD_EPOCH + timedelta(days=mjd_tai) - TAI_MINUS_UTC


def utc_to_mjd(utc: datetime) -> float:
    """Turn a UTC time into an MJD on the TAI scale.

    Args:
        utc: The aware time.

    Returns:
        The MJD, in TAI.
    """
    return (utc + TAI_MINUS_UTC - MJD_EPOCH) / timedelta(days=1)


def night_start(night: date) -> datetime:
    """Give the moment a night starts.

    Args:
        night: The night's name.

    Returns:
        12:00 UTC on that date.
    """
    return datetime(night.year, night.month, night.day, tzinfo=UTC) + NIGHT_START


def iso(moment: datetime | None) -> str | None:
    """Write a time as ISO 8601 in UTC.

    Args:
        moment: The time, or ``None``.

    Returns:
        The text, or ``None``.
    """
    return None if moment is None else moment.astimezone(UTC).isoformat()


def percentile_value(values: list[float], percentile: float) -> float | None:
    """Take a percentile by nearest rank.

    Args:
        values: The values, in any order.
        percentile: The percentile, above 0 and at most 100.

    Returns:
        The smallest value with at least ``percentile`` percent of the values
        at or below it, or ``None`` when there are no values.
    """
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile / 100 * len(ordered)))
    return ordered[rank - 1]


def settled_outcome(claim: OutcomeClaim) -> Product | HeadRefusal | ProductFailure:
    """Return the product, refusal, or failure that settled a claim.

    Args:
        claim: A claim no longer due.

    Returns:
        Its outcome.
    """
    if claim.state == OutcomeClaim.State.PRODUCT:
        return claim.product
    if claim.state == OutcomeClaim.State.REFUSAL:
        return claim.refusal
    return claim.failure


def deployment_label(package_name: str, package_version: str) -> str:
    """Name a deployment the way reports print it.

    Args:
        package_name: The package's name.
        package_version: Its version.

    Returns:
        The name and version, separated by a space.
    """
    return f"{package_name} {package_version}"


def to_light_curve_unit(value: float, zero_point: float) -> float:
    """Convert a flux at an AB zero point to the unit light curves are in.

    A flux ``f`` at zero point ``z`` is the AB magnitude ``z - 2.5 log10 f``;
    the same magnitude in nJy is ``f * 10 ** (0.4 * (31.4 - z))``. The
    factor applies to a flux uncertainty the same way.

    Args:
        value: The flux or its uncertainty.
        zero_point: The AB magnitude zero point it is given at.

    Returns:
        The same quantity in nJy.
    """
    if zero_point == LSST_ZERO_POINT:
        return value
    return value * 10 ** (0.4 * (LSST_ZERO_POINT - zero_point))
