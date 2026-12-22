"""Settings from the environment and constants shared across the app."""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
ASSETS_DIR = BASE_DIR / "assets"
TEMPLATES_DIR = BASE_DIR / "frontend" / "templates"
STATIC_DIR = BASE_DIR / "frontend" / "static"

APP_NAME = "Curio"
TAGLINE = "Collect what you love. Discover what’s next."
VERSION = "1.0.0"
USER_AGENT = "Curio/1.0 (personal collections web app)"  # sent to metadata and cover providers

# Media types, statuses and limits
MEDIA_TYPES: dict[str, dict[str, str]] = {
    "book": {"label": "Book", "plural": "Books", "icon": "bi-book", "creator": "Author"},
    "movie": {"label": "Movie", "plural": "Movies", "icon": "bi-film", "creator": "Director"},
    "tv": {"label": "TV Show", "plural": "TV Shows", "icon": "bi-tv", "creator": "Creator"},
    "song": {"label": "Song", "plural": "Songs", "icon": "bi-music-note-beamed", "creator": "Artist"},
    "album": {"label": "Album", "plural": "Albums", "icon": "bi-vinyl", "creator": "Artist"},
    "other": {"label": "Other", "plural": "Other interests", "icon": "bi-stars", "creator": "Creator"},
}
# Music uses square artwork; everything else uses portrait covers.
SQUARE_ARTWORK_TYPES = frozenset({"song", "album"})

STATUSES: dict[str, str] = {"wishlist": "Wishlist", "in_progress": "In progress", "completed": "Completed"}
DEFAULT_STATUS = "completed"

# The online provider for each media type ("other" has none).
SOURCE_FOR_TYPE: dict[str, str] = {
    "book": "google_books", "movie": "tmdb", "tv": "tmdb", "song": "itunes", "album": "itunes",
}
EXTERNAL_SOURCES: dict[str, str] = {
    "manual": "Added manually",
    "tmdb": "TMDB",
    "google_books": "Google Books",
    "itunes": "iTunes",
    "catalogue": "Curio catalogue",
    "community": "Curio community",
}

SORT_OPTIONS: dict[str, str] = {
    "recent": "Recently added", "title": "Title (A–Z)", "rating": "Highest rated", "year": "Newest release",
}

ITEMS_PER_PAGE = 24
MAX_TAGS_PER_ITEM = 20
MAX_GENRES_PER_ITEM = 12
MAX_KEYWORDS_PER_ITEM = 20
MAX_LABEL_LENGTH = 40  # longest single tag, genre or keyword
TRUTHY = frozenset({"1", "true", "yes", "on"})


def media_meta(media_type: str | None) -> dict[str, str]:
    return MEDIA_TYPES.get(media_type or "other", MEDIA_TYPES["other"])


# Settings
load_dotenv(BASE_DIR / ".env")
logger = logging.getLogger("curio")


def _env_str(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _env_bool(name: str, default: bool) -> bool:
    value = _env_str(name)
    return value.lower() in TRUTHY if value else default


def _env_number(name: str, default: int | float) -> int | float:
    """Read a number of the same type as the default."""
    try:
        return type(default)(_env_str(name) or default)
    except ValueError:
        logger.warning("Invalid number for %s; using default %s", name, default)
        return default


@dataclass(frozen=True)
class Settings:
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
    auto_covers: bool
    pdf_covers: bool
    profile: bool
    slow_request_ms: int
    slow_query_ms: int

    @property
    def tmdb_enabled(self) -> bool:
        return bool(self.tmdb_api_key or self.tmdb_read_access_token)


@lru_cache
def get_settings() -> Settings:
    """Validate and cache environment settings."""
    production = _env_str("CURIO_ENV", "development").lower() == "production"

    secret = _env_str("CURIO_SECRET_KEY")
    if secret.lower() in {"", "change-me", "changeme", "secret"}:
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
        database_url=_env_str("CURIO_DATABASE_URL", f"sqlite:///{(DATA_DIR / 'curio.db').as_posix()}"),
        session_max_age=_env_number("CURIO_SESSION_MAX_AGE", 60 * 60 * 24 * 14),
        secure_cookies=_env_bool("CURIO_SECURE_COOKIES", production),
        http_timeout=_env_number("CURIO_HTTP_TIMEOUT", 8.0),
        tmdb_api_key=_env_str("TMDB_API_KEY"),
        tmdb_read_access_token=_env_str("TMDB_READ_ACCESS_TOKEN"),
        google_books_api_key=_env_str("GOOGLE_BOOKS_API_KEY"),
        itunes_country=_env_str("ITUNES_COUNTRY", "GB").upper()[:2],
        auto_covers=_env_bool("CURIO_AUTO_COVERS", True),
        pdf_covers=_env_bool("CURIO_PDF_COVERS", True),
        profile=_env_bool("CURIO_PROFILE", False),
        slow_request_ms=_env_number("CURIO_SLOW_REQUEST_MS", 1000),
        slow_query_ms=_env_number("CURIO_SLOW_QUERY_MS", 300),
    )


def metadata_sources() -> list[dict]:
    """Which online providers are configured (profile page and API)."""
    settings = get_settings()
    return [
        {
            "key": "tmdb", "name": "TMDB", "media_types": ["movie", "tv"],
            "enabled": settings.tmdb_enabled, "requires_key": True,
            "note": "Configured" if settings.tmdb_enabled else "Add TMDB_READ_ACCESS_TOKEN or TMDB_API_KEY to .env",
        },
        {
            "key": "google_books", "name": "Google Books", "media_types": ["book"],
            "enabled": True, "requires_key": False,
            "note": "Using your API key" if settings.google_books_api_key else "Works without a key (shared quota)",
        },
        {
            "key": "itunes", "name": "iTunes Search", "media_types": ["song", "album"],
            "enabled": True, "requires_key": False, "note": "No key required",
        },
    ]


def unavailable_lookup_types() -> list[str]:
    """Media types whose online provider still needs credentials."""
    return [t for source in metadata_sources() if not source["enabled"] for t in source["media_types"]]
