"""Tests for the API's limits, read from the environment."""

import importlib
import sys
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from seldon.config.api import ApiSettings, load_api_settings


class ApiSettingsTests(SimpleTestCase):
    """Every cap is a ``SELDON_`` variable checked when it is loaded."""

    def load(self, **env: str) -> ApiSettings:
        """Load the settings from an environment holding only these variables.

        Args:
            **env: The variables.

        Returns:
            The settings.
        """
        with mock.patch.dict("os.environ", env, clear=True):
            return load_api_settings()

    def test_defaults(self) -> None:
        """With nothing set, the documented defaults apply and there is no
        public address, so the consumer and forecasters can start."""
        found = self.load()

        self.assertEqual(
            (found.api_lookup_max_objects, found.mcp_lookup_max_objects), (100, 20)
        )
        self.assertEqual(
            (found.api_class_search_default, found.api_class_search_max), (10, 50)
        )
        self.assertEqual(
            (found.mcp_class_search_default, found.mcp_class_search_max), (10, 20)
        )
        self.assertEqual((found.api_max_nights, found.mcp_max_nights), (31, 31))
        self.assertEqual(found.mcp_result_max_characters, 140_000)
        self.assertEqual(found.api_page_max, 200)
        self.assertEqual(found.heavy_request_limit, 2)
        self.assertEqual(found.tool_call_retention_days, 90)
        self.assertIs(found.tool_call_recording, True)
        self.assertEqual(found.broker_names, ())
        self.assertIsNone(found.public_base_url)

    def test_environment_replaces_the_defaults(self) -> None:
        """A set variable is used; an empty one means the default."""
        found = self.load(
            SELDON_API_LOOKUP_MAX_OBJECTS="7",
            SELDON_API_MAX_NIGHTS="",
            SELDON_DESCRIBED_BROKERS="fink, lasair",
            SELDON_PUBLIC_BASE_URL="https://seldon.example.org/",
        )

        self.assertEqual(found.api_lookup_max_objects, 7)
        self.assertEqual(found.api_max_nights, 31)
        self.assertEqual(found.broker_names, ("fink", "lasair"))
        self.assertEqual(found.public_base_url, "https://seldon.example.org")

    def test_nonsense_is_refused_naming_the_variable(self) -> None:
        """A cap of zero, a value that is not a whole number, a default over
        its maximum, a page too small for the Comparison page, records kept
        under a month, an unknown broker and an address that is not http(s)
        each stop the load."""
        for name, value in (
            ("SELDON_API_LOOKUP_MAX_OBJECTS", "0"),
            ("SELDON_MCP_LOOKUP_MAX_OBJECTS", "-1"),
            ("SELDON_HEAVY_REQUEST_LIMIT", "two"),
            ("SELDON_API_MAX_NIGHTS", "1.5"),
            ("SELDON_API_CLASS_SEARCH_DEFAULT", "51"),
            ("SELDON_MCP_CLASS_SEARCH_DEFAULT", "21"),
            ("SELDON_API_PAGE_MAX", "99"),
            ("SELDON_TOOL_CALL_RETENTION_DAYS", "30"),
            ("SELDON_DESCRIBED_BROKERS", "fink,nonesuch"),
            ("SELDON_PUBLIC_BASE_URL", "seldon.example.org"),
        ):
            with self.subTest(name=name, value=value):
                with self.assertRaisesRegex(ImproperlyConfigured, name):
                    self.load(**{name: value})


class WebServerStartTests(SimpleTestCase):
    """Only the web server needs the public address."""

    def start(self) -> None:
        """Import the WSGI module afresh, as the web server does."""
        sys.modules.pop("seldon_project.wsgi", None)
        importlib.import_module("seldon_project.wsgi")

    def test_web_server_needs_the_public_address(self) -> None:
        """Without the address the WSGI module refuses to load; with one it
        loads."""
        with override_settings(API_LIMITS=ApiSettings(public_base_url=None)):
            with self.assertRaisesRegex(ImproperlyConfigured, "SELDON_PUBLIC_BASE_URL"):
                self.start()
        with override_settings(
            API_LIMITS=ApiSettings(public_base_url="https://seldon.example.org")
        ):
            self.start()
