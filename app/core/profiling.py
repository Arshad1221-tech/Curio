"""Lightweight request profiling: how long each request took and what the database did.

* Every request is timed and its SQL statements are counted. This is cheap: one
  context variable and two engine events.
* With ``CURIO_PROFILE=true`` every request is logged, for example
  ``GET /discover -> 200 in 41.2 ms (3 queries, 5.8 ms in the database)``, and the
  response carries a ``Server-Timing`` header, which browser developer tools show
  in the Network panel (select a request, then "Timing").
* Requests slower than ``CURIO_SLOW_REQUEST_MS`` (default 1000) and SQL statements
  slower than ``CURIO_SLOW_QUERY_MS`` (default 300) are always logged as
  warnings, so slow pages show up in the console without turning profiling on.
  Only the SQL text is logged, never the values sent with it.
"""

from __future__ import annotations

import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy import event
from sqlalchemy.engine import Engine
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("curio.perf")


@dataclass
class RequestStats:
    queries: int = 0
    db_seconds: float = 0.0


_current: ContextVar[RequestStats | None] = ContextVar("curio_request_stats", default=None)


def current_stats() -> RequestStats | None:
    """Statistics of the request being handled (``None`` outside a request)."""
    return _current.get()


_instrumented: set[int] = set()


def instrument_engine(engine: Engine, slow_query_ms: float) -> None:
    """Count and time every SQL statement; log the slow ones. Safe to call more than once."""
    if id(engine) in _instrumented:
        return
    _instrumented.add(id(engine))

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, _cursor, _statement, _parameters, _context, _executemany) -> None:
        conn.info.setdefault("curio_query_start", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        starts = conn.info.get("curio_query_start")
        if not starts:
            return
        elapsed = time.perf_counter() - starts.pop()
        stats = _current.get()
        if stats is not None:
            stats.queries += 1
            stats.db_seconds += elapsed
        if elapsed * 1000 >= slow_query_ms:
            logger.warning("Slow query (%.0f ms): %s", elapsed * 1000, " ".join(statement.split())[:300])


class ProfilingMiddleware:
    """Pure ASGI middleware that times each request (see the module docstring)."""

    def __init__(self, app: ASGIApp, *, enabled: bool, slow_request_ms: float) -> None:
        self.app = app
        self.enabled = enabled
        self.slow_request_ms = slow_request_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/static/"):
            await self.app(scope, receive, send)
            return

        stats = RequestStats()
        token = _current.set(stats)
        started = time.perf_counter()
        status = 0

        async def send_with_timing(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                if self.enabled:
                    app_ms = (time.perf_counter() - started) * 1000
                    MutableHeaders(scope=message).append(
                        "Server-Timing",
                        f'app;dur={app_ms:.1f}, db;dur={stats.db_seconds * 1000:.1f};desc="{stats.queries} queries"',
                    )
            await send(message)

        try:
            await self.app(scope, receive, send_with_timing)
        finally:
            _current.reset(token)
            total_ms = (time.perf_counter() - started) * 1000
            if self.enabled or total_ms >= self.slow_request_ms:
                level = logging.WARNING if total_ms >= self.slow_request_ms else logging.INFO
                logger.log(
                    level,
                    "%s %s -> %s in %.1f ms (%d queries, %.1f ms in the database)%s",
                    scope["method"], scope["path"], status, total_ms, stats.queries, stats.db_seconds * 1000,
                    "  [slow request]" if level == logging.WARNING else "",
                )
