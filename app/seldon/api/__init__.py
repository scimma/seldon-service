"""The read-only JSON API, served under ``/api/v0/``.

The API is unstable: its paths carry ``v0`` and every response, errors
included, carries ``"api_status": "unstable"``. Views are thin adapters
over ``seldon.read``, so the ``alert_report`` command and the API report
the same numbers. Every request runs under ``guard.api_endpoint``: GET only,
a read-only transaction, and a per-request time budget.

Rubin identifiers (``diaObjectId``, ``diaSourceId``) are 64-bit integers,
larger than a JavaScript number holds exactly, so responses give them as
decimal strings.
"""
