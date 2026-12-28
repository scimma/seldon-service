"""The MCP endpoint, ``POST /mcp``: public, read-only and stateless.

Each request carries one JSON-RPC message and gets one JSON response, never
a stream. Faults in the message are JSON-RPC errors. A tool call that cannot
be answered (a bad argument, a busy service) is a tool result marked
``isError`` holding the response contract's error body, so that the
assistant can read it, correct the call or tell the user.
"""

import json
import logging
import time
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.http.request import UnreadablePostError

from seldon.mcp import protocol
from seldon.mcp.projection import to_text
from seldon.mcp.protocol import Message, RpcError
from seldon.mcp.records import OK, record_call
from seldon.mcp.tools import TOOLS, instructions

logger = logging.getLogger("seldon.mcp")

SERVER_NAME = "seldon"
SERVER_TITLE = "SELDON"

CAPABILITIES = {"tools": {"listChanged": False}}

#: How long a client may keep the tool list and description, in milliseconds.
CACHE_MILLISECONDS = 300_000


def mcp(request: HttpRequest) -> HttpResponse:
    """Answer one message.

    Args:
        request: The request.

    Returns:
        403 for a browser page of another site; 405 for any method but POST;
        202 without a body for a message that expects no answer; otherwise a
        JSON-RPC result or error.
    """
    if not _origin_allowed(request.headers.get("Origin")):
        error = RpcError(protocol.INVALID_REQUEST, "Origin not allowed.", 403)
        return _error(None, error)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    identifier = None
    try:
        message = protocol.parse_message(_body(request))
        identifier = message.id
        if identifier is None:
            return HttpResponse(status=202)
        per_request = protocol.check_version(message, request.headers)
        result = _answer(message, per_request)
    except RpcError as error:
        return _error(identifier, error)
    if per_request:
        result = {
            "resultType": "complete",
            **result,
            "_meta": {protocol.SERVER_KEY: _server_info()},
        }
    return JsonResponse(protocol.result_message(identifier, result))


def _origin_allowed(origin: str | None) -> bool:
    """Say whether a request may come from a page of a site.

    Assistants call from their servers and send no ``Origin``. A browser
    does, and only this service's own pages may.

    Args:
        origin: The ``Origin`` header, or ``None``.

    Returns:
        Whether it is absent or this service's own.
    """
    if origin is None:
        return True
    own = urlsplit(settings.API_LIMITS.public_base_url or "")
    return bool(own.netloc) and origin == f"{own.scheme}://{own.netloc}"


def _body(request: HttpRequest) -> Any:
    """Decode a request's body.

    Args:
        request: The request.

    Returns:
        The decoded JSON.

    Raises:
        RpcError: If it is not JSON or not sent as JSON, is too large or was
            cut off.
    """
    if request.content_type != "application/json":
        raise RpcError(
            protocol.INVALID_REQUEST, "Content-Type must be application/json.", 415
        )
    try:
        return json.loads(request.body)
    except RequestDataTooBig:
        raise RpcError(protocol.INVALID_REQUEST, "The body is too large.", 413)
    except (ValueError, RecursionError, UnreadablePostError):
        raise RpcError(protocol.PARSE_ERROR, "The body is not valid JSON.", 400)


def _error(identifier: str | int | None, error: RpcError) -> JsonResponse:
    """Render a JSON-RPC error.

    Args:
        identifier: The request's id, or ``None`` when it is not known.
        error: The error.

    Returns:
        The response.
    """
    logger.info("mcp request refused code=%s status=%s", error.code, error.status)
    return JsonResponse(
        protocol.error_message(identifier, error),
        status=error.status,
    )


def _server_info() -> dict[str, str]:
    """Name this server.

    Returns:
        Its name, title and version.
    """
    return {
        "name": SERVER_NAME,
        "title": SERVER_TITLE,
        "version": settings.APP_VERSION,
    }


def _answer(message: Message, per_request: bool) -> dict[str, Any]:
    """Answer a request.

    Args:
        message: The request.
        per_request: Whether it follows the rules that name the version on
            every request.

    Returns:
        The result.

    Raises:
        RpcError: For a method or tool that does not exist, or arguments that
            are not an object.
    """
    cache = {"ttlMs": CACHE_MILLISECONDS, "cacheScope": "public"} if per_request else {}
    if message.method == "tools/list":
        return {"tools": [tool.definition() for tool in TOOLS.values()], **cache}
    if message.method == "tools/call":
        return _call(message.params)
    if per_request and message.method == "server/discover":
        return {
            "supportedVersions": list(protocol.SUPPORTED_VERSIONS),
            "capabilities": CAPABILITIES,
            "instructions": instructions(),
            **cache,
        }
    if not per_request and message.method == "initialize":
        return {
            "protocolVersion": protocol.negotiate(
                message.params.get("protocolVersion")
            ),
            "capabilities": CAPABILITIES,
            "serverInfo": _server_info(),
            "instructions": instructions(),
        }
    if not per_request and message.method == "ping":
        return {}
    raise RpcError(
        protocol.METHOD_NOT_FOUND,
        f"Method not found: {str(message.method)[:100]}",
        404 if per_request else 200,
    )


def _call(params: dict[str, Any]) -> dict[str, Any]:
    """Run a tool.

    The call is recorded, without who made it (``seldon.mcp.records``).

    Args:
        params: The request's parameters: the tool's ``name`` and its
            ``arguments``.

    Returns:
        The tool result: the answer as an object and as text.

    Raises:
        RpcError: For an unknown tool or arguments that are not an object.
    """
    name = params.get("name")
    tool = TOOLS.get(name) if isinstance(name, str) else None
    if tool is None:
        raise RpcError(protocol.INVALID_PARAMS, f"Unknown tool: {str(name)[:100]}")
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise RpcError(protocol.INVALID_PARAMS, "arguments must be an object.")
    started = time.monotonic()
    outcome = tool.call(arguments)
    seconds = time.monotonic() - started
    record_call(tool, arguments, outcome, seconds)
    text = to_text(outcome.body)
    logger.info(
        "mcp tool call tool=%s outcome=%s results=%s characters=%d seconds=%.4f",
        tool.name,
        outcome.code or OK,
        outcome.results,
        len(text),
        seconds,
    )
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": outcome.body,
        "isError": outcome.code is not None,
    }
