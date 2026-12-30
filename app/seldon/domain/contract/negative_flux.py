"""Tell a light curve that never rises above the reference image.

Rubin measures flux on the difference between an image and a reference image,
so a negative flux means that the object was fainter than in the reference.
Given only negative flux the models still answer, and nothing in the answer
shows that it may mean nothing, so the service adds this caveat to it.
"""

from collections.abc import Mapping
from typing import Any

#: The caveat of a product whose light curve has only negative flux.
NEGATIVE_FLUX_ONLY = "negative_flux_only"


def negative_flux_caveat(light_curve: Mapping[str, Any]) -> dict[str, Any] | None:
    """Give the caveat a light curve calls for.

    ``seldon.read.class_store`` applies the same rule in SQL to the products
    already stored.

    Args:
        light_curve: The packet a package was given, in its JSON form.

    Returns:
        The caveat, as a product stores it, when every flux is below zero;
        otherwise, or without any point, ``None``.
    """
    points = light_curve.get("points") or []
    if not points or not all(point["flux"] < 0 for point in points):
        return None
    return {"code": NEGATIVE_FLUX_ONLY, "detail": {"n_points": len(points)}}
