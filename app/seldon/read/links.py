"""Addresses that lead from an answer to the rest of what is stored."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlencode

from django.conf import settings


def site_url(path: str, query: Mapping[str, Any] | None = None) -> str:
    """Give an address on this deployment.

    Args:
        path: The path, starting with a slash.
        query: Query parameters; those with the value ``None`` are left out.

    Returns:
        The full address, or the path alone where the process has no public
        address (only the web server must have one).
    """
    given = {k: v for k, v in (query or {}).items() if v is not None}
    base = settings.API_LIMITS.public_base_url or ""
    return base + path + (f"?{urlencode(given)}" if given else "")


def object_links(dia_object_id: int) -> dict[str, str]:
    """Link an object to its page and to everything stored for it.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.

    Returns:
        The address of its page and of its full record over REST.
    """
    return {
        "page": site_url(f"/objects/{dia_object_id}"),
        "rest": site_url(f"/api/v0/objects/{dia_object_id}"),
    }


def flux_curve_url(
    dia_object_id: int,
    dia_source_id: int,
    package_name: str,
    package_version: str,
    head: str,
) -> str:
    """Link a flux forecast's summary to its whole curve.

    Args:
        dia_object_id: Rubin's ``diaObjectId``.
        dia_source_id: The detection the forecast was made from.
        package_name: The model's package name.
        package_version: Its version.
        head: The head's name.

    Returns:
        The REST address of the curve.
    """
    return site_url(
        f"/api/v0/objects/{dia_object_id}/forecasts/{quote(str(dia_source_id))}",
        {
            "package_name": package_name,
            "package_version": package_version,
            "head": head,
        },
    )
