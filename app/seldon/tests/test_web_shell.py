"""Tests for the site shell: the values every page receives, the header and
footer, the Home page and the Team page.

Static files are collected once for the module into a temporary directory,
as ``test_web`` does, because the manifest storage refuses a name it has not
collected. These need the compose ``db`` service; run them with
``run/seldonctl slim_dev test``.
"""

import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from seldon.web.context_processors import site
from seldon_project.settings import resolve_site_preview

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


CHANGELOG_AT_TAG = "https://github.com/scimma/seldon-service/blob/{}/CHANGELOG.md"


class SiteContextTests(SimpleTestCase):
    """The values the shell reads from settings."""

    def context(self) -> dict:
        """The shell context for a plain request.

        Returns:
            What the context processor gives a template.
        """
        return site(RequestFactory().get("/"))

    def test_release_version_links_to_its_changelog(self) -> None:
        """A release version, bare as the cluster sets it or with its tag's
        ``v``, links to the changelog at that release's tag."""
        for version in ("0.2.3", "v0.2.3"):
            with self.subTest(version=version), override_settings(APP_VERSION=version):
                context = self.context()

                self.assertEqual(context["app_version"], version)
                self.assertEqual(
                    context["app_version_url"], CHANGELOG_AT_TAG.format("v0.2.3")
                )

    def test_other_versions_have_no_link(self) -> None:
        """A local build or a ``git describe`` value names no release, so it
        shows as text with no link."""
        for version in ("local", "v0.2.3-4-gabc1234"):
            with self.subTest(version=version), override_settings(APP_VERSION=version):
                self.assertIsNone(self.context()["app_version_url"])

    def test_preview_and_support_come_from_settings(self) -> None:
        """The preview flag and the support address reach every template."""
        with override_settings(SITE_PREVIEW=True, SUPPORT_EMAIL="help@example.org"):
            context = self.context()

        self.assertTrue(context["site_preview"])
        self.assertEqual(context["support_email"], "help@example.org")


class PreviewSettingTests(SimpleTestCase):
    """``SELDON_SITE_PREVIEW`` turns the preview marker on."""

    def resolve(self, value: str | None) -> bool:
        """Resolve the flag with the variable set to ``value``.

        Args:
            value: The variable's value, or ``None`` to leave it unset.

        Returns:
            The resolved flag.
        """
        env = {} if value is None else {"SELDON_SITE_PREVIEW": value}
        with mock.patch.dict(os.environ, env, clear=True):
            return resolve_site_preview()

    def test_unset_false_and_true(self) -> None:
        """Unset, empty and ``false`` are off; ``true`` is on, in any case."""
        self.assertFalse(self.resolve(None))
        self.assertFalse(self.resolve(""))
        self.assertFalse(self.resolve("false"))
        self.assertTrue(self.resolve("true"))
        self.assertTrue(self.resolve("TRUE"))

    def test_other_values_are_refused(self) -> None:
        """A value that is neither true nor false stops the service from
        starting rather than guessing."""
        with self.assertRaises(ImproperlyConfigured):
            self.resolve("yes")


#: The NSF awards the footer acknowledges, each linked to its award page.
NSF_AWARDS = (
    ("OAC-1841625", "https://www.nsf.gov/awardsearch/showAward?AWD_ID=1841625"),
    ("OAC-1934752", "https://www.nsf.gov/awardsearch/showAward?AWD_ID=1934752"),
    (
        "OAC-2311355",
        "https://www.nsf.gov/awardsearch/showAward?AWD_ID=2311355&amp;HistoricalAwards=false",
    ),
    ("AST-2432428", "https://www.nsf.gov/awardsearch/showAward?AWD_ID=2432428"),
)

NSF_DISCLAIMER = (
    "Any opinions, findings and conclusions or recommendations expressed in this"
    " material are those of the author(s) and do not necessarily reflect the views"
    " of the National Science Foundation."
)


