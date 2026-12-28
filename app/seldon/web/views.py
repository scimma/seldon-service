"""Views of the site's pages.

Home and Connect are pages of text. Each data page renders a frame: the shared header
and footer, a plain loading message, and the page's script, which fetches
the read API and draws what it returns. The server reads the database only
to answer an object page for an object never received with a 404.
"""

import json
import logging
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from seldon.read import parse_whole
from seldon.read.links import site_url
from seldon.read.objects import search_objects

logger = logging.getLogger("seldon.web")

#: The Team page's roster: affiliations in display order, each with its
#: members' names, short bios and optional portrait files under
#: ``static/web/team/``.
TEAM_ROSTER = Path(__file__).resolve().parent / "team.json"


def home(request: HttpRequest) -> HttpResponse:
    """Render the Home page, the landing page: what SELDON is and what each
    page shows.

    Args:
        request: The request.

    Returns:
        The page.
    """
    return render(request, "web/home.html", {"active": "home"})


def connect(request: HttpRequest) -> HttpResponse:
    """Render the page that says how to connect a chat assistant.

    Args:
        request: The request.

    Returns:
        The page.
    """
    limits = settings.API_LIMITS
    return render(
        request,
        "web/connect.html",
        {
            "active": "connect",
            "connector_url": site_url("/mcp"),
            "recording": limits.tool_call_recording,
            "retention_days": limits.tool_call_retention_days,
        },
    )


def objects(request: HttpRequest) -> HttpResponse:
    """Render the object list.

    Args:
        request: The request.

    Returns:
        The page.
    """
    return render(request, "web/objects.html", {"active": "objects"})


def _received(dia_object_id: str) -> bool:
    """Say whether a path names an object the service has received.

    Args:
        dia_object_id: The ``diaObjectId`` from the path, as text.

    Returns:
        Whether it is a decimal 64-bit identifier of a received object.
    """
    identifier = parse_whole(dia_object_id)
    return identifier is not None and search_objects(identifier)["total"] > 0


def object_page(request: HttpRequest, dia_object_id: str) -> HttpResponse:
    """Render one object's page, or say there is no such object.

    Args:
        request: The request.
        dia_object_id: The ``diaObjectId`` from the path.

    Returns:
        The page, or a 404 page with a plain message when the object was
        never received or the id is not a ``diaObjectId``.
    """
    if not _received(dia_object_id):
        logger.debug("object page for unknown diaObjectId %r", dia_object_id)
        return render(
            request,
            "web/no_object.html",
            {"active": "objects", "dia_object_id": dia_object_id},
            status=404,
        )
    return render(
        request,
        "web/object.html",
        {"active": "objects", "dia_object_id": dia_object_id},
    )


def comparison(request: HttpRequest) -> HttpResponse:
    """Render the forecast-versus-later-data page.

    Args:
        request: The request.

    Returns:
        The page.
    """
    return render(request, "web/comparison.html", {"active": "comparison"})


def nights(request: HttpRequest) -> HttpResponse:
    """Render the nightly summary.

    Args:
        request: The request.

    Returns:
        The page.
    """
    return render(request, "web/nights.html", {"active": "nights", "night": ""})


def team(request: HttpRequest) -> HttpResponse:
    """Render the Team page from the roster file.

    The roster is read on each request, so editing the file needs no code
    change; a new portrait file needs a rebuilt image, like any static file.

    Args:
        request: The request.

    Returns:
        The page, grouping people by affiliation in the roster's order.
    """
    affiliations = json.loads(TEAM_ROSTER.read_text())["affiliations"]
    return render(
        request, "web/team.html", {"active": "team", "affiliations": affiliations}
    )


def night(request: HttpRequest, night: str) -> HttpResponse:
    """Render one night's summary.

    The path only has the form ``YYYY-MM-DD``; the page's script reports
    the API's error for a date that does not exist.

    Args:
        request: The request.
        night: The night's name from the path.

    Returns:
        The page.
    """
    return render(request, "web/nights.html", {"active": "nights", "night": night})
