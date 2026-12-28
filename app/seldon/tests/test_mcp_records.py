"""Tests for the records of tool calls.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import timedelta
from io import StringIO
from typing import Any
from unittest import mock

from django.core.management import call_command
from django.db import DatabaseError, connection
from django.forms.models import model_to_dict
from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.utils import timezone

from seldon.api.errors import ApiError
from seldon.config.api import ApiSettings
from seldon.mcp.records import ARGUMENT_MAX_CHARACTERS, delete_old_calls
from seldon.models import ToolCall
from seldon.tests.test_mcp_protocol import rpc


class RecordTests(TestCase):
    """What a call leaves behind."""

    def call(self, name: str, **arguments: Any) -> HttpResponse:
        """Call a tool with headers that say who calls.

        Args:
            name: The tool.
            **arguments: Its arguments.

        Returns:
            The response.
        """
        return rpc(
            self.client,
            "tools/call",
            {"name": name, "arguments": arguments},
            User_Agent="secret-agent",
            X_Forwarded_For="203.0.113.9",
            Mcp_Session_Id="secret-session",
        )

    def test_each_outcome_leaves_one_row(self) -> None:
        """An answer, a bad argument and a busy service are told apart."""
        self.call("get_object_forecasts", dia_object_ids=["1", "2"])
        self.call("find_top_objects_for_class", limit=99, **{"class": "SNIa"})
        busy = ApiError("busy", "Busy.", retry_after=5)
        with mock.patch("seldon.api.guard._take_heavy_slot", side_effect=busy):
            self.call("summarize_model_performance")

        rows = ToolCall.objects.order_by("pk")
        self.assertEqual(
            [(r.tool, r.outcome, r.results) for r in rows],
            [
                ("get_object_forecasts", "ok", 2),
                ("find_top_objects_for_class", "invalid_parameter", None),
                ("summarize_model_performance", "busy", None),
            ],
        )
        self.assertEqual(rows[0].arguments, {"dia_object_ids": ["1", "2"]})
        self.assertGreater(rows[0].seconds, 0)

    def test_nothing_says_who_called(self) -> None:
        """No header, address or session value is in the row."""
        self.call("describe_seldon")

        stored = str(model_to_dict(ToolCall.objects.get()))
        for private in ("secret", "203.0.113.9", "127.0.0.1"):
            self.assertNotIn(private, stored)

    def test_undeclared_argument_is_recorded_by_name_only(self) -> None:
        """Its value could be anything, so it is not kept."""
        self.call("describe_seldon", email="someone@example.org")

        row = ToolCall.objects.get()
        self.assertEqual((row.arguments, row.undeclared), ({}, ["email"]))

    def test_long_or_unstorable_values_are_cut(self) -> None:
        """A long value is cut, and characters Postgres refuses are
        replaced, so that the call is still recorded."""
        self.call("get_object_forecasts", dia_object_ids=["9" * 5000])
        self.call("find_top_objects_for_class", **{"class": "a\0b\ud800", "x\0": 1})

        long, odd = ToolCall.objects.order_by("pk")
        self.assertEqual(len(long.arguments["dia_object_ids"]), ARGUMENT_MAX_CHARACTERS)
        self.assertEqual(odd.undeclared, ["x?"])
        self.assertIn("b?", odd.arguments["class"])

    def test_numbers_that_are_not_json_are_kept_as_text(self) -> None:
        """NaN and an endless number, which Python reads but Postgres
        refuses, do not lose the record."""
        self.call("find_top_objects_for_class", limit=float("nan"))
        self.call("find_top_objects_for_class", limit=float("inf"))

        self.assertEqual(
            [r.arguments for r in ToolCall.objects.order_by("pk")],
            [{"limit": "NaN"}, {"limit": "Infinity"}],
        )

    def test_a_blocked_record_gives_up(self) -> None:
        """An insert that waits is ended by its own time limit, and the
        answer is given."""

        def wait(**fields: Any) -> None:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(5)")

        with (
            mock.patch("seldon.mcp.records.RECORD_SECONDS", 0.05),
            mock.patch.object(ToolCall.objects, "create", side_effect=wait),
            self.assertLogs("seldon.mcp", "ERROR") as logs,
        ):
            response = self.call("describe_seldon")

        self.assertIs(response.json()["result"]["isError"], False)
        self.assertIn("statement timeout", logs.output[0])

    def test_failed_record_does_not_fail_the_call(self) -> None:
        """The answer is given and the failure logged."""
        with (
            mock.patch.object(
                ToolCall.objects, "create", side_effect=DatabaseError("full")
            ),
            self.assertLogs("seldon.mcp", "ERROR"),
        ):
            response = self.call("describe_seldon")

        self.assertIs(response.json()["result"]["isError"], False)
        self.assertFalse(ToolCall.objects.exists())

    def test_recording_can_be_turned_off(self) -> None:
        """The call is answered and leaves no row."""
        with override_settings(API_LIMITS=ApiSettings(tool_call_recording=False)):
            response = self.call("describe_seldon")

        self.assertIs(response.json()["result"]["isError"], False)
        self.assertFalse(ToolCall.objects.exists())


class KeptCallTests(TestCase):
    """Rows of different ages."""

    def store(self, age: timedelta, **fields: Any) -> ToolCall:
        """Store a call.

        Args:
            age: How long ago it was made, from the real time.
            **fields: Its other fields.

        Returns:
            The row.
        """
        return ToolCall.objects.create(
            called_at=timezone.now() - age,
            **{
                "tool": "describe_seldon",
                "outcome": "ok",
                "seconds": 0.5,
                **fields,
            },
        )

    def test_rows_past_the_retention_are_deleted(self) -> None:
        """With 40 days kept, a row of 41 goes and one of 39 stays."""
        self.store(timedelta(days=41))
        kept = self.store(timedelta(days=39))
        with override_settings(API_LIMITS=ApiSettings(tool_call_retention_days=40)):
            self.assertEqual(delete_old_calls(timezone.now()), 1)

        self.assertEqual(ToolCall.objects.get(), kept)

    def test_command_counts_and_lists(self) -> None:
        """Calls of the period are counted by tool and outcome, and the
        newest are listed with their arguments, control characters
        escaped."""
        self.store(timedelta(days=40))
        self.store(timedelta(days=2), outcome="busy")
        self.store(
            timedelta(days=1),
            tool="find_top_objects_for_class",
            arguments={"class": "SNIIn\x9b2J"},
            results=20,
        )
        out = StringIO()
        call_command("tool_calls", "--recent", "1", stdout=out)

        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "2 calls in the last 30 days")
        self.assertRegex(lines[1], r"describe_seldon +busy +1 ")
        self.assertEqual(len(lines), 4)
        self.assertIn('results=20 0.50 s {"class":"SNIIn\\u009b2J"}', lines[3])
