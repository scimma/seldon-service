"""The error codes the API answers with, and the exception that carries one.

The codes, their HTTP status and whether a retry can help are fixed by the
SCiMMA Agent Response Contract
(https://github.com/scimma/agent-response-contract), section 4. An error is
raised with a code from this table, so a view cannot pair a code with the
wrong status.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ErrorCode:
    """What the contract fixes about one error code.

    Attributes:
        status: The HTTP status.
        retryable: Whether the same request can succeed later unchanged.
        meaning: What the code tells a client.
    """

    status: int
    retryable: bool
    meaning: str


ERROR_CODES = {
    "invalid_parameter": ErrorCode(
        400, False, "A parameter is missing, malformed or out of range."
    ),
    "unsupported_parameter": ErrorCode(
        400, False, "The route has no such parameter, so the request was not run."
    ),
    "query_too_expensive": ErrorCode(
        400,
        False,
        "The request exceeded the per-request time budget; narrow it, since "
        "the same request will fail again.",
    ),
    "not_found": ErrorCode(
        404,
        False,
        "The path, or the resource it names, does not exist. For a missing "
        "resource `param` or `params` names what identified it; for an unknown "
        "path neither is given.",
    ),
    "method_not_allowed": ErrorCode(
        405, False, "The method is not supported on this path."
    ),
    "busy": ErrorCode(
        503,
        True,
        "As many class searches, lookups and chat reports are running as the "
        "service allows at once; retry after the time given.",
    ),
    "service_unavailable": ErrorCode(
        503,
        True,
        "Something the answer needs, the database or the first build of the "
        "class scores, is not available yet; retry after the time given.",
    ),
    "internal_error": ErrorCode(500, False, "The service failed."),
}


class ApiError(Exception):
    """An error the API reports to its client.

    Attributes:
        code: A code of ``ERROR_CODES``.
        message: The human-readable message.
        params: The request parameters at fault, as the client sent them.
        retry_after: Seconds to wait before a retry, or ``None``.
        extra: Further members of the body, such as the choices the caller
            can pick from.
    """

    def __init__(
        self,
        code: str,
        message: str,
        params: Sequence[str] = (),
        retry_after: int | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        """Describe the error.

        Args:
            code: A code of ``ERROR_CODES``.
            message: The human-readable message.
            params: The request parameters at fault.
            retry_after: Seconds to wait before a retry, or ``None``.
            extra: Further members of the body.
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.params = tuple(params)
        self.retry_after = retry_after
        self.extra = dict(extra or {})

    @property
    def status(self) -> int:
        """The HTTP status the code goes with."""
        return ERROR_CODES[self.code].status

    def body(self) -> dict[str, Any]:
        """Give the contract's error body.

        Returns:
            The code, message and whether a retry can help; the one
            parameter at fault as ``param`` or several as ``params``; the
            seconds to wait when there are any; and any further members.
        """
        body: dict[str, Any] = {
            **self.extra,
            "code": self.code,
            "message": self.message,
            "retryable": ERROR_CODES[self.code].retryable,
        }
        if len(self.params) == 1:
            body["param"] = self.params[0]
        elif self.params:
            body["params"] = list(self.params)
        if self.retry_after is not None:
            body["retry_after_seconds"] = self.retry_after
        return body
