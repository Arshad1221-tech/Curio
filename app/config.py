"""Application configuration.

All settings are read from environment variables (optionally loaded from a
local ``.env`` file). Secrets such as API keys are never hard-coded.
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = BASE_DIR / "app"
DATA_DIR = BASE_DIR / "data"
# The interface (Jinja2 templates, CSS, JavaScript, images) lives outside the Python package.
FRONTEND_DIR = BASE_DIR / "frontend"
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"

APP_NAME = "Curio"
TAGLINE = "Collect what you love. Discover what’s next."

load_dotenv(BASE_DIR / ".env")

logger = logging.getLogger("curio")

_PLACEHOLDER_SECRETS = {"", "change-me", "changeme", "secret"}


def _env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        logger.warning("Invalid integer for %s; using default %s", name, default)
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        logger.warning("Invalid number for %s; using default %s", name, default)
        return default


def _default_database_url() -> str:
    return f"sqlite:///{(DATA_DIR / 'curio.db').as_posix()}"


@dataclass(frozen=True)
class Settings:
    """Typed, immutable view of the runtime configuration."""

    debug: bool
    secret_key: str
    database_url: str
    session_max_age: int
    secure_cookies: bool
    http_timeout: float
    tmdb_api_key: str
    tmdb_read_access_token: str
    google_books_api_key: str
    itunes_country: str
    auto_covers: bool = True
    pdf_covers: bool = True
    # Development profiling (see app/core/profiling.py).
    profile: bool = False
    slow_request_ms: int = 1000
    slow_query_ms: int = 300
    app_name: str = APP_NAME
    tagline: str = TAGLINE

    @property
    def tmdb_enabled(self) -> bool:
        return bool(self.tmdb_api_key or self.tmdb_read_access_token)


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings.

    ``CURIO_ENV=production`` hardens the defaults: a real ``CURIO_SECRET_KEY`` is
    required, cookies are marked Secure unless explicitly disabled, and debug
    mode (which shows tracebacks) is never enabled.
    """
    production = _env_str("CURIO_ENV", "development").lower() == "production"

    secret = _env_str("CURIO_SECRET_KEY")
    if secret.lower() in _PLACEHOLDER_SECRETS:
        if production:
            raise RuntimeError("CURIO_SECRET_KEY must be set to a long random value when CURIO_ENV=production.")
        secret = secrets.token_urlsafe(48)
        logger.warning(
            "CURIO_SECRET_KEY is not set. A temporary key was generated; "
            "users will be logged out when the server restarts."
        )

    debug = _env_bool("CURIO_DEBUG", False)
    if debug and production:
        logger.warning("CURIO_DEBUG is ignored when CURIO_ENV=production.")
        debug = False

    return Settings(
        debug=debug,
        secret_key=secret,
        database_url=_env_str("CURIO_DATABASE_URL") or _default_database_url(),
        session_max_age=_env_int("CURIO_SESSION_MAX_AGE", 60 * 60 * 24 * 14),
        secure_cookies=_env_bool("CURIO_SECURE_COOKIES", production),
        http_timeout=_env_float("CURIO_HTTP_TIMEOUT", 8.0),
        tmdb_api_key=_env_str("TMDB_API_KEY"),
        tmdb_read_access_token=_env_str("TMDB_READ_ACCESS_TOKEN"),
        google_books_api_key=_env_str("GOOGLE_BOOKS_API_KEY"),
        itunes_country=(_env_str("ITUNES_COUNTRY", "US") or "US").upper()[:2],
        auto_covers=_env_bool("CURIO_AUTO_COVERS", True),
        pdf_covers=_env_bool("CURIO_PDF_COVERS", True),
        profile=_env_bool("CURIO_PROFILE", False),
        slow_request_ms=_env_int("CURIO_SLOW_REQUEST_MS", 1000),
        slow_query_ms=_env_int("CURIO_SLOW_QUERY_MS", 300),
    )
