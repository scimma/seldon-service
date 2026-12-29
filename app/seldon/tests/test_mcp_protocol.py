"""Tests for the MCP endpoint's protocol, under both sets of rules.

What the tools answer is tested in ``test_mcp_tools``.
"""

import base64
import json
from typing import Any
from unittest import mock

from django.http import HttpResponse
from django.test import Client, SimpleTestCase, override_settings

from seldon.config.api import ApiSettings
from seldon.mcp import protocol
from seldon.mcp.tools import TOOLS

TOOL_NAMES = [
    "get_object_forecasts",
    "find_top_objects_for_class",
    "summarize_model_performance",
    "describe_seldon",
]


def post(client: Client, body: Any, **headers: str) -> HttpResponse:
    """Send a body to the endpoint.

    Args:
        client: The test client.
        body: The body, sent as JSON unless it is text already.
        **headers: HTTP headers, with underscores for hyphens.

    Returns:
        The response.
    """
    return client.post(
        "/mcp",
        body if isinstance(body, str) else json.dumps(body),
        content_type="application/json",
        headers={name.replace("_", "-"): value for name, value in headers.items()},
    )


def rpc(
    client: Client, method: str, params: dict[str, Any] | None = None, **headers: str
) -> HttpResponse:
    """Send a request as an older client does.

    Args:
        client: The test client.
        method: The method.
        params: Its parameters.
        **headers: HTTP headers.

    Returns:
        The response.
    """
    body = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}}
    return post(client, body, **headers)


def modern(
    client: Client,
    method: str,
    params: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
    headers: dict[str, str | None] | None = None,
) -> HttpResponse:
    """Send a request as a 2026-07-28 client does.

    Args:
        client: The test client.
        method: The method.
        params: Its parameters, without ``_meta``.
        meta: ``_meta``, replacing the right one.
        headers: Headers to replace; ``None`` leaves one out.

    Returns:
        The response.
    """
    params = params or {}
    if meta is None:
        meta = {protocol.VERSION_KEY: "2026-07-28", protocol.CAPABILITIES_KEY: {}}
    sent = {
        protocol.VERSION_HEADER: "2026-07-28",
        protocol.METHOD_HEADER: method,
        **({protocol.NAME_HEADER: params["name"]} if "name" in params else {}),
        **(headers or {}),
    }
    return rpc(
        client,
        method,
        {**params, "_meta": meta},
        **{name: value for name, value in sent.items() if value is not None},
    )


