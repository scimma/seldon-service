"""Bound what one API request can cost, and give every response one shape.

``api_endpoint`` wraps a view so that:

* only GET (and HEAD) reach it; any other method gets ``405
  method_not_allowed`` before the database is touched;
* a query parameter the route does not declare gets ``400
  unsupported_parameter``, also before the database is touched;
* its whole run happens inside a transaction Postgres enforces as read-only,
  so no request can write;
* Postgres's ``statement_timeout`` is set, for that transaction only, to the
  request budget (``settings.API_REQUEST_BUDGET_SECONDS``, read per
  request), and the wall-clock deadline is checked again once the view
  returns, so time spent in Python counts too;
* a heavy request first takes one of a few slots
  (``settings.API_LIMITS.heavy_request_limit``) shared by every web worker,
  and gets ``503 busy`` when none is free, so that heavy requests never
  occupy all the workers that serve the web pages.

Errors are classified deadline-first: a statement Postgres cancelled
(SQLSTATE 57014), or any database error raised once the budget is spent,
gives ``400 query_too_expensive``, since the same request would overrun
again. Another connection error gives ``503 service_unavailable`` with
``Retry-After``. Anything else gives ``500 internal_error``. Error bodies
carry fixed messages; the raw exception, which can name the database host,
goes only to the log.

Responses follow the SCiMMA Agent Response Contract. Every response is JSON
and carries ``"api_status": "preview"``; an error body adds the members of
``ApiError.body``, a success the ``provenance`` and ``caveats`` the contract
asks for. Each request logs one line with its view, status and timings.
"""

import functools
import logging
import math
import time
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from django.conf import settings
from django.db import DatabaseError, InterfaceError, OperationalError, connection
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse

from seldon.api.errors import ApiError

logger = logging.getLogger("seldon.api")

T = TypeVar("T")

#: The label every response carries while the API is a preview.
API_STATUS = "preview"

#: The version of the SCiMMA Agent Response Contract the API follows.
CONTRACT_VERSION = "1.1"

#: ``Retry-After`` seconds on a ``503 service_unavailable``.
UNAVAILABLE_RETRY_AFTER_SECONDS = 30

#: ``Retry-After`` seconds on a ``503 busy``: about one request's budget.
BUSY_RETRY_AFTER_SECONDS = 5

#: The first half of a heavy slot's advisory lock key; the slot's number is
#: the second. Postgres keeps two-part keys apart from the single-number keys
#: every other lock here uses.
HEAVY_LOCK_CLASS = 0x5E1D0

#: The methods an endpoint answers.
ALLOWED_METHODS = ("GET", "HEAD")

#: SQLSTATE ``query_canceled``: Postgres cancelled a statement.
QUERY_CANCELED = "57014"

#: Response keys holding a Rubin identifier, given as a decimal string.
IDENTIFIER_KEYS = frozenset(
    {"dia_object_id", "dia_source_id", "forecast_dia_source_id", "detection_id"}
)

TOO_EXPENSIVE_MESSAGE = (
    "The request exceeded the per-request time budget. Retrying the same "
    "request will not help; ask for a shorter range, fewer objects or a "
    "smaller page."
)
UNAVAILABLE_MESSAGE = "The service database is temporarily unavailable; retry later."
BUSY_MESSAGE = (
    "The service is running as many class searches, lookups and chat reports "
    "as it allows at once ({limit}); retry in {seconds} seconds."
)
INTERNAL_MESSAGE = "The service failed to answer this request."


class DeadlineExceeded(Exception):
    """The request's wall-clock budget is spent."""


