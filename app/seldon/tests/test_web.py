"""Tests for the team pages served at the site root.

The pages are server-rendered shells whose scripts fetch the read API, so
these tests check what the server gives: each page, its header and
script, the unknown-object page, the static files WhiteNoise serves, and
that no page loads anything from another host. Static files are collected
once for the module into a temporary directory, as the service image does
at build time. These need the compose ``db`` service; run them with
``run/seldonctl slim_dev test``.
"""

import re
import shutil
import tempfile

from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.management import call_command
from django.test import TestCase, override_settings

from seldon.config.api import ApiSettings
from seldon.models import RubinObject

#: A real-sized ``diaObjectId``, above what a JavaScript number holds exactly.
BIG_ID = 170019696011640884

#: Each page, the script it loads, and whether it draws plots.
PAGES = (
    ("/objects", "web/objects.js", False),
    (f"/objects/{BIG_ID}", "web/object.js", True),
    ("/comparison", "web/comparison.js", True),
    ("/nights", "web/nights.js", False),
    ("/nights/2026-11-13", "web/nights.js", False),
)

#: The links every page's header carries: Home, Objects, Forecast vs later
#: data, Nights, Connect and Team.
NAV_LINKS = (
    'href="/"',
    'href="/objects"',
    'href="/comparison"',
    'href="/nights"',
    'href="/connect"',
    'href="/team"',
)

#: An absolute or protocol-relative URL a browser would load: a ``src`` or
#: ``srcset``, a stylesheet ``<link href>``, or a CSS ``url(...)``. Plain
#: ``<a href>`` links to other sites are allowed.
LOADED_FROM_ANOTHER_HOST = re.compile(
    r"""(?:\bsrc(?:set)?\s*=\s*["']?|<link\b[^>]*\bhref\s*=\s*["']?|url\(\s*["']?)"""
    r"""(?:https?:)?//[A-Za-z0-9.-]+""",
    re.IGNORECASE,
)

_static_root: str | None = None
_settings: override_settings | None = None


def setUpModule() -> None:
    """Collect static files into a temporary directory the tests serve."""
    global _static_root, _settings
    _static_root = tempfile.mkdtemp(prefix="seldon-static-")
    _settings = override_settings(STATIC_ROOT=_static_root)
    _settings.enable()
    call_command("collectstatic", interactive=False, verbosity=0)


def tearDownModule() -> None:
    """Restore the settings and remove the collected files."""
    if _settings is not None:
        _settings.disable()
    if _static_root is not None:
        shutil.rmtree(_static_root, ignore_errors=True)


