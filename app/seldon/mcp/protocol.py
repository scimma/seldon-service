"""The protocol's messages, versions and error codes, without any database.

Two sets of rules are served at one address:

* protocol 2026-07-28, where every request names its version and the client's
  capabilities in ``_meta``, repeats some of the body in HTTP headers, and
  needs no handshake
  (https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning);
* the versions before it, which open with ``initialize``.

A request whose ``_meta`` or version header names a version is served by that
version's rules; one that names none is an older client's, unless it asks for
``server/discover``, which only the newer version has. Nothing is remembered between requests: no session is issued.
"""

import base64
import binascii
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: The versions that name themselves on every request, newest first.
PER_REQUEST_VERSIONS = ("2026-07-28",)

#: The versions that open with ``initialize``, newest first.
HANDSHAKE_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")

SUPPORTED_VERSIONS = PER_REQUEST_VERSIONS + HANDSHAKE_VERSIONS

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022

VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
SERVER_KEY = "io.modelcontextprotocol/serverInfo"

VERSION_HEADER = "MCP-Protocol-Version"
METHOD_HEADER = "Mcp-Method"
NAME_HEADER = "Mcp-Name"

#: Marks a header value sent as Base64 because it is not plain ASCII.
BASE64_PREFIX, BASE64_SUFFIX = "=?base64?", "?="


class RpcError(Exception):
    """A fault in the message itself, answered as a JSON-RPC error.

    Attributes:
        code: The JSON-RPC error code.
        message: What was wrong.
        status: The HTTP status to answer with.
        data: Further facts for the client, or ``None``.
    """

    def __init__(
        self, code: int, message: str, status: int = 200, data: Any = None
    ) -> None:
        """Describe the fault.

        Args:
            code: The JSON-RPC error code.
            message: What was wrong.
            status: The HTTP status to answer with.
            data: Further facts for the client, or ``None``.
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.data = data


@dataclass(frozen=True)
class Message:
    """One message from a client.

    Attributes:
        method: The method; ``None`` for a response the client sent.
        params: Its parameters; empty when there are none.
        id: The request's id; ``None`` when no answer is expected.
    """

    method: str | None
    params: dict[str, Any]
    id: str | int | None


def parse_message(body: Any) -> Message:
    """Read one decoded message.

    Args:
        body: The decoded request body.

    Returns:
        The message.

    Raises:
        RpcError: With status 400, if it is a batch or not a JSON-RPC 2.0
            message.
    """
    if isinstance(body, list):
        raise RpcError(INVALID_REQUEST, "Batches are not supported.", 400)
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        raise RpcError(INVALID_REQUEST, "Expected a JSON-RPC 2.0 message.", 400)
    identifier = body.get("id")
    if "id" in body and (
        isinstance(identifier, bool) or not isinstance(identifier, (str, int))
    ):
        raise RpcError(INVALID_REQUEST, "id must be a string or an integer.", 400)
    method = body.get("method")
    if method is None and ("result" in body or "error" in body):
        return Message(None, {}, None)
    if not isinstance(method, str):
        raise RpcError(INVALID_REQUEST, "method must be a string.", 400)
    params = body.get("params", {})
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params must be an object.", 400)
    return Message(method, params, identifier)


def negotiate(requested: Any) -> str:
    """Choose the version to answer ``initialize`` with.

    Args:
        requested: The version the client asked for.

    Returns:
        That version when it opens with ``initialize`` and is served, else
        the newest that does.
    """
    return requested if requested in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[0]


def check_version(message: Message, headers: Mapping[str, str]) -> bool:
    """Find which rules a request follows, and hold it to them.

    Args:
        message: The request.
        headers: The HTTP headers.

    Returns:
        Whether it follows the rules that name the version on every request;
        otherwise it follows those that open with ``initialize``.

    Raises:
        RpcError: With status 400, when a version is not served, a required
            ``_meta`` member is missing, or a header is missing or disagrees
            with the body.
    """
    meta = message.params.get("_meta")
    meta = meta if isinstance(meta, dict) else {}
    header = headers.get(VERSION_HEADER)
    named = meta.get(VERSION_KEY)
    if VERSION_KEY not in meta and message.method != "server/discover":
        older = header is None or header in HANDSHAKE_VERSIONS
        if older or message.method == "initialize":
            return False
        if header not in SUPPORTED_VERSIONS:
            raise _unsupported(header)
    if named in HANDSHAKE_VERSIONS:
        if header not in (None, named):
            raise _mismatch(VERSION_HEADER, header, named)
        return False

    if not isinstance(named, str):
        raise RpcError(INVALID_PARAMS, f"_meta must hold {VERSION_KEY}.", 400)
    if header != named:
        raise _mismatch(VERSION_HEADER, header, named)
    if named not in PER_REQUEST_VERSIONS:
        raise _unsupported(named)
    if not isinstance(meta.get(CAPABILITIES_KEY), dict):
        raise RpcError(INVALID_PARAMS, f"_meta must hold {CAPABILITIES_KEY}.", 400)
    if headers.get(METHOD_HEADER) != message.method:
        raise _mismatch(METHOD_HEADER, headers.get(METHOD_HEADER), message.method)
    if message.method == "tools/call":
        given = _decoded(headers.get(NAME_HEADER))
        if given is None or given != message.params.get("name"):
            raise _mismatch(NAME_HEADER, given, message.params.get("name"))
    return True


def _unsupported(version: str) -> RpcError:
    """Build the error for a version that is not served.

    Args:
        version: The version.

    Returns:
        The error, listing the versions that are.
    """
    return RpcError(
        UNSUPPORTED_VERSION,
        "Unsupported protocol version",
        400,
        {"supported": list(SUPPORTED_VERSIONS), "requested": version[:100]},
    )


def _mismatch(header: str, given: str | None, body: Any) -> RpcError:
    """Build the error for a header that disagrees with the body.

    Args:
        header: The header's name.
        given: Its value, or ``None`` when it is missing.
        body: The value in the body.

    Returns:
        The error.
    """
    found = "is missing" if given is None else f"is {given[:100]!r}"
    return RpcError(
        HEADER_MISMATCH,
        f"Header mismatch: {header} {found}; the body has {str(body)[:100]!r}.",
        400,
    )


def _decoded(value: str | None) -> str | None:
    """Decode a header value that may have been sent as Base64.

    Args:
        value: The value, or ``None``.

    Returns:
        The text; ``None`` when there is none or it cannot be decoded.
    """
    if value is None or not (
        value.startswith(BASE64_PREFIX) and value.endswith(BASE64_SUFFIX)
    ):
        return value
    coded = value[len(BASE64_PREFIX) : -len(BASE64_SUFFIX)]
    try:
        return base64.b64decode(coded, validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None


def result_message(identifier: str | int, result: dict[str, Any]) -> dict[str, Any]:
    """Wrap a result.

    Args:
        identifier: The request's id.
        result: The result.

    Returns:
        The JSON-RPC response.
    """
    return {"jsonrpc": "2.0", "id": identifier, "result": result}


def error_message(identifier: str | int | None, error: RpcError) -> dict[str, Any]:
    """Wrap an error.

    Args:
        identifier: The request's id, or ``None`` when it is not known; the
            response then has none.
        error: The error.

    Returns:
        The JSON-RPC response.
    """
    body: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.data is not None:
        body["data"] = error.data
    known = {} if identifier is None else {"id": identifier}
    return {"jsonrpc": "2.0", **known, "error": body}
