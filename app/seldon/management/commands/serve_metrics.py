"""Serve the service's health gauges for Prometheus to scrape.

It runs as its own process beside the web server, on a port the ingress never
routes, so the gauges reach the cluster's Prometheus without being public.
Each scrape reads the database afresh; see ``seldon.metrics``.
"""

import logging
import os
import signal
import threading
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from prometheus_client import start_http_server
from prometheus_client.registry import CollectorRegistry

from seldon.metrics import SeldonCollector

logger = logging.getLogger("seldon.metrics")

#: The port served when neither ``--port`` nor ``SELDON_METRICS_PORT`` is given.
DEFAULT_PORT = 9110


class Command(BaseCommand):
    """Serve ``/metrics`` until stopped."""

    help = "Serve the service's health gauges for Prometheus on a private port."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the port option.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument(
            "--port",
            type=int,
            default=int(os.environ.get("SELDON_METRICS_PORT", DEFAULT_PORT)),
            help="Port to listen on (default: SELDON_METRICS_PORT or 9110).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Start the HTTP server and wait for SIGTERM or SIGINT.

        Args:
            *args: Unused.
            **options: The parsed options.
        """
        registry = CollectorRegistry()
        registry.register(SeldonCollector())
        server, thread = start_http_server(options["port"], registry=registry)
        logger.info("Serving metrics on port %d", options["port"])
        stopping = threading.Event()
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, lambda *_: stopping.set())
        stopping.wait()
        server.shutdown()
        thread.join()
