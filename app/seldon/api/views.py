"""Views of the read-only JSON API.

Each view checks its parameters, calls the read module, and returns its
dictionary as JSON. Night ranges are given as ``from_night`` and
``to_night`` (``YYYY-MM-DD``, inclusive, nights named as the read module
names them); a missing ``to_night`` is the current night and a missing
``from_night`` reaches back the endpoint's default number of nights. A
range may span at most ``settings.API_LIMITS.api_max_nights`` nights, and a
default longer than that is shortened to it. Lists page with ``limit`` (at
most ``api_page_max``; a larger one is refused) and ``offset``, and report
their total.

An object's detail carries the flux grid of only each deployment head's
newest flux forecast. Any other is read from
``objects/<dia_object_id>/forecasts/<dia_source_id>`` with the
``package_name``, ``package_version`` and ``head`` that name it, all
three required.
"""

import re
from datetime import date, timedelta

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from seldon.api.errors import ApiError
from seldon.api.guard import api_endpoint, api_response
from seldon.models import night_of
from seldon.read import parse_whole
from seldon.read.class_search import CLASS_SEARCH_NIGHTS, class_search
from seldon.read.comparison import stored_comparison
from seldon.read.forecasts import object_forecasts
from seldon.read.nights import nightly_summary
from seldon.read.objects import (
    forecast_grid,
    object_detail,
    recent_objects,
    search_objects,
)
from seldon.read.service import service_description

#: Nights the object list covers by default: the last 3.
OBJECT_NIGHTS = 3

#: Nights the comparison covers by default: the last 30.
COMPARISON_NIGHTS = 30

#: Nights the nightly summary covers by default: the last 14.
SUMMARY_NIGHTS = 14

#: The years a night may fall in; dates near the calendar's ends would
#: overflow the arithmetic on ranges.
NIGHT_YEARS = range(1900, 2200)

#: The default page size of a list.
DEFAULT_LIMIT = 50


def _invalid(name: str, expected: str, maximum: int | None = None) -> ApiError:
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


def _identifier(value: str, name: str) -> int:
    """Read a Rubin identifier written in decimal.

    Args:
        value: The text.
        name: The parameter's name, for the error.

    Returns:
        The identifier.

    Raises:
        ApiError: If it is not a decimal integer that fits in 64 bits.
    """
    identifier = parse_whole(value)
    if identifier is None:
        raise _invalid(name, "a decimal integer below 2^63")
    return identifier


def _required_text(request: HttpRequest, name: str) -> str:
    """Read a query parameter that must be given and not empty.

    Args:
        request: The request.
        name: The parameter's name.

    Returns:
        Its value.

    Raises:
        ApiError: If it is missing or empty.
    """
    value = request.GET.get(name, "")
    if not value:
        raise _invalid(name, "given and not empty")
    return value


def _optional_text(request: HttpRequest, name: str) -> str | None:
    """Read a query parameter that may be left out but not be empty.

    Args:
        request: The request.
        name: The parameter's name.

    Returns:
        Its value, or ``None`` when it is not given.

    Raises:
        ApiError: If it is given and empty.
    """
    return _required_text(request, name) if name in request.GET else None


def _night(value: str, name: str) -> date:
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
        raise _invalid(name, "a date written YYYY-MM-DD")
    try:
        night = date.fromisoformat(value)
    except ValueError:
        raise _invalid(name, "a date written YYYY-MM-DD") from None
    if night.year not in NIGHT_YEARS:
        raise _invalid(
            name, f"a date from the years {NIGHT_YEARS[0]} to {NIGHT_YEARS[-1]}"
        )
    return night


def _night_range(request: HttpRequest, default_nights: int) -> tuple[date, date]:
    """Read the night range a request asks for.

    Args:
        request: The request.
        default_nights: How many nights back a missing ``from_night`` reaches,
            counting the last night; never more than a range may span.

    Returns:
        The first and last night, inclusive.

    Raises:
        ApiError: ``invalid_parameter`` for an unreadable, reversed or too
            long range.
    """
    most = settings.API_LIMITS.api_max_nights
    given_to = request.GET.get("to_night")
    to_night = (
        night_of(timezone.now()) if given_to is None else _night(given_to, "to_night")
    )
    given_from = request.GET.get("from_night")
    from_night = (
        to_night - timedelta(days=min(default_nights, most) - 1)
        if given_from is None
        else _night(given_from, "from_night")
    )
    if from_night > to_night:
        raise _invalid("from_night", "on or before to_night")
    if (to_night - from_night).days + 1 > most:
        raise _invalid(
            "from_night", f"among the {most} nights that end with to_night", most
        )
    return from_night, to_night


