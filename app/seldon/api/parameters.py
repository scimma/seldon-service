"""Read the values a caller sent, over REST or from a chat tool.

Both refuse the same values with the same error, naming the parameter.
"""

import re
from datetime import date, timedelta

from django.utils import timezone

from seldon.api.errors import ApiError
from seldon.models import night_of

#: The years a night may fall in; dates near the calendar's ends would
#: overflow the arithmetic on ranges.
NIGHT_YEARS = range(1900, 2200)


def invalid(name: str, expected: str, maximum: int | None = None) -> ApiError:
    """Build the error for a parameter that cannot be read.

    Args:
        name: The parameter's name.
        expected: What it should have been.
        maximum: The largest value or number allowed, when that was exceeded,
            for a program to read.

    Returns:
        The ``invalid_parameter`` error.
    """
    return ApiError(
        "invalid_parameter",
        f"{name} must be {expected}.",
        params=[name],
        extra=None if maximum is None else {"maximum": maximum},
    )


def parse_night(value: str, name: str) -> date:
    """Read a night's name.

    Args:
        value: The text.
        name: The parameter's name, for the error.

    Returns:
        The night.

    Raises:
        ApiError: If it is not a ``YYYY-MM-DD`` date in ``NIGHT_YEARS``.
    """
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise invalid(name, "a date written YYYY-MM-DD")
    try:
        night = date.fromisoformat(value)
    except ValueError:
        raise invalid(name, "a date written YYYY-MM-DD") from None
    if night.year not in NIGHT_YEARS:
        raise invalid(
            name, f"a date from the years {NIGHT_YEARS[0]} to {NIGHT_YEARS[-1]}"
        )
    return night


def night_range(
    from_night: str | None, to_night: str | None, default_nights: int, most: int
) -> tuple[date, date]:
    """Read a range of nights.

    Args:
        from_night: The first night's name, or ``None``.
        to_night: The last night's name, or ``None`` for the current night.
        default_nights: How many nights back a missing ``from_night`` reaches,
            counting the last night; never more than ``most``.
        most: The most nights a range may span.

    Returns:
        The first and last night, inclusive.

    Raises:
        ApiError: ``invalid_parameter`` for an unreadable, reversed or too
            long range.
    """
    last = (
        night_of(timezone.now())
        if to_night is None
        else parse_night(to_night, "to_night")
    )
    first = (
        last - timedelta(days=min(default_nights, most) - 1)
        if from_night is None
        else parse_night(from_night, "from_night")
    )
    if first > last:
        raise invalid("from_night", "on or before to_night")
    if (last - first).days + 1 > most:
        raise invalid(
            "from_night", f"among the {most} nights that end with to_night", most
        )
    return first, last