class HeaderFooterTests(TestCase):
    """The header and footer every page shares, seen on the comparison page,
    which needs no data."""

    def page(self) -> str:
        """Fetch a page and return its HTML.

        Returns:
            The comparison page's HTML.
        """
        response = self.client.get("/comparison")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_header_marks_the_current_page(self) -> None:
        """The header carries the SCiMMA lockup linking Home, the name, and
        marks the page being shown."""
        html = self.page()

        self.assertIn(
            staticfiles_storage.url("web/img/logo-scimma-lockup-dark.svg"), html
        )
        self.assertIn('alt="SCiMMA"', html)
        self.assertIn(">SELDON<", html)
        self.assertIn('href="/comparison" aria-current="page"', html)
        self.assertNotIn('href="/nights" aria-current="page"', html)

    def test_preview_marker_follows_the_setting(self) -> None:
        """Covers the preview marker: shown when the deployment is a preview,
        absent otherwise."""
        with override_settings(SITE_PREVIEW=True):
            self.assertIn('class="preview-marker"', self.page())
        with override_settings(SITE_PREVIEW=False):
            self.assertNotIn('class="preview-marker"', self.page())

    def test_header_has_no_api_note_and_footer_links_the_api(self) -> None:
        """The old header note about the API is gone; the footer links the
        API's document and the connect page, and says both are previews."""
        html = self.page()

        self.assertNotIn("Data from the unstable API", html)
        footer = html[html.index("<footer") :]
        self.assertIn('href="/api/v0/openapi.json"', footer)
        self.assertIn('href="/connect"', footer)
        self.assertIn("preview", footer)

    def test_footer_support_issues_and_version(self) -> None:
        """The footer offers a support email with a body asking who is
        writing, the issue tracker, and the version linked to its changelog."""
        with override_settings(APP_VERSION="0.2.3"):
            html = self.page()

        self.assertIn(
            'href="mailto:support@scimma.org?subject=SELDON%20support%20request', html
        )
        for asked in ("Email:", "Name:", "Affiliation:"):
            self.assertIn(asked, html)
        self.assertIn('href="https://github.com/scimma/seldon-service/issues"', html)
        self.assertIn(
            'href="https://github.com/scimma/seldon-service/blob/v0.2.3/CHANGELOG.md">0.2.3</a>',
            html,
        )

    def test_local_version_shows_without_a_link(self) -> None:
        """A build that is not a release shows its version as plain text."""
        with override_settings(APP_VERSION="local"):
            html = self.page()

        self.assertIn('<span class="version">local</span>', html)

    def test_footer_has_no_privacy_link(self) -> None:
        """The connect page says what is recorded; there is no privacy notice
        to link."""
        footer = self.page().split("<footer", 1)[1]

        self.assertNotIn("rivacy", footer)

    def test_institutions_in_order(self) -> None:
        """SkAI, Northwestern, UIUC NCSA and CAPS, then SCiMMA with its mark."""
        footer = self.page().split("<footer", 1)[1]
        hrefs = (
            "https://skai-institute.org/",
            "https://www.northwestern.edu/",
            "https://ncsa.illinois.edu/",
            "https://caps.ncsa.illinois.edu/",
            "https://www.scimma.org/",
        )

        positions = [footer.index(f'href="{href}"') for href in hrefs]
        self.assertEqual(positions, sorted(positions))
        self.assertIn(staticfiles_storage.url("web/img/scimma-logo.svg"), footer)

    def test_funding_acknowledgements(self) -> None:
        """The NSF sentence names its four awards, each linked, and its
        disclaimer; SkAI's line follows with its NSF award linked."""
        footer = self.page().split("<footer", 1)[1]

        self.assertIn(
            "This project is supported by National Science Foundation grants", footer
        )
        for award, url in NSF_AWARDS:
            with self.subTest(award=award):
                self.assertIn(f'<a href="{url}">{award}</a>', footer)
        self.assertIn(NSF_DISCLAIMER, footer)
        self.assertIn(
            'Supported by NSF award <a href="https://www.nsf.gov/awardsearch/'
            'showAward?AWD_ID=2421845&amp;HistoricalAwards=false">2421845</a>'
            " and Simons Foundation award MPS-AI-00010513",
            footer,
        )
        self.assertLess(footer.index(NSF_DISCLAIMER), footer.index("Supported by NSF"))