class PageTests(TestCase):
    """The four pages and the night detail."""

    @classmethod
    def setUpTestData(cls) -> None:
        """An object the object page can show."""
        RubinObject.objects.create(dia_object_id=BIG_ID)

    def test_each_page_has_the_navigation_and_its_script(self) -> None:
        """Every page answers 200 with the shared header and its links, the
        shared script and its own, at their collected (hashed) names."""
        for path, script, plots in PAGES:
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('<header class="site-header"', html)
                for link in NAV_LINKS:
                    self.assertIn(link, html)
                self.assertIn(f'src="{staticfiles_storage.url(script)}"', html)
                self.assertIn(f'src="{staticfiles_storage.url("web/common.js")}"', html)
                self.assertEqual(
                    staticfiles_storage.url("vendor/plotly.min.js") in html, plots
                )

    def test_object_page_carries_the_id_as_text(self) -> None:
        """The object page hands its script the full ``diaObjectId`` as a
        string, so no digit is lost to a JavaScript number."""
        response = self.client.get(f"/objects/{BIG_ID}")

        self.assertContains(response, f'data-dia-object-id="{BIG_ID}"')

    def test_unknown_object_is_not_found(self) -> None:
        """An object never received gives 404 with a plain message and the
        header, and loads no page script."""
        response = self.client.get("/objects/999")

        self.assertContains(response, "No such object", status_code=404)
        self.assertContains(response, '<header class="site-header"', status_code=404)
        self.assertNotContains(
            response, staticfiles_storage.url("web/object.js"), status_code=404
        )

    def test_object_id_that_is_not_a_number_is_not_found(self) -> None:
        """A path id that is not a decimal integer, or is past 64 bits, is
        no such object."""
        for wanted in ("abc", "-5", str(2**63)):
            with self.subTest(wanted=wanted):
                response = self.client.get(f"/objects/{wanted}")

                self.assertContains(response, "No such object", status_code=404)

    def test_night_detail_needs_a_date(self) -> None:
        """A night path that is not ``YYYY-MM-DD`` is not a page."""
        self.assertEqual(self.client.get("/nights/yesterday").status_code, 404)

    def test_pages_load_nothing_from_another_host(self) -> None:
        """No page loads a script, image, stylesheet or font from another
        host: everything a browser fetches comes from the service. Links to
        other sites, such as the footer's, are allowed."""
        paths = [path for path, _, _ in PAGES] + [
            "/",
            "/connect",
            "/team",
            "/objects/999",
        ]
        for path in paths:
            with self.subTest(path=path):
                html = self.client.get(path).content.decode()

                self.assertEqual(LOADED_FROM_ANOTHER_HOST.findall(html), [])

    def test_loaded_resource_check_tells_links_from_loads(self) -> None:
        """The check passes an outbound link and catches each way a page
        could load from another host."""
        self.assertEqual(
            LOADED_FROM_ANOTHER_HOST.findall('<a href="https://www.nsf.gov/">NSF</a>'),
            [],
        )
        for html in (
            '<script src="https://cdn.example.org/x.js"></script>',
            '<img src="//cdn.example.org/x.png">',
            '<img srcset="https://cdn.example.org/x.png 2x">',
            '<link rel="stylesheet" href="https://cdn.example.org/x.css">',
            '<style>body { background: url("https://cdn.example.org/x.png") }</style>',
        ):
            with self.subTest(html=html):
                self.assertNotEqual(LOADED_FROM_ANOTHER_HOST.findall(html), [])

    def test_connect_page_gives_the_address(self) -> None:
        """The page shows the address built from the setting, how long calls
        are recorded, the preview status, and links the API's document."""
        limits = ApiSettings(
            public_base_url="https://seldon.example.org/", tool_call_retention_days=45
        )
        with override_settings(API_LIMITS=limits), self.assertNumQueries(0):
            response = self.client.get("/connect")

        self.assertContains(response, "<code>https://seldon.example.org/mcp</code>")
        self.assertContains(response, "deleted after 45 days")
        self.assertContains(response, "This interface is a preview")
        self.assertContains(response, "These steps are for Claude in a browser")
        self.assertContains(response, 'href="/api/v0/openapi.json"')

    def test_connect_page_when_nothing_is_recorded(self) -> None:
        """With recording off the page does not claim that calls are kept."""
        with override_settings(API_LIMITS=ApiSettings(tool_call_recording=False)):
            response = self.client.get("/connect")

        self.assertContains(response, "Tool calls are not being recorded")
        self.assertNotContains(response, "SELDON keeps the time")

    def test_health_and_api_routes_still_answer(self) -> None:
        """Mounting the pages at the root leaves ``/healthz`` and the API in
        place."""
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        response = self.client.get(f"/api/v0/objects/{BIG_ID}")
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(response.status_code, 200)


class StaticFileTests(TestCase):
    """Static files come from the image through WhiteNoise."""

    def test_plotly_and_page_scripts_are_served_cacheable(self) -> None:
        """Plotly, a page script and the stylesheet are served at their
        hashed names with a long-lived cache header, and Plotly keeps its
        license header."""
        for name in (
            "vendor/plotly.min.js",
            "web/object.js",
            "web/site.css",
            "web/img/logo-scimma-lockup-dark.svg",
            "web/img/scimma-logo.svg",
        ):
            with self.subTest(name=name):
                response = self.client.get(staticfiles_storage.url(name))

                self.assertEqual(response.status_code, 200)
                self.assertIn("immutable", response["Cache-Control"])
                self.assertIn("max-age=", response["Cache-Control"])
                body = b"".join(response.streaming_content)
                if name == "vendor/plotly.min.js":
                    self.assertTrue(body.startswith(b"/**\n* plotly.js v3.7.0"))
                    self.assertIn(b"Licensed under the MIT license", body[:200])

    def test_compressed_copy_is_served_to_gzip_clients(self) -> None:
        """A client that accepts gzip gets Plotly compressed."""
        response = self.client.get(
            staticfiles_storage.url("vendor/plotly.min.js"),
            HTTP_ACCEPT_ENCODING="gzip",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Encoding"], "gzip")
