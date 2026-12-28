"""Answer how the models are doing over a period.

The stored comparison of flux forecasts with later measurements and the
stored nightly figures, side by side, without the comparison's single
measurements and histogram bins.
"""

from collections import Counter
from datetime import date
from typing import Any

from seldon.comparison.refresh import COMPARED_MAX, flux_deployments
from seldon.read.comparison import stored_comparison
from seldon.read.labels import model_label
from seldon.read.nights import nightly_summary

#: What is counted of the detections due an outcome from a head.
OUTCOME_COUNTS = ("detections", "products", "refusals", "failures", "due")


def model_performance(from_night: date, to_night: date) -> dict[str, Any]:
    """Report the forecasts' comparison and the nightly figures of a period.

    Args:
        from_night: The first night.
        to_night: The last night, inclusive.

    Returns:
        The period; the comparison, per compared model and band, and head to
        head when there are two; the live flux models that it leaves out;
        the figures of each night; their totals, of alerts over every night
        and of the rest over the nights that are stored; and the caveats of both.
    """
    comparison = stored_comparison(from_night, to_night, limit=0, offset=0)
    nights = nightly_summary(from_night, to_night)
    head_to_head = comparison["head_to_head"]
    live = [model_label(d.package_name, d.package_version) for d in flux_deployments()]
    compared = (
        live[-COMPARED_MAX:]  # Those the first build will compare.
        if comparison["building"]
        else [found["model"] for found in comparison["models"]]
    )
    reported = [_night(entry) for entry in nights["nights"]]
    return {
        "from_night": from_night.isoformat(),
        "to_night": to_night.isoformat(),
        "caveats": [*comparison["caveats"], *nights["caveats"]],
        "comparison": {
            "definition": comparison["definition"],
            "building": comparison["building"],
            "updated_at": comparison["updated_at"],
            "flux_unit": comparison["flux_unit"],
            "measurements": comparison["total"],
            "models": [
                {
                    "model": found["model"],
                    "input": found["input"],
                    "shared": found["shared"],
                    "outside_shared": found["outside_shared"],
                    "bands": [
                        {
                            name: histogram[name]
                            for name in (
                                "band",
                                "count",
                                "within_one_sigma",
                                "median_bin",
                                "below",
                                "above",
                            )
                        }
                        for histogram in found["histograms"]
                    ],
                }
                for found in comparison["models"]
            ],
            "head_to_head": head_to_head
            and {
                "older": head_to_head["older"]["model"],
                "newer": head_to_head["newer"]["model"],
                "bands": head_to_head["bands"],
            },
            "live_models_left_out": [m for m in live if m not in compared],
        },
        "nights_definition": nights["definition"],
        "nights_checked_at": nights["checked_at"],
        "totals": _totals(reported),
        "nights": reported,
    }


def _night(entry: dict[str, Any]) -> dict[str, Any]:
    """Label a night's figures by model.

    Args:
        entry: The night, as ``nightly_summary`` gives it.

    Returns:
        The night, with each head's model as one member.
    """
    return entry | {
        part: [
            {
                "model": model_label(row["package_name"], row["package_version"]),
                **{
                    name: value
                    for name, value in row.items()
                    if name not in ("package_name", "package_version")
                },
            }
            for row in entry[part]
        ]
        for part in ("heads", "latency")
        if part in entry
    }


def _totals(nights: list[dict[str, Any]]) -> dict[str, Any]:
    """Add the nights' counts up, so that a reader need not.

    Args:
        nights: The nights, labeled by model.

    Returns:
        The alerts taken in; how many nights' further figures are stored;
        and over those, the owed and missed detections and each head's due
        detections by outcome. Percentiles cannot be added up, so there is
        no latency.
    """
    stored = [night for night in nights if not night["pending"]]
    detections: Counter = Counter()
    heads: dict[tuple[str, str, str], Counter] = {}
    for night in stored:
        detections.update(night["detections"])
        for row in night["heads"]:
            key = (row["model"]["name"], row["model"]["version"], row["head"])
            heads.setdefault(key, Counter()).update(
                {name: row[name] for name in OUTCOME_COUNTS}
            )
    return {
        "alerts": sum(night["alerts"]["all"] for night in nights),
        "nights_stored": len(stored),
        "detections": {name: detections[name] for name in ("owed", "missed")},
        "heads": [
            {
                "model": model_label(name, version),
                "head": head,
                **{outcome: counts[outcome] for outcome in OUTCOME_COUNTS},
            }
            for (name, version, head), counts in sorted(heads.items())
        ],
    }
