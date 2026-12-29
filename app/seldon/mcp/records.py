"""Keep a record of each tool call, without saying who made it.

The maintainer reads the records to learn which questions are asked and
where the tools fail (``manage.py tool_calls``). A call is recorded after it
was answered, in its own transaction and with a time limit of its own, so a
record that cannot be stored costs the caller at most that time.
"""

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from seldon.api.guard import set_statement_timeout
from seldon.mcp.projection import to_text
from seldon.mcp.tools import Outcome, Tool
from seldon.models import ToolCall

logger = logging.getLogger("seldon.mcp")

#: The outcome of a call that was answered.
OK = "ok"

#: The most characters of an argument's JSON that are kept.
ARGUMENT_MAX_CHARACTERS = 1_000

#: The most names of undeclared arguments kept, and characters of each.
UNDECLARED_MAX, UNDECLARED_MAX_CHARACTERS = 10, 50


#: The longest a record may take to store, in seconds. The caller waits for
#: it, and so does a worker the site's pages need.
RECORD_SECONDS = 1.0


def record_call(
    tool: Tool, arguments: dict[str, Any], outcome: Outcome, seconds: float
) -> None:
    """Store a call's record, unless recording is off.

    Args:
        tool: The tool.
        arguments: The arguments, as the client sent them.
        outcome: How it ended.
        seconds: How long it took.
    """
    if not settings.API_LIMITS.tool_call_recording:
        return
    try:
        declared = tool.properties()
        with transaction.atomic():
            set_statement_timeout(RECORD_SECONDS)
            ToolCall.objects.create(
                called_at=timezone.now(),
                tool=tool.name,
                arguments={
                    name: _kept(value)
                    for name, value in arguments.items()
                    if name in declared
                },
                undeclared=[
                    _storable(name[:UNDECLARED_MAX_CHARACTERS])
                    for name in sorted(set(arguments) - set(declared))[:UNDECLARED_MAX]
                ],
                results=outcome.results,
                outcome=outcome.code or OK,
                seconds=seconds,
            )
    except Exception:
        logger.exception("The record of a %s call could not be stored", tool.name)


def delete_old_calls(now: datetime) -> int:
    """Delete the records kept longer than the retention setting.

    Args:
        now: The current time.

    Returns:
        How many were deleted.
    """
    days = settings.API_LIMITS.tool_call_retention_days
    deleted, _ = ToolCall.objects.filter(
        called_at__lt=now - timedelta(days=days)
    ).delete()
    return deleted


def _kept(value: Any) -> Any:
    """Cut an argument's value to what is kept.

    Args:
        value: The value.

    Returns:
        The value, or the start of its JSON when that is too long or holds
        something Postgres cannot store.
    """
    text = to_text(value)
    try:
        json.dumps(value, allow_nan=False)
    except ValueError:
        return _storable(text[:ARGUMENT_MAX_CHARACTERS])
    storable = "\\u0000" not in text and _storable(text) == text
    if storable and len(text) <= ARGUMENT_MAX_CHARACTERS:
        return value
    return _storable(text[:ARGUMENT_MAX_CHARACTERS])


def _storable(text: str) -> str:
    """Replace the characters Postgres cannot store.

    Args:
        text: The text.

    Returns:
        The text without NUL characters and unpaired surrogates.
    """
    return text.replace("\0", "?").encode("utf-8", "replace").decode()
