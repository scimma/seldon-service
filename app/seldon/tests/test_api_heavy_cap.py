"""Tests for the cap on heavy requests that run at once.

The slots are locks of other database connections, so most tests here open
their own and commit for real. They need the compose ``db`` service; run them
with ``run/seldonctl slim_dev test``.
"""

from contextlib import closing
from typing import Any

from django.db import connection
from django.db.backends.base.base import BaseDatabaseWrapper
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.test import RequestFactory, TransactionTestCase, override_settings

from seldon.api.errors import ApiError
from seldon.api.guard import HEAVY_LOCK_CLASS, api_endpoint, run_guarded
from seldon.config.api import ApiSettings
from seldon.mcp.tools import TOOLS
from seldon.models import RubinObject


@api_endpoint(heavy=lambda request: True)
def heavy_view(request: HttpRequest) -> HttpResponse:
    """Answer as a heavy route does.

    Args:
        request: The request.

    Returns:
        A small body.
    """
    return JsonResponse({"done": True})


class HeavyCapTests(TransactionTestCase):
    """Two slots, held by other connections."""

    def hold(self, slot: int) -> BaseDatabaseWrapper:
        """Hold a slot from another connection, inside an open transaction.

        Args:
            slot: The slot's number.

        Returns:
            The connection; ending its transaction frees the slot.
        """
        other = connection.copy()
        self.addCleanup(other.close)
        other.set_autocommit(False)
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_xact_lock(%s, %s)", [HEAVY_LOCK_CLASS, slot]
            )
            self.assertTrue(cursor.fetchone()[0])
        return other

    def test_chat_tools_share_the_slots(self) -> None:
        """With both slots taken, the tools that read forecasts answer busy
        with the time to wait; the description still answers."""
        for slot in (0, 1):
            self.hold(slot)
        for name, arguments in (
            ("get_object_forecasts", {"dia_object_ids": ["1"]}),
            ("find_top_objects_for_class", {"class": "SNIa"}),
            ("summarize_model_performance", {}),
        ):
            with self.subTest(name):
                outcome = TOOLS[name].call(arguments)
                self.assertEqual(outcome.code, "busy")
                self.assertIs(outcome.body["retryable"], True)
                self.assertEqual(outcome.body["retry_after_seconds"], 5)
        self.assertIsNone(TOOLS["describe_seldon"].call({}).code)

    def ask(self) -> HttpResponse:
        """Send a heavy request.

        Returns:
            The response.
        """
        return heavy_view(RequestFactory().get("/heavy"))

    def test_all_slots_taken_refuses_heavy_requests_only(self) -> None:
        """With both slots held, a heavy request is told when to retry and
        an object's page data is still served."""
        RubinObject.objects.create(dia_object_id=1)
        self.hold(0)
        self.hold(1)

        refused = self.ask()
        ordinary = self.client.get("/api/v0/objects/1")

        self.assertEqual(refused.status_code, 503)
        self.assertEqual(refused["Retry-After"], "5")
        self.assertContains(refused, '"code": "busy"', status_code=503)
        self.assertContains(refused, '"retry_after_seconds": 5', status_code=503)
        self.assertEqual(ordinary.status_code, 200)

    def test_slot_is_free_again_when_its_holder_finishes(self) -> None:
        """Committing one holder's transaction lets the next request in."""
        self.hold(0)
        holder = self.hold(1)
        self.assertEqual(self.ask().status_code, 503)

        holder.commit()

        self.assertEqual(self.ask().status_code, 200)

    def test_slot_is_free_again_when_its_holder_dies(self) -> None:
        """Closing the connection without committing frees the slot too."""
        self.hold(0)
        holder = self.hold(1)

        holder.close()

        self.assertEqual(self.ask().status_code, 200)

    @override_settings(API_LIMITS=ApiSettings(heavy_request_limit=1))
    def test_limit_is_a_setting(self) -> None:
        """With a limit of 1, one holder is enough to refuse the next, and
        the message gives the limit."""
        self.hold(0)

        self.assertContains(self.ask(), "at once (1)", status_code=503)

    def test_failed_request_gives_its_slot_back(self) -> None:
        """After a heavy request raises, no connection holds a slot."""

        def fail() -> Any:
            raise ApiError("not_found", "No such thing.")

        with self.assertRaises(ApiError):
            run_guarded(fail, heavy=True)

        with closing(connection.cursor()) as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                "AND classid = %s AND objsubid = 2",
                [HEAVY_LOCK_CLASS],
            )
            self.assertEqual(cursor.fetchone()[0], 0)
