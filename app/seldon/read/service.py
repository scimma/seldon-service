"""Describe the service: its models, brokers, limits and what it cannot answer.

The web server has neither the consumer's broker switches nor its
credentials, so the brokers in use come from ``SELDON_DESCRIBED_BROKERS``
and their cuts from the same settings classes the consumer reads.
"""

from typing import Any

from django.conf import settings
from django.utils import timezone

from seldon.config.brokers import BabamulSettings, FinkSettings, LasairSettings
from seldon.models import HeadRevision, ModelDeployment
from seldon.read import iso
from seldon.read.caveats import service_caveat
from seldon.read.class_search import CLASS_SEARCH_NIGHTS, class_heads
from seldon.read.labels import UNCALIBRATED, model_label
from seldon.read.links import site_url

PURPOSE = (
    "SELDON runs supernova models on Rubin Observatory transients as brokers "
    "deliver their alerts, and keeps every model's class probabilities and "
    "flux forecasts. It answers for objects by diaObjectId, ranks objects by "
    "a model's score for a class, and reports how the forecasts compared with "
    "later measurements."
)

NIGHT_DEFINITION = (
    "A night runs from 12:00 UTC to 12:00 UTC the next day and is named by "
    "the date it starts on."
)

CALIBRATION_NOTE = (
    "No model here has a published calibration measurement for this kind of "
    "input, so every class probability is an uncalibrated model score. It is "
    "not the likelihood that the object is of that class."
)

#: Questions the service does not answer, and where to go instead.
DOES_NOT_ANSWER = (
    "SELDON does not forecast photometry you submit. It forecasts only Rubin "
    "objects its brokers delivered. The request is tracked at "
    "https://github.com/scimma/seldon-service/issues/79.",
    "SELDON does not look objects up by TNS name or sky position. The SCiMMA "
    "Crossmatch service (https://github.com/scimma/crossmatch-service) turns "
    "both into diaObjectIds.",
    "SELDON does not say which objects deserve follow-up or how reliable a "
    "forecast is, and it does not combine the models' scores into one answer.",
    "SELDON does not hold spectroscopic classifications, host galaxies or "
    "redshifts. The brokers and TNS serve those.",
    "SELDON does not hold complete Rubin light curves, only the measurements "
    "that came with the alerts it received. The brokers serve the full ones.",
    "An object missing from SELDON may still exist in Rubin data: an object "
    "that does not qualify within the 7-day hold is dropped.",
)


def service_description() -> dict[str, Any]:
    """Describe this deployment to a program or an assistant.

    Returns:
        The purpose, the live models with their heads and classes, the
        brokers with their roles and cuts, the calibration status, the night
        definition, the default class-search period, the limits in force over
        REST and in chat, what the service does not answer, and links. A
        caveat says so when the deployment names no brokers.
    """
    limits = settings.API_LIMITS
    brokers = _brokers(limits.broker_names)
    return {
        "service": "SELDON",
        "purpose": PURPOSE,
        "caveats": (
            []
            if brokers
            else [
                service_caveat(
                    "brokers_not_listed",
                    "This deployment does not say which brokers it reads; the "
                    "empty list does not mean that there are none.",
                )
            ]
        ),
        "models": _live_models(),
        "calibration": UNCALIBRATED,
        "calibration_note": CALIBRATION_NOTE,
        "brokers": brokers,
        "night_definition": NIGHT_DEFINITION,
        "class_search_default_nights": min(CLASS_SEARCH_NIGHTS, limits.api_max_nights),
        "limits": {
            "rest": {
                "lookup_max_objects": limits.api_lookup_max_objects,
                "class_search_default": limits.api_class_search_default,
                "class_search_max": limits.api_class_search_max,
                "max_nights": limits.api_max_nights,
                "page_max": limits.api_page_max,
            },
            "chat": {
                "lookup_max_objects": limits.mcp_lookup_max_objects,
                "class_search_default": limits.mcp_class_search_default,
                "class_search_max": limits.mcp_class_search_max,
                "max_nights": limits.mcp_max_nights,
            },
            "heavy_requests_at_once": limits.heavy_request_limit,
            "request_budget_seconds": float(settings.API_REQUEST_BUDGET_SECONDS),
        },
        "does_not_answer": list(DOES_NOT_ANSWER),
        "links": {
            "website": site_url("/"),
            "openapi": site_url("/api/v0/openapi.json"),
            "contract": "https://github.com/scimma/agent-response-contract",
        },
    }


def _live_models() -> list[dict[str, Any]]:
    """List the live models and what each of their heads returns.

    Returns:
        Per live deployment, by registration, the model and its heads: each
        declared head's name, output kind, whether it is enabled now, and
        the classes in its newest scores (``None`` for a head that gives no
        class probabilities, empty before its first).
    """
    now = timezone.now()
    enabled = {
        (deployment, head): on
        for deployment, head, on in HeadRevision.objects.filter(
            deployment__retired_at__isnull=True, effective_at__lte=now
        )
        .order_by("effective_at", "pk")
        .values_list("deployment", "head", "enabled")
    }
    classes = {(c.deployment.pk, c.head): list(c.classes) for c in class_heads()}
    return [
        {
            "model": model_label(deployment.package_name, deployment.package_version),
            "registered_at": iso(deployment.registered_at),
            "heads": [
                {
                    "head": head["name"],
                    "output_kind": head["output_kind"],
                    "enabled": enabled.get((deployment.pk, head["name"]), False),
                    "classes": classes.get((deployment.pk, head["name"])),
                }
                for head in deployment.declaration.get("heads", [])
            ],
        }
        for deployment in ModelDeployment.objects.filter(
            retired_at__isnull=True
        ).order_by("registered_at", "pk")
    ]


def _brokers(names: tuple[str, ...]) -> list[dict[str, Any]]:
    """Describe the brokers the deployment names.

    Args:
        names: Their configured names.

    Returns:
        Each one's name, role and cuts; a full-stream broker qualifies no
        detection, so its cuts are ``None``.
    """
    known = {
        broker.name: broker
        for broker in (FinkSettings, LasairSettings, BabamulSettings)
    }
    described = []
    for name in names:
        # Not enabled: the settings then ask for no credentials.
        broker = known[name](enabled=False)
        cuts = broker.thresholds
        described.append(
            {
                "name": name,
                "role": broker.role.value,
                "reliability_cut": None if cuts is None else cuts.reliability_cut,
                "sn_like_threshold": None if cuts is None else cuts.sn_like_threshold,
            }
        )
    return described
