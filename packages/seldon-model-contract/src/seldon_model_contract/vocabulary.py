"""The shared codes for refusals and caveats.

Every package refuses and qualifies its products in these terms, so the
service and its consumers can count and filter them across model versions
without reading message text. A package decides which code applies; the
contract only fixes what each code means.

Adding a code is a minor contract version, and each code records the version
that introduced it, so a package is judged by the vocabulary of the version it
declares. A reader that meets a code it does not know keeps it as given rather
than dropping it.
"""

from enum import Enum

from seldon_model_contract.version import CONTRACT_1_0, CONTRACT_1_1, at_least


class RefusalCode(str, Enum):
    """Why a package returned no product for an object and head."""

    MISSING_ZERO_POINT = "missing_zero_point"
    """A point the package needs has no flux zero point."""

    UNKNOWN_BAND = "unknown_band"
    """No point is in a survey and band the package accepts."""

    NO_USABLE_OBSERVATIONS = "no_usable_observations"
    """Points are present but none can condition the model."""

    INCOMPATIBLE_CHECKPOINT = "incompatible_checkpoint"
    """The model the package carries cannot serve this request, for a reason
    other than a requested input: an unknown head, or an object outside the
    model's validated range that the package will not serve."""

    UNSUPPORTED_REQUEST = "unsupported_request"
    """A requested input is one the package cannot serve, such as a band
    outside the head's producible pairs or times past its validated span.
    Added in contract 1.1."""


class CaveatCode(str, Enum):
    """Why a product should be read with care. The product is still returned."""

    SPARSE_LIGHT_CURVE = "sparse_light_curve"
    """Fewer usable observations than the model was trained on. Detail:
    ``n_observations`` and ``min_points``."""

    UNTRAINED_BAND = "untrained_band"
    """An observed or requested band carried no training data. Detail:
    ``bands``, a list of ``[survey, band]`` pairs."""

    EVAL_SPAN_BEYOND_TRAINING = "eval_span_beyond_training"
    """The requested times reach past the spans the model was trained on.
    Detail: ``eval_span_days``."""

    EXCLUDED_POINTS = "excluded_points"
    """Points from survey and band pairs the package does not accept were
    left out. Detail: ``pairs``, a list of ``[survey, band]`` pairs, and
    ``n_points``."""

    TRUNCATED_LIGHT_CURVE = "truncated_light_curve"
    """The product was computed from fewer points than the object has,
    because it had more than the head's validated maximum. Detail:
    ``n_observations`` and ``max_points``. Added in contract 1.1."""


_ADDED_IN_1_1 = frozenset(
    {
        RefusalCode.UNSUPPORTED_REQUEST.value,
        CaveatCode.TRUNCATED_LIGHT_CURVE.value,
    }
)

_REFUSAL_INTRODUCED = {
    c.value: CONTRACT_1_1 if c.value in _ADDED_IN_1_1 else CONTRACT_1_0
    for c in RefusalCode
}
_CAVEAT_INTRODUCED = {
    c.value: CONTRACT_1_1 if c.value in _ADDED_IN_1_1 else CONTRACT_1_0
    for c in CaveatCode
}

_REFUSAL_VALUES = frozenset(_REFUSAL_INTRODUCED)
_CAVEAT_VALUES = frozenset(_CAVEAT_INTRODUCED)


def is_known_refusal(code: str) -> bool:
    """Whether ``code`` is in the refusal vocabulary.

    Args:
        code: A refusal code as a string.

    Returns:
        ``True`` when the code is a ``RefusalCode`` value.
    """
    return code in _REFUSAL_VALUES


def is_known_caveat(code: str) -> bool:
    """Whether ``code`` is in the caveat vocabulary.

    Args:
        code: A caveat code as a string.

    Returns:
        ``True`` when the code is a ``CaveatCode`` value.
    """
    return code in _CAVEAT_VALUES


def refusal_known_at(code: str, version: str) -> bool:
    """Whether ``code`` is a refusal code in contract ``version``.

    Args:
        code: A refusal code as a string.
        version: The contract version a package declares.

    Returns:
        ``True`` when the code was introduced in ``version`` or earlier.
    """
    introduced = _REFUSAL_INTRODUCED.get(code)
    return introduced is not None and at_least(version, introduced)


def caveat_known_at(code: str, version: str) -> bool:
    """Whether ``code`` is a caveat code in contract ``version``.

    Args:
        code: A caveat code as a string.
        version: The contract version a package declares.

    Returns:
        ``True`` when the code was introduced in ``version`` or earlier.
    """
    introduced = _CAVEAT_INTRODUCED.get(code)
    return introduced is not None and at_least(version, introduced)