def _identifiers_as_text(value: Any) -> Any:
    """Turn Rubin identifiers in a response body into decimal strings.

    Args:
        value: The body, or a part of it.

    Returns:
        The same structure, with each integer under an identifier key
        written as a string.
    """
    if isinstance(value, dict):
        return {
            key: (
                str(item)
                if key in IDENTIFIER_KEYS and isinstance(item, int)
                else _identifiers_as_text(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_identifiers_as_text(item) for item in value]
    return value


def answer_body(
    payload: dict[str, Any], provenance: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Give a successful answer the members every answer carries.

    Args:
        payload: The body. Its ``caveats``, when it has any, are those of
            the answer as a whole.
        provenance: What to add to the service and contract versions: the
            ``model`` and ``input`` of a route that always answers from one
            model.

    Returns:
        The body, labeled a preview, with its provenance and caveats, and
        with Rubin identifiers as decimal strings.
    """
    return _identifiers_as_text(
        {
            "api_status": API_STATUS,
            "provenance": {
                "service_version": settings.APP_VERSION,
                "contract_version": CONTRACT_VERSION,
                **(provenance or {}),
            },
            "caveats": [],
            **payload,
        }
    )


def api_response(
    payload: dict[str, Any], provenance: dict[str, Any] | None = None
) -> JsonResponse:
    """Render a body as a successful API response.

    Args:
        payload: The body, as ``answer_body`` takes it.
        provenance: As ``answer_body`` takes it.

    Returns:
        The JSON response.
    """
    return JsonResponse(answer_body(payload, provenance))


def error_body(error: ApiError) -> dict[str, Any]:
    """Give the body that reports an error, over REST and in chat.

    Args:
        error: The error.

    Returns:
        The contract's error body, labeled a preview.
    """
    return {"api_status": API_STATUS, **error.body()}


def error_response(error: ApiError) -> JsonResponse:
    """Render an ``ApiError`` as its JSON response.

    Args:
        error: The error.

    Returns:
        The response, with ``Retry-After`` when the error sets one.
    """
    response = JsonResponse(error_body(error), status=error.status)
    if error.retry_after is not None:
        response["Retry-After"] = str(error.retry_after)
    return response


def set_statement_timeout(seconds: float) -> None:
    """Set the current transaction's ``statement_timeout``.

    The value lapses when the transaction ends. It is rounded up to whole
    milliseconds and never below 1 ms, since 0 would turn the timeout off.

    Args:
        seconds: The timeout, in seconds.
    """
    millis = max(1, math.ceil(seconds * 1000))
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('statement_timeout', %s, true)", [f"{millis}ms"]
        )


def _is_query_cancel(error: BaseException) -> bool:
    """Say whether a database error is a cancelled statement.

    Args:
        error: The error Django raised.

    Returns:
        Whether it, or the driver error it wraps, has SQLSTATE 57014.
    """
    return any(
        getattr(err, "sqlstate", None) == QUERY_CANCELED
        for err in (error, error.__cause__)
    )


def _take_heavy_slot() -> None:
    """Take a free heavy slot until the current transaction ends.

    The slot is a Postgres advisory lock, so it is counted across worker
    processes and pods, and is given back if the process dies.

    Raises:
        ApiError: ``busy`` when every slot is taken.
    """
    limit = settings.API_LIMITS.heavy_request_limit
    with connection.cursor() as cursor:
        for slot in range(limit):
            cursor.execute(
                "SELECT pg_try_advisory_xact_lock(%s, %s)", [HEAVY_LOCK_CLASS, slot]
            )
            if cursor.fetchone()[0]:
                return
    logger.warning("api request refused: all %s heavy slots are taken", limit)
    raise ApiError(
        "busy",
        BUSY_MESSAGE.format(limit=limit, seconds=BUSY_RETRY_AFTER_SECONDS),
        retry_after=BUSY_RETRY_AFTER_SECONDS,
    )


def run_guarded(
    fn: Callable[[], T], budget: float | None = None, heavy: bool = False
) -> T:
    """Run work read-only, under a time budget.

    Args:
        fn: The work, taking no arguments.
        budget: The budget in seconds; ``settings.API_REQUEST_BUDGET_SECONDS``
            by default, read now.
        heavy: Whether the work needs one of the heavy slots.

    Returns:
        What ``fn`` returned.

    Raises:
        ApiError: ``busy`` when heavy work finds no free slot,
            ``query_too_expensive`` when the budget is overrun,
            ``service_unavailable`` on a connection error, or one ``fn``
            raised.
        DatabaseError: Any other database error, such as an attempted
            write, unchanged.
    """
    if budget is None:
        budget = float(settings.API_REQUEST_BUDGET_SECONDS)
    deadline = time.monotonic() + budget
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            set_statement_timeout(budget)
            if heavy:
                _take_heavy_slot()
            result = fn()
        if time.monotonic() > deadline:
            raise DeadlineExceeded
        return result
    except DeadlineExceeded:
        logger.warning("api request over its %s s budget", budget)
        raise _too_expensive() from None
    except DatabaseError as exc:
        if _is_query_cancel(exc) or time.monotonic() > deadline:
            logger.warning("api request cancelled over budget: %s", exc)
            raise _too_expensive() from exc
        if isinstance(exc, (OperationalError, InterfaceError)):
            logger.error("api request could not reach the database: %s", exc)
            raise ApiError(
                "service_unavailable",
                UNAVAILABLE_MESSAGE,
                retry_after=UNAVAILABLE_RETRY_AFTER_SECONDS,
            ) from exc
        raise


def _too_expensive() -> ApiError:
    """Build the error for a request over its budget.

    Returns:
        The ``query_too_expensive`` error.
    """
    return ApiError("query_too_expensive", TOO_EXPENSIVE_MESSAGE)


def _check_parameters(request: HttpRequest, declared: Sequence[str]) -> None:
    """Refuse a query parameter the route does not have.

    Args:
        request: The request.
        declared: The route's parameters.

    Raises:
        ApiError: ``unsupported_parameter``, naming each unknown one.
    """
    unknown = sorted(set(request.GET) - set(declared))
    if unknown:
        known = ", ".join(declared) or "none"
        raise ApiError(
            "unsupported_parameter",
            f"This route has no parameter {', '.join(unknown)}. It has: {known}.",
            params=unknown,
        )


def api_endpoint(
    parameters: Sequence[str] | None = (),
    heavy: Callable[[HttpRequest], bool] | None = None,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Make a view answer GET only, read-only, under the budget.

    Args:
        parameters: The query parameters the route has; any other is
            refused. ``None`` accepts all, for the answer to an unknown path.
        heavy: Says whether a request needs one of the heavy slots; ``None``
            when none of the route's requests does.

    Returns:
        The decorator. The view it wraps may raise ``ApiError`` to report an
        error, and carries ``parameters`` and ``heavy`` as attributes, from
        which the OpenAPI document is built.
    """

    def decorate(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @functools.wraps(view)
        def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            started = time.monotonic()
            try:
                if request.method not in ALLOWED_METHODS:
                    raise ApiError(
                        "method_not_allowed",
                        f"{request.method} is not allowed; the API is read-only.",
                    )
                if parameters is not None:
                    _check_parameters(request, parameters)
                response = run_guarded(
                    lambda: view(request, *args, **kwargs),
                    heavy=heavy is not None and heavy(request),
                )
            except ApiError as exc:
                response = error_response(exc)
                if exc.code == "method_not_allowed":
                    response["Allow"] = ", ".join(ALLOWED_METHODS)
            except Exception:
                logger.exception("api request failed in %s", view.__name__)
                response = error_response(ApiError("internal_error", INTERNAL_MESSAGE))
            logger.info(
                "api request view=%s status=%s seconds=%.4f",
                view.__name__,
                response.status_code,
                time.monotonic() - started,
            )
            return response

        wrapped.parameters = parameters
        wrapped.heavy = heavy
        return wrapped

    return decorate
