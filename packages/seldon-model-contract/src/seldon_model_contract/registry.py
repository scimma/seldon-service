"""The registry of survey names and their band spellings.

A filter is named by a ``(survey, band)`` pair: the survey in lower case and
the band in that survey's own spelling. Two packages, or a package and a
broker, that name the same filter must spell it the same way, so contract 1.1
fixes the spellings here and the conformance kit rejects any other. Matching
is exact and case-sensitive: DES ``y`` is registered and ``Y`` is not.

The registry starts in contract 1.1 and applies only to packages that declare
1.1 or later. Adding a survey or a band is a minor contract version, and each
entry records the version that introduced it.
"""

from collections.abc import Mapping
from types import MappingProxyType

from seldon_model_contract.version import CONTRACT_1_1, at_least

_NIRCAM = (
    "F070W F090W F115W F140M F150W F150W2 F162M F164N F182M F187N F200W "
    "F210M F212N F250M F277W F300M F322W2 F323N F335M F356W F360M F405N "
    "F410M F430M F444W F460M F466N F470N F480M"
).split()

_BANDS: dict[str, tuple[str, ...]] = {
    "lsst": ("u", "g", "r", "i", "z", "y"),
    "ztf": ("g", "r", "i"),
    "ps1": ("g", "r", "i", "z", "y"),
    "des": ("u", "g", "r", "i", "z", "y"),
    "roman": ("F062", "F087", "F106", "F129", "F146", "F158", "F184", "F213"),
    "jwst": tuple(_NIRCAM),
}

REGISTRY: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        survey: MappingProxyType({band: CONTRACT_1_1 for band in bands})
        for survey, bands in _BANDS.items()
    }
)
"""Survey to band spelling to the contract version that registered it."""


def is_registered(survey: str, band: str, version: str) -> bool:
    """Whether ``(survey, band)`` is a registered pair in contract ``version``.

    Args:
        survey: The survey name.
        band: The band in the survey's own spelling.
        version: The contract version a package declares.

    Returns:
        ``True`` when the pair was registered in ``version`` or earlier.
    """
    introduced = REGISTRY.get(survey, {}).get(band)
    return introduced is not None and at_least(version, introduced)


def registered_surveys(version: str) -> tuple[str, ...]:
    """The surveys with at least one band registered in contract ``version``.

    Args:
        version: A contract version.

    Returns:
        The survey names, in registry order.
    """
    return tuple(s for s in REGISTRY if registered_bands(s, version))


def registered_bands(survey: str, version: str) -> tuple[str, ...]:
    """The band spellings registered for ``survey`` in contract ``version``.

    Args:
        survey: The survey name.
        version: A contract version.

    Returns:
        The bands, in registry order; empty for an unregistered survey.
    """
    return tuple(
        band
        for band, introduced in REGISTRY.get(survey, {}).items()
        if at_least(version, introduced)
    )
