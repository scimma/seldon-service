"""Shorten an answer so that it fits in a chat.

The tools give the REST API's facts. What they leave out is repetition (a
time as both MJD and UTC, a window given for every band) and, for a long
answer, whole entries. Entries left out are always reported in
``shortened``, with how many there are and a REST request for them.
"""

import json
from collections.abc import Callable
from typing import Any

from seldon.domain.contract.packets import LSST_SURVEY

#: Characters kept free for the ``shortened`` note added to a long answer.
NOTE_ROOM = 8_000


def to_text(value: Any) -> str:
    """Write a value as compact JSON.

    Args:
        value: The value.

    Returns:
        The text.
    """
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def shorten_forecasts(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leave repetition out of objects' forecast entries.

    Args:
        entries: The entries, as ``seldon.read.forecasts`` gives them.

    Returns:
        The same entries, with each flux forecast's window given once when
        its bands share it, and the times in UTC only.
    """
    return [
        (
            entry | {"flux_forecasts": [_flux(f) for f in entry["flux_forecasts"]]}
            if "flux_forecasts" in entry
            else entry
        )
        for entry in entries
    ]


def _flux(forecast: dict[str, Any]) -> dict[str, Any]:
    """Shorten one flux forecast.

    Args:
        forecast: The forecast's summary.

    Returns:
        The shorter summary.
    """
    ends = ("window_start_utc", "window_end_utc")
    windows = {tuple(band[end] for end in ends) for band in forecast["bands"]}
    shared = dict(zip(ends, windows.pop())) if len(windows) == 1 else {}
    bands = []
    for band in forecast["bands"]:
        kept = {k: v for k, v in band.items() if k not in shared}
        if kept["survey"] == LSST_SURVEY:
            del kept["survey"]
        if kept["edge"] is None:
            del kept["edge"]
        for name in ("peak", "edge"):
            if kept.get(name) is not None:
                kept[name] = {k: v for k, v in kept[name].items() if k != "mjd"}
        bands.append(kept)
    return forecast | shared | {"bands": bands}


def left_out(part: str, given: int, total: int, reason: str, rest: str) -> dict:
    """Say what an answer leaves out.

    Args:
        part: The member that is shorter than it could be.
        given: How many entries it has.
        total: How many there are.
        reason: Why, for the assistant to tell the user.
        rest: The REST request that returns more.

    Returns:
        The note.
    """
    return {
        "part": part,
        "given": given,
        "total": total,
        "message": reason,
        "rest": rest,
    }


def fit(
    answer: dict[str, Any],
    part: str,
    most: int,
    rest: Callable[[list[dict[str, Any]]], str],
    priority: Callable[[dict[str, Any]], int],
) -> dict[str, Any]:
    """Leave entries out of an answer until it is short enough.

    Args:
        answer: The answer, with its ``shortened`` list.
        part: The member whose entries may go.
        most: The most characters the answer may have as JSON.
        rest: Gives the REST request for the entries that went.
        priority: Ranks an entry; the highest go first.

    Returns:
        The answer, with a note of what went, or unchanged when it fits.
    """
    size = len(to_text(answer))
    if size <= most:
        return answer
    entries = answer[part]
    size += NOTE_ROOM
    gone: set[int] = set()
    for position in sorted(
        range(len(entries)), key=lambda i: (priority(entries[i]), i), reverse=True
    ):
        if size <= most:
            break
        gone.add(position)
        size -= len(to_text(entries[position])) + 1
    kept = [entry for i, entry in enumerate(entries) if i not in gone]
    note = left_out(
        part,
        len(kept),
        len(entries),
        "The answer would have been too long for a chat.",
        rest([entries[i] for i in sorted(gone)]),
    )
    return answer | {part: kept, "shortened": [*answer["shortened"], note]}
