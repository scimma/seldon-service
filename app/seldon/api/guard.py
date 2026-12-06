"""Bound what one API request can cost, and give every response one shape.

``api_endpoint`` wraps a view so that:

* only GET (and HEAD) reach it; any other method gets ``405
  method_not_allowed`` before the database is touched;
* its whole run happens inside a transaction Postgres enforces as read-only,
  so no request can write;
* Postgres's ``statement_timeout`` is set, for that transaction only, to the
  request budget (``settings.API_REQUEST_BUDGET_SECONDS``, read per
  request), and the wall-clock deadline is checked again once the view
  returns, so time spent in Python counts too.

Errors are classified deadline-first: a statement Postgres cancelled
(SQLSTATE 57014), or any database error raised once the budget is spent,
gives ``400 query_too_expensive``, since the same request would overrun
again. Another connection error gives ``503 service_unavailable`` with
``Retry-After``. Anything else gives ``500 internal_error``. Error bodies
carry fixed messages; the raw exception, which can name the database host,
goes only to the log.

Every response is JSON and carries ``"api_status": "unstable"``. An error
body is ``{"api_status": ..., "error": {"code": ..., "message": ...}}``.
Each request logs one line with its view, status and timings.
"""

import functools
import logging
import math
import time
from collections.abc import Callable
from typing import Any, TypeVar

from django.conf import settings
from django.db import DatabaseError, InterfaceError, OperationalError, connection
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse

logger = logging.getLogger("seldon.api")

T = TypeVar("T")

#: The label every response carries while the API is unstable.
API_STATUS = "unstable"

#: ``Retry-After`` seconds on a ``503 service_unavailable``.
UNAVAILABLE_RETRY_AFTER_SECONDS = 30

#: The methods an endpoint answers.
ALLOWED_METHODS = ("GET", "HEAD")

#: SQLSTATE ``query_canceled``: Postgres cancelled a statement.
QUERY_CANCELED = "57014"

#: Response keys holding a Rubin identifier, given as a decimal string.
IDENTIFIER_KEYS = frozenset(
    {"dia_object_id", "dia_source_id", "forecast_dia_source_id"}
)

TOO_EXPENSIVE_MESSAGE = (
    "The request exceeded the per-request time budget. Retrying the same "
    "request will not help; ask for a shorter range or a smaller page."
)
UNAVAILABLE_MESSAGE = "The service database is temporarily unavailable; retry later."
INTERNAL_MESSAGE = "The service failed to answer this request."


class ApiError(Exception):
    """An error the API reports to its client.

    Attributes:
        code: The machine-readable error code.
        message: The human-readable message.
        status: The HTTP status.
        retry_after: Seconds for ``Retry-After``, or ``None`` for no header.
    """

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        retry_after: int | None = None,
    ) -> None:
        """Describe the error.

        Args:
            code: The machine-readable error code.
            message: The human-readable message.
            status: The HTTP status.
            retry_after: Seconds for ``Retry-After``, or ``None``.
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retry_after = retry_after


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


def api_response(payload: dict[str, Any], status: int = 200) -> JsonResponse:
    """Render a body as an API response.

    Args:
        payload: The body, without the status label.
        status: The HTTP status.

    Returns:
        The JSON response, labeled unstable, with Rubin identifiers as
        decimal strings.
    """
    return JsonResponse(
        {"api_status": API_STATUS, **_identifiers_as_text(payload)}, status=status
    )


def error_response(error: ApiError) -> JsonResponse:
    """Render an ``ApiError`` as its JSON response.

    Args:
        error: The error.

    Returns:
        The response, with ``Retry-After`` when the error sets one.
    """
    response = api_response(
        {"error": {"code": error.code, "message": error.message}},
        status=error.status,
    )
    if error.retry_after is not None:
        response["Retry-After"] = str(error.retry_after)
    return response


def _set_statement_timeout(seconds: float) -> None:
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


def run_guarded(fn: Callable[[], T], budget: float | None = None) -> T:
    """Run work read-only, under a time budget.

    Args:
        fn: The work, taking no arguments.
        budget: The budget in seconds; ``settings.API_REQUEST_BUDGET_SECONDS``
            by default, read now.

    Returns:
        What ``fn`` returned.

    Raises:
        ApiError: ``query_too_expensive`` when the budget is overrun,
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
            _set_statement_timeout(budget)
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
                status=503,
                retry_after=UNAVAILABLE_RETRY_AFTER_SECONDS,
            ) from exc
        raise


def _too_expensive() -> ApiError:
    """Build the error for a request over its budget.

    Returns:
        The ``query_too_expensive`` error.
    """
    return ApiError("query_too_expensive", TOO_EXPENSIVE_MESSAGE)


def api_endpoint(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Decorate a view to answer GET only, read-only, under the budget.

    Args:
        view: The view; it may raise ``ApiError`` to report an error.

    Returns:
        The wrapped view.
    """

    @functools.wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        started = time.monotonic()
        if request.method not in ALLOWED_METHODS:
            response = error_response(
                ApiError(
                    "method_not_allowed",
                    f"{request.method} is not allowed; the API is read-only.",
                    status=405,
                )
            )
            response["Allow"] = ", ".join(ALLOWED_METHODS)
        else:
            try:
                response = run_guarded(lambda: view(request, *args, **kwargs))
            except ApiError as exc:
                response = error_response(exc)
            except Exception:
                logger.exception("api request failed in %s", view.__name__)
                response = error_response(
                    ApiError("internal_error", INTERNAL_MESSAGE, status=500)
                )
        logger.info(
            "api request view=%s status=%s seconds=%.4f",
            view.__name__,
            response.status_code,
            time.monotonic() - started,
        )
        return response

    return wrapped
