"""Tests for the site shell: the values every page receives, the header and
footer, the Home page and the Team page.

Static files are collected once for the module into a temporary directory,
as ``test_web`` does, because the manifest storage refuses a name it has not
collected. These need the compose ``db`` service; run them with
``run/seldonctl slim_dev test``.
"""

import os
import shutil
import tempfile
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, override_settings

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
