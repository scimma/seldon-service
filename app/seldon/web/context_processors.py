"""Values every page's header and footer show.

They come from settings alone: no database query and no API call, so the
shell adds nothing to the cost of a page.
"""

import re

from django.conf import settings
from django.http import HttpRequest

#: A release version: the image tag (``0.2.3``) or the git tag (``v0.2.3``).
RELEASE = re.compile(r"v?([0-9]+\.[0-9]+\.[0-9]+)")

CHANGELOG_AT_TAG = "https://github.com/scimma/seldon-service/blob/v{}/CHANGELOG.md"


def version_url(version: str) -> str | None:
    """Link a release version to the changelog at its tag.

    Args:
        version: The running version, ``APP_VERSION``.

    Returns:
        The changelog's URL at the release's tag, or ``None`` when the
        version names no release, as a local build or a ``git describe``
        value does not.
    """
    match = RELEASE.fullmatch(version)
    return CHANGELOG_AT_TAG.format(match.group(1)) if match else None


def site(request: HttpRequest) -> dict:
    """Give every template the running version, the preview flag and the
    support address.

    Args:
        request: The request being rendered.

    Returns:
        The values the header and footer read.
    """
    return {
        "app_version": settings.APP_VERSION,
        "app_version_url": version_url(settings.APP_VERSION),
        "site_preview": settings.SITE_PREVIEW,
        "support_email": settings.SUPPORT_EMAIL,
    }