def _count(request: HttpRequest, name: str, default: int) -> int:
    """Read a non-negative whole-number parameter.

    Args:
        request: The request.
        name: The parameter's name.
        default: Its value when it is missing.

    Returns:
        The value.

    Raises:
        ApiError: If it is not a non-negative decimal integer.
    """
    value = request.GET.get(name)
    if value is None:
        return default
    number = parse_whole(value)
    if number is None:
        raise _invalid(name, "a non-negative integer below 2^63")
    return number


def _paging(
    request: HttpRequest, default: int = DEFAULT_LIMIT, most: int | None = None
) -> tuple[int, int]:
    """Read a list's page.

    Args:
        request: The request.
        default: The page size when the request gives none.
        most: The largest page size; ``api_page_max`` by default.

    Returns:
        The page size and the offset.

    Raises:
        ApiError: If either is not a non-negative integer, or the page is
            over the largest allowed.
    """
    limit = _count(request, "limit", default)
    if most is None:
        most = settings.API_LIMITS.api_page_max
    if limit > most:
        raise _invalid("limit", f"at most {most}", most)
    return limit, _count(request, "offset", 0)


def _flag(request: HttpRequest, name: str) -> bool:
    """Read a true-or-false parameter, false when it is missing.

    Args:
        request: The request.
        name: The parameter's name.

    Returns:
        The value.

    Raises:
        ApiError: If it is neither ``true`` nor ``false``.
    """
    value = request.GET.get(name, "false")
    if value not in ("true", "false"):
        raise _invalid(name, "true or false")
    return value == "true"


@api_endpoint(("dia_object_id", "from_night", "to_night", "limit", "offset"))
def objects(request: HttpRequest) -> HttpResponse:
    """List recently forecast objects, or find one by ``diaObjectId``.

    With ``dia_object_id``, the object is searched for over all history, so
    a night range or paging beside it is refused. Otherwise objects with a settled
    outcome stored in the night range (the last 3 nights by default) are
    listed, newest outcome first.

    Args:
        request: The request.

    Returns:
        The search result or the page of objects, with the total.

    Raises:
        ApiError: ``unsupported_parameter`` for a night range or paging
            beside ``dia_object_id``; ``invalid_parameter`` for a value that
            cannot be used.
    """
    wanted = request.GET.get("dia_object_id")
    if wanted is not None:
        others = sorted(set(request.GET) - {"dia_object_id"})
        if others:
            raise ApiError(
                "unsupported_parameter",
                f"{', '.join(others)} cannot be given with dia_object_id, "
                "which searches all history.",
                params=others,
            )
        return api_response(search_objects(_identifier(wanted, "dia_object_id")))
    from_night, to_night = _night_range(request, OBJECT_NIGHTS)
    limit, offset = _paging(request)
    return api_response(recent_objects(from_night, to_night, limit, offset))


@api_endpoint()
def object_page(request: HttpRequest, dia_object_id: str) -> HttpResponse:
    """Give one object's light curve and labeled outcomes.

    Args:
        request: The request.
        dia_object_id: The ``diaObjectId`` from the path.

    Returns:
        The object's detail.

    Raises:
        ApiError: ``not_found`` (404) if it was never received.
    """
    found = object_detail(_identifier(dia_object_id, "dia_object_id"))
    if found is None:
        raise ApiError(
            "not_found",
            f"No object with diaObjectId {dia_object_id} has been received.",
        )
    return api_response(found)


@api_endpoint(("package_name", "package_version", "head"))
def forecast(
    request: HttpRequest, dia_object_id: str, dia_source_id: str
) -> HttpResponse:
    """Give one flux forecast's grid.

    Args:
        request: The request, naming the forecast's ``package_name``,
            ``package_version`` and ``head``.
        dia_object_id: The ``diaObjectId`` from the path.
        dia_source_id: The forecast detection's ``diaSourceId`` from the
            path.

    Returns:
        The forecast's identifiers, flux series and caveats. The route
        always answers from one model, so the model and its input are in
        the provenance.

    Raises:
        ApiError: ``invalid_parameter`` (400) for an unreadable id or a
            missing name, ``not_found`` (404) when there is no such flux
            forecast.
    """
    object_id = _identifier(dia_object_id, "dia_object_id")
    source_id = _identifier(dia_source_id, "dia_source_id")
    found = forecast_grid(
        object_id,
        source_id,
        package_name=_required_text(request, "package_name"),
        package_version=_required_text(request, "package_version"),
        head=_required_text(request, "head"),
    )
    if found is None:
        raise ApiError(
            "not_found",
            f"Object {dia_object_id} has no flux forecast for diaSourceId "
            f"{dia_source_id} from that deployment head.",
        )
    provenance = {name: found.pop(name) for name in ("model", "input")}
    return api_response(found, provenance=provenance)