class HandshakeTests(SimpleTestCase):
    """A client of the versions that open with ``initialize``."""

    def test_connecting(self) -> None:
        """Initialize, the notification, a ping and the tool list work, and
        carry none of the newer version's members."""
        opened = rpc(self.client, "initialize", {"protocolVersion": "2025-06-18"})
        result = opened.json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "seldon")
        self.assertIn("uncalibrated", result["instructions"])
        self.assertNotIn("Mcp-Session-Id", opened.headers)

        told = post(
            self.client, {"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        self.assertEqual((told.status_code, told.content), (202, b""))
        self.assertEqual(rpc(self.client, "ping").json()["result"], {})

        listed = rpc(self.client, "tools/list", MCP_Protocol_Version="2025-06-18")
        self.assertEqual(set(listed.json()["result"]), {"tools"})

    def test_unsupported_version_gets_the_newest_handshake_one(self) -> None:
        """An unknown version, or the one without a handshake, is answered
        with 2025-11-25."""
        for asked in ("2024-11-05", "2026-07-28", None, 3):
            with self.subTest(asked):
                result = rpc(self.client, "initialize", {"protocolVersion": asked})
                self.assertEqual(
                    result.json()["result"]["protocolVersion"], "2025-11-25"
                )

    def test_unknown_method_and_tool_are_protocol_errors(self) -> None:
        """Both are JSON-RPC errors for the request's id."""
        for method, params, code in (
            ("resources/list", {}, protocol.METHOD_NOT_FOUND),
            ("server/unknown", {}, protocol.METHOD_NOT_FOUND),
            ("tools/call", {"name": "nonesuch"}, protocol.INVALID_PARAMS),
            (
                "tools/call",
                {"name": "describe_seldon", "arguments": []},
                protocol.INVALID_PARAMS,
            ),
        ):
            with self.subTest(method=method, params=params):
                body = rpc(self.client, method, params).json()
                self.assertEqual((body["id"], body["error"]["code"]), (7, code))


class PerRequestTests(SimpleTestCase):
    """A client of 2026-07-28, which sends no ``initialize``."""

    def assert_error(self, response: HttpResponse, status: int, code: int) -> None:
        """Check an error's status and code.

        Args:
            response: The response.
            status: The HTTP status expected.
            code: The JSON-RPC code expected.
        """
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(response.json()["error"]["code"], code)

    def test_discover_and_list(self) -> None:
        """Both answer directly, complete and with caching hints."""
        found = modern(self.client, "server/discover").json()["result"]
        listed = modern(self.client, "tools/list").json()["result"]

        self.assertEqual(found["supportedVersions"][0], "2026-07-28")
        self.assertIn("tools", found["capabilities"])
        self.assertIn("never merge", found["instructions"])
        self.assertEqual([tool["name"] for tool in listed["tools"]], TOOL_NAMES)
        for result in (found, listed):
            self.assertEqual(result["resultType"], "complete")
            self.assertGreater(result["ttlMs"], 0)
            self.assertEqual(result["cacheScope"], "public")
            self.assertEqual(result["_meta"][protocol.SERVER_KEY]["name"], "seldon")

    def test_missing_meta_is_refused(self) -> None:
        """Without the version or the capabilities a request is malformed."""
        for meta in (
            {},
            {protocol.CAPABILITIES_KEY: {}},
            {protocol.VERSION_KEY: "2026-07-28"},
        ):
            with self.subTest(meta):
                response = modern(self.client, "tools/list", meta=meta)
                self.assert_error(response, 400, protocol.INVALID_PARAMS)
        self.assert_error(
            rpc(self.client, "server/discover"), 400, protocol.INVALID_PARAMS
        )

    def test_header_that_disagrees_is_refused(self) -> None:
        """A missing or different header is a header mismatch."""
        call = {"name": "describe_seldon"}
        for header, value in (
            (protocol.VERSION_HEADER, None),
            (protocol.VERSION_HEADER, "2025-11-25"),
            (protocol.METHOD_HEADER, None),
            (protocol.METHOD_HEADER, "tools/list"),
            (protocol.NAME_HEADER, None),
            (protocol.NAME_HEADER, "get_object_forecasts"),
            (protocol.NAME_HEADER, "=?base64?not base64?="),
        ):
            with self.subTest(header=header, value=value):
                response = modern(
                    self.client, "tools/call", call, headers={header: value}
                )
                self.assert_error(response, 400, protocol.HEADER_MISMATCH)

    def test_older_version_in_meta_must_match_the_header(self) -> None:
        """A body naming an older version under a header naming another is a
        mismatch too."""
        meta = {protocol.VERSION_KEY: "2025-11-25"}
        response = modern(self.client, "tools/list", meta=meta)

        self.assert_error(response, 400, protocol.HEADER_MISMATCH)

    def test_name_header_may_be_base64(self) -> None:
        """An encoded name is decoded before it is compared."""
        coded = base64.b64encode(b"nonesuch").decode()
        response = modern(
            self.client,
            "tools/call",
            {"name": "nonesuch"},
            headers={protocol.NAME_HEADER: f"=?base64?{coded}?="},
        )

        self.assert_error(response, 200, protocol.INVALID_PARAMS)

    def test_unsupported_version_lists_the_supported_ones(self) -> None:
        """The error names what was asked for and what is served, whether
        the version is in the body or only in the header."""
        meta = {protocol.VERSION_KEY: "2030-01-01", protocol.CAPABILITIES_KEY: {}}
        headers = {protocol.VERSION_HEADER: "2030-01-01"}
        for response in (
            modern(self.client, "tools/list", meta=meta, headers=headers),
            rpc(self.client, "tools/list", MCP_Protocol_Version="2030-01-01"),
        ):
            self.assert_error(response, 400, protocol.UNSUPPORTED_VERSION)
            data = response.json()["error"]["data"]
            self.assertEqual(data["requested"], "2030-01-01")
            self.assertEqual(data["supported"], list(protocol.SUPPORTED_VERSIONS))

    def test_unknown_or_removed_method_is_not_found(self) -> None:
        """``ping`` and ``initialize`` do not exist in this version."""
        for method in ("ping", "initialize", "resources/list"):
            with self.subTest(method):
                self.assert_error(
                    modern(self.client, method), 404, protocol.METHOD_NOT_FOUND
                )


class TransportTests(SimpleTestCase):
    """What is refused before a message is read."""

    def test_only_post(self) -> None:
        """There is no stream to GET and no session to DELETE."""
        for method in ("get", "delete", "put"):
            with self.subTest(method):
                response = getattr(self.client, method)("/mcp")
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response["Allow"], "POST")

    def test_bodies_that_are_not_one_message(self) -> None:
        """Each gets 400 and the code, without an id it cannot know."""
        for body, code in (
            ("not json", protocol.PARSE_ERROR),
            ("[" * 100_000, protocol.PARSE_ERROR),
            ([{"jsonrpc": "2.0", "id": 1, "method": "ping"}], protocol.INVALID_REQUEST),
            ({"id": 1, "method": "ping"}, protocol.INVALID_REQUEST),
            (
                {"jsonrpc": "2.0", "id": None, "method": "ping"},
                protocol.INVALID_REQUEST,
            ),
            ({"jsonrpc": "2.0", "id": 1}, protocol.INVALID_REQUEST),
            (
                {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []},
                protocol.INVALID_PARAMS,
            ),
        ):
            with self.subTest(str(body)[:60]):
                response = post(self.client, body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"]["code"], code)
                self.assertNotIn("id", response.json())

    def test_too_large_a_body_is_refused(self) -> None:
        """A body over Django's limit gets 413."""
        with override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=100):
            response = rpc(self.client, "ping", {"padding": "x" * 200})

        self.assertEqual(response.status_code, 413)

    def test_other_content_type_is_refused(self) -> None:
        """A form or plain text, which any web page can send, is not read."""
        response = self.client.post("/mcp", "{}", content_type="text/plain")

        self.assertEqual(response.status_code, 415)

    def test_origin_of_another_site_is_refused(self) -> None:
        """Only this service's own pages may call from a browser."""
        limits = ApiSettings(public_base_url="https://seldon.example.org")
        with override_settings(API_LIMITS=limits):
            statuses = [
                rpc(self.client, "ping", Origin=origin).status_code
                for origin in (
                    "https://seldon.example.org",
                    "https://evil.example",
                    "https://seldon.example.org.evil.example",
                    "null",
                )
            ]
        self.assertEqual(statuses, [200, 403, 403, 403])
        self.assertEqual(rpc(self.client, "ping", Origin="null").status_code, 403)


class DefinitionTests(SimpleTestCase):
    """How the tools describe themselves."""

    def test_every_tool_is_read_only_and_closed(self) -> None:
        """Each has a title, is marked read-only, and takes no argument it
        does not declare."""
        for tool in rpc(self.client, "tools/list").json()["result"]["tools"]:
            with self.subTest(tool["name"]):
                self.assertTrue(tool["title"])
                self.assertIs(tool["annotations"]["readOnlyHint"], True)
                self.assertIs(tool["annotations"]["destructiveHint"], False)
                self.assertIs(tool["inputSchema"]["additionalProperties"], False)

    def test_limits_shown_are_those_in_force(self) -> None:
        """Changing a setting changes the schema and the description."""
        limits = ApiSettings(mcp_class_search_max=13, mcp_lookup_max_objects=11)
        with override_settings(API_LIMITS=limits):
            search = TOOLS["find_top_objects_for_class"].definition()
            lookup = TOOLS["get_object_forecasts"].definition()

        self.assertEqual(search["inputSchema"]["properties"]["limit"]["maximum"], 13)
        self.assertIn("13 at most", search["description"])
        self.assertIn("at most 11", lookup["description"])

    def test_a_failure_is_not_shown(self) -> None:
        """An unexpected fault gives the fixed message, not its text."""
        tool = "seldon.mcp.tools.service_description"
        with mock.patch(tool, side_effect=RuntimeError("secret host")):
            with mock.patch(
                "seldon.mcp.tools.run_guarded", side_effect=lambda fn, **_: fn()
            ):
                response = rpc(self.client, "tools/call", {"name": "describe_seldon"})

        result = response.json()["result"]
        self.assertIs(result["isError"], True)
        self.assertEqual(result["structuredContent"]["code"], "internal_error")
        self.assertNotIn(b"secret", response.content)
