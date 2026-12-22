"""Run Curio with uvicorn app.main:app from the project root."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from os import PathLike
from urllib.parse import quote

from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import event
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import auth, collections, dashboard, library, metadata, recommendations
from app.config import APP_NAME, get_settings, STATIC_DIR, TAGLINE, VERSION
from app.database import engine, init_db
from app.utils import CurioError, LoginRequired, redirect, render


# HTTPX logs full URLs, including TMDB v3 keys, at INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
errors_logger = logging.getLogger("curio.errors")
profiling_logger = logging.getLogger("curio.perf")
settings = get_settings()


# Static files
class CachedStaticFiles(StaticFiles):
    """Cache fingerprinted files for one year."""

    def file_response(
        self, full_path: PathLike, stat_result: os.stat_result, scope: Scope, status_code: int = 200
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if b"v=" in scope.get("query_string", b""):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


class CompressStaticFiles:
    """Compress static files only to avoid exposing CSRF tokens through compression."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/static/"):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


# Request and SQL timing
@dataclass
class RequestStats:
    queries: int = 0
    db_seconds: float = 0.0


_request_stats: ContextVar[RequestStats | None] = ContextVar("curio_request_stats", default=None)


@event.listens_for(engine, "before_cursor_execute")
def _start_query_timer(conn, _cursor, _statement, _parameters, _context, _executemany) -> None:
    conn.info.setdefault("curio_query_start", []).append(time.perf_counter())


@event.listens_for(engine, "after_cursor_execute")
def _record_query(conn, _cursor, statement, _parameters, _context, _executemany) -> None:
    starts = conn.info.get("curio_query_start")
    if not starts:
        return
    elapsed = time.perf_counter() - starts.pop()
    stats = _request_stats.get()
    if stats is not None:
        stats.queries += 1
        stats.db_seconds += elapsed
    if elapsed * 1000 >= settings.slow_query_ms:
        profiling_logger.warning("Slow query (%.0f ms): %s", elapsed * 1000, " ".join(statement.split())[:300])


class ProfilingMiddleware:
    """Log slow requests, or every request when profiling is enabled."""

    def __init__(self, app: ASGIApp, *, enabled: bool, slow_request_ms: float) -> None:
        self.app = app
        self.enabled = enabled
        self.slow_request_ms = slow_request_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/static/"):
            await self.app(scope, receive, send)
            return

        stats = RequestStats()
        token = _request_stats.set(stats)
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
            _request_stats.reset(token)
            total_ms = (time.perf_counter() - started) * 1000
            slow = total_ms >= self.slow_request_ms
            if self.enabled or slow:
                profiling_logger.log(
                    logging.WARNING if slow else logging.INFO,
                    "%s %s -> %s in %.1f ms (%d queries, %.1f ms in the database)%s",
                    scope["method"], scope["path"], status, total_ms, stats.queries, stats.db_seconds * 1000,
                    "  [slow request]" if slow else "",
                )


# Application
@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create missing tables and apply schema upgrades."""
    try:
        init_db()
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title=APP_NAME,
    description=TAGLINE,
    version=VERSION,
    debug=settings.debug,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


# Each middleware wraps the ones added before it.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="curio_session",
    max_age=settings.session_max_age,
    same_site="lax",
    https_only=settings.secure_cookies,
)
app.add_middleware(CompressStaticFiles)
app.add_middleware(ProfilingMiddleware, enabled=settings.profile, slow_request_ms=settings.slow_request_ms)

app.mount("/static", CachedStaticFiles(directory=STATIC_DIR), name="static")
for module in (auth, dashboard, library, collections, recommendations):
    app.include_router(module.router)
    app.include_router(module.api_router)
app.include_router(metadata.api_router)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Lightweight liveness check."""
    return {"status": "ok", "app": APP_NAME, "version": VERSION}


# Error pages
ERROR_TITLES = {
    400: "Bad request",
    401: "Please log in",
    403: "Access denied",
    404: "Page not found",
    405: "Method not allowed",
    409: "Already exists",
    422: "Invalid input",
    500: "Unexpected error",
    502: "External service unavailable",
    503: "Service unavailable",
}
NOT_FOUND_MESSAGE = "We couldn't find the page you were looking for."


def _wants_json(request: Request) -> bool:
    if request.url.path.startswith("/api/"):
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def _error_response(request: Request, status_code: int, message: str) -> Response:
    if _wants_json(request):
        return JSONResponse({"detail": message}, status_code=status_code)
    context = {
        "status_code": status_code,
        "error_title": ERROR_TITLES.get(status_code, "Error"),
        "error_message": message,
    }
    try:
        return render(request, "errors/error.html", context, status_code=status_code)
    except Exception:  # pragma: no cover - last-resort fallback
        errors_logger.exception("Failed to render error page")
        return Response(f"{status_code} - {message}", status_code=status_code, media_type="text/plain")


@app.exception_handler(LoginRequired)
async def handle_login_required(request: Request, exc: LoginRequired) -> Response:
    if _wants_json(request):
        return JSONResponse({"detail": "Authentication required."}, status_code=401)
    return redirect(f"/login?next={quote(exc.next_url, safe='/')}")


@app.exception_handler(CurioError)
async def handle_curio_error(request: Request, exc: CurioError) -> Response:
    return _error_response(request, exc.status_code, exc.message)


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(request: Request, exc: StarletteHTTPException) -> Response:
    message = NOT_FOUND_MESSAGE if exc.detail == "Not Found" else str(exc.detail)
    return _error_response(request, exc.status_code, message)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
    if _wants_json(request):
        return JSONResponse({"detail": jsonable_encoder(exc.errors())}, status_code=422)
    # Invalid path IDs return 404.
    if any(error["loc"][0] == "path" for error in exc.errors()):
        return _error_response(request, 404, NOT_FOUND_MESSAGE)
    return _error_response(
        request, 400, "Some of the information sent was invalid. Please check the form and try again."
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> Response:
    errors_logger.exception("Unhandled error while processing %s %s", request.method, request.url.path)
    return _error_response(request, 500, "An unexpected error occurred. Please try again in a moment.")
