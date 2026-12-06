"""FastAPI application entry point for Curio.

Run with:  uvicorn app.main:app --reload
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from os import PathLike

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app import __version__
from app.config import STATIC_DIR, get_settings
from app.core.errors import register_exception_handlers
from app.core.profiling import ProfilingMiddleware, instrument_engine
from app.database import engine, init_db
from app.routers import (
    auth,
    collections,
    dashboard,
    export,
    items,
    metadata,
    pages,
    profile,
    recommendations,
    sharing,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")

ROUTERS = [
    pages.router,
    auth.router,
    profile.router,
    profile.api_router,
    dashboard.router,
    dashboard.api_router,
    items.router,
    items.api_router,
    collections.router,
    collections.api_router,
    metadata.router,
    recommendations.router,
    recommendations.api_router,
    sharing.router,
    export.router,
]


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create missing tables and apply schema upgrades on start-up (safe to run repeatedly)."""
    init_db()
    yield


class CachedStaticFiles(StaticFiles):
    """Static files; fingerprinted URLs (``?v=…`` from ``static_url``) are cached for a year."""

    def file_response(
        self, full_path: PathLike, stat_result: os.stat_result, scope: Scope, status_code: int = 200
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if b"v=" in scope.get("query_string", b""):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


class CompressStaticFiles:
    """Gzip CSS and JavaScript (curio.css shrinks from ~110 KB to ~20 KB).

    Pages are deliberately not compressed: they contain the CSRF token, and
    compressing secrets next to text a visitor can influence enables BREACH-style
    attacks. Static files contain no secrets.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/static/"):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def create_app() -> FastAPI:
    """Application factory: configures middleware, static files, routes and error handlers."""
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        description=settings.tagline,
        version=__version__,
        debug=settings.debug,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    @application.middleware("http")
    async def add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    # Wraps everything below: the session is available to all routes.
    application.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="curio_session",
        max_age=settings.session_max_age,
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    application.add_middleware(CompressStaticFiles)
    # Outermost, so its timings include every other layer.
    application.add_middleware(
        ProfilingMiddleware, enabled=settings.profile, slow_request_ms=settings.slow_request_ms
    )
    instrument_engine(engine, slow_query_ms=settings.slow_query_ms)

    application.mount("/static", CachedStaticFiles(directory=STATIC_DIR), name="static")

    for router in ROUTERS:
        application.include_router(router)

    register_exception_handlers(application)

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        """Lightweight liveness check."""
        return {"status": "ok", "app": settings.app_name, "version": __version__}

    return application


app = create_app()
