"""Say which model a result came from, on what input, and how far to trust it.

The members follow the SCiMMA Agent Response Contract
(https://github.com/scimma/agent-response-contract), sections 7 and 8.
"""

from collections.abc import Iterable
from typing import Any

#: The mark beside every class probability and broker score. No model here has
#: a published calibration measurement for this kind of input.
UNCALIBRATED = "uncalibrated"


def model_label(package_name: str, package_version: str) -> dict[str, str]:
    """Name the model behind a result.

    Args:
        package_name: The deployment's package name.
        package_version: Its version.

    Returns:
        The contract's ``model`` member.
    """
    return {"name": package_name, "version": package_version}


def alert_input(
    dia_source_id: int | None = None, brokers: Iterable[str] = ()
) -> dict[str, Any]:
    """Say that a model's input arrived on the brokers' alert streams.

    Args:
        dia_source_id: The detection whose alert the model was run on;
            ``None`` for a result drawn from many.
        brokers: The brokers that delivered that alert.

    Returns:
        The contract's ``input`` member.
    """
    found: dict[str, Any] = {"source": "alert_stream"}
    if dia_source_id is not None:
        found["detection_id"] = dia_source_id
    brokers = sorted(brokers)
    if brokers:
        found["brokers"] = brokers
    return found