class HomePageTests(TestCase):
    """The Home page at the site root, and the object list's new address."""

    def test_home_is_the_site_root(self) -> None:
        """The root shows Home, marked current, with the paper to cite and
        the API link with its warning."""
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('href="/" aria-current="page"', html)
        self.assertIn("SELDON: Supernova Explosions Learned by Deep ODE Networks", html)
        self.assertIn('href="https://github.com/skai-institute/seldon"', html)
        main = html.split("<main>", 1)[1].split("</main>", 1)[0]
        self.assertIn('href="/api/v0/openapi.json"', main)
        self.assertIn("may still change", main)

    def test_home_describes_each_page(self) -> None:
        """Home links each page it describes."""
        main = self.client.get("/").content.decode().split("<main>", 1)[1]

        for link in ("/objects", "/comparison", "/nights", "/connect", "/team"):
            with self.subTest(link=link):
                self.assertIn(f'href="{link}"', main)

    def test_preview_sentence_follows_the_setting(self) -> None:
        """Home says the site is a preview only when the deployment is one."""
        with override_settings(SITE_PREVIEW=True):
            self.assertContains(self.client.get("/"), 'class="note preview"')
        with override_settings(SITE_PREVIEW=False):
            self.assertNotContains(self.client.get("/"), 'class="note preview"')

    def test_object_list_moved_to_objects(self) -> None:
        """The object list is at ``/objects``, marked current, with its
        script; the root no longer loads it."""
        response = self.client.get("/objects")

        self.assertContains(response, 'href="/objects" aria-current="page"')
        self.assertContains(response, staticfiles_storage.url("web/objects.js"))
        self.assertNotContains(
            self.client.get("/"), staticfiles_storage.url("web/objects.js")
        )

    def test_unknown_object_links_back_to_the_list(self) -> None:
        """The no-such-object page links back to ``/objects``."""
        response = self.client.get("/objects/999")

        self.assertContains(
            response, '<a href="/objects">Back to the object list</a>', status_code=404
        )

    def test_home_reads_no_database(self) -> None:
        """Home is built from settings and its template alone."""
        with self.assertNumQueries(0):
            self.client.get("/")


#: A roster with two affiliations, one member without a portrait.
FIXTURE_ROSTER = Path(__file__).resolve().parent / "fixtures" / "team.json"

#: A roster with no one listed yet.
EMPTY_ROSTER = Path(__file__).resolve().parent / "fixtures" / "team_empty.json"


class TeamPageTests(TestCase):
    """The Team page, read from the roster file."""

    def test_roster_by_affiliation_in_file_order(self) -> None:
        """Affiliations appear in the roster's order; a member with a
        portrait shows it, one without gets a placeholder."""
        with mock.patch("seldon.web.views.TEAM_ROSTER", FIXTURE_ROSTER):
            response = self.client.get("/team")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('href="/team" aria-current="page"', html)
        self.assertLess(
            html.index("Northwestern University"),
            html.index("University of Illinois Urbana-Champaign"),
        )
        self.assertIn(
            f'src="{staticfiles_storage.url("web/team/test-portrait.png")}"', html
        )
        self.assertIn('alt="Portrait of Test Person One"', html)
        self.assertIn("Runs the service.", html)
        self.assertEqual(html.count('class="member-photo placeholder"'), 2)

    def test_empty_roster_says_it_is_being_prepared(self) -> None:
        """With no one listed yet, the page says so and keeps its header and
        footer."""
        with mock.patch("seldon.web.views.TEAM_ROSTER", EMPTY_ROSTER):
            response = self.client.get("/team")

        self.assertContains(response, "The team list is being prepared.")
        self.assertContains(response, 'href="/team" aria-current="page"')
        self.assertContains(response, "<footer")

    def test_team_reads_no_database(self) -> None:
        """The Team page is built from the roster file alone."""
        with mock.patch("seldon.web.views.TEAM_ROSTER", FIXTURE_ROSTER):
            with self.assertNumQueries(0):
                self.client.get("/team")

    def test_every_portrait_in_the_roster_exists(self) -> None:
        """Each portrait the shipped roster and the test roster name is a
        file under the team's static directory, so no page asks the static
        storage for a file it never collected."""
        portraits = Path(__file__).resolve().parent.parent / "web/static/web/team"
        roster = Path(__file__).resolve().parent.parent / "web/team.json"
        for path in (roster, FIXTURE_ROSTER):
            for affiliation in json.loads(path.read_text())["affiliations"]:
                for member in affiliation["members"]:
                    if member.get("portrait"):
                        with self.subTest(path=path.name, member=member["name"]):
                            self.assertTrue((portraits / member["portrait"]).is_file())