@api_endpoint(("from_night", "to_night", "limit", "offset"))
def comparison(request: HttpRequest) -> HttpResponse:
    """Compare later measurements with the flux forecasts made before them.

    The comparison is computed ahead of time; this reads one page of it.
    The night range (the last 30 nights by default) selects measurements by
    the observation night of the forecast each is compared with. Each
    compared model's histograms cover its measurements in the range (with
    two models, the shared set), with head-to-head figures per band; the
    rows, largest absolute residual first, are paged. The response says when the
    comparison was last updated and, while it is first being built, that it
    is not ready yet.

    Args:
        request: The request.

    Returns:
        The comparison, with one page of rows and their total.
    """
    from_night, to_night = _night_range(request, COMPARISON_NIGHTS)
    limit, offset = _paging(request)
    return api_response(
        {
            **stored_comparison(from_night, to_night, limit, offset),
            "limit": limit,
            "offset": offset,
        }
    )


@api_endpoint(("from_night", "to_night"))
def nights(request: HttpRequest) -> HttpResponse:
    """Summarize intake and forecasting per night (the last 14 by default).

    Args:
        request: The request.

    Returns:
        The nightly summary.
    """
    from_night, to_night = _night_range(request, SUMMARY_NIGHTS)
    return api_response(nightly_summary(from_night, to_night))


@api_endpoint()
def night(request: HttpRequest, night_name: str) -> HttpResponse:
    """Summarize intake and forecasting for one night.

    Args:
        request: The request.
        night_name: The night, ``YYYY-MM-DD``, from the path.

    Returns:
        The definition, when the stored summaries were last confirmed up to
        date, and the night's figures, as the nightly summary gives them.
    """
    which = _night(night_name, "night")
    summary = nightly_summary(which, which)
    return api_response(
        {
            "definition": summary["definition"],
            "checked_at": summary["checked_at"],
            "caveats": summary["caveats"],
            **summary["nights"][0],
        }
    )


@api_endpoint(
    ("dia_object_ids",),
    heavy=lambda request: "," in request.GET.get("dia_object_ids", ""),
)
def forecasts(request: HttpRequest) -> HttpResponse:
    """Give the status and forecasts of one or several objects.

    Args:
        request: The request, with comma-separated ``dia_object_ids``.

    Returns:
        One entry per identifier, in the order given.

    Raises:
        ApiError: ``invalid_parameter`` when there are none or more than a
            lookup may hold. An identifier that cannot be read fails only
            its own entry.
    """
    inputs = _required_text(request, "dia_object_ids").split(",")
    most = settings.API_LIMITS.api_lookup_max_objects
    if len(inputs) > most:
        raise _invalid("dia_object_ids", f"at most {most} identifiers", most)
    return api_response(
        {
            "results": object_forecasts(
                [text.strip() for text in inputs], "dia_object_ids"
            )
        }
    )


@api_endpoint(
    (
        "class",
        "package_name",
        "package_version",
        "from_night",
        "to_night",
        "limit",
        "offset",
        "include_sparse",
    ),
    heavy=lambda request: True,
)
def ranked_objects(request: HttpRequest) -> HttpResponse:
    """Rank objects by each live model's score for a class.

    Args:
        request: The request, naming the ``class``.

    Returns:
        One ranked list per live model, over the last 14 nights by default,
        and the forecasts of the objects listed.

    Raises:
        ApiError: ``invalid_parameter`` for a value that cannot be used, a
            class or a model that is not known; ``service_unavailable``
            until the scores are first built.
    """
    limits = settings.API_LIMITS
    name = _required_text(request, "class")
    from_night, to_night = _night_range(request, CLASS_SEARCH_NIGHTS)
    limit, offset = _paging(
        request, limits.api_class_search_default, limits.api_class_search_max
    )
    return api_response(
        class_search(
            name,
            from_night,
            to_night,
            limit,
            offset,
            package_name=_optional_text(request, "package_name"),
            package_version=_optional_text(request, "package_version"),
            include_sparse=_flag(request, "include_sparse"),
        )
    )


@api_endpoint()
def service(request: HttpRequest) -> HttpResponse:
    """Describe the service: models, brokers, limits, what it cannot answer.

    Args:
        request: The request.

    Returns:
        The description.
    """
    return api_response(service_description())


@api_endpoint(None)
def not_found(request: HttpRequest, path: str) -> HttpResponse:
    """Answer a path under the API that names no endpoint.

    Args:
        request: The request.
        path: The unmatched path.

    Raises:
        ApiError: ``not_found`` (404), always.
    """
    raise ApiError("not_found", "No API endpoint at this path.")
