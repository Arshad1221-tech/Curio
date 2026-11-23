"""Facade over the external metadata clients.

Chooses the right provider for each media type and converts client errors
into user-facing domain errors.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from functools import lru_cache
from typing import TypeVar

from app.clients import GoogleBooksClient, ITunesClient, MetadataClientError, MetadataNotConfiguredError, TMDBClient
from app.config import get_settings
from app.core.errors import CurioError, ExternalServiceError, ServiceNotConfiguredError
from app.schemas.metadata import MetadataResult, MetadataSourceStatus

logger = logging.getLogger("curio.metadata")

SOURCE_FOR_TYPE: dict[str, str] = {
    "book": "google_books",
    "movie": "tmdb",
    "tv": "tmdb",
    "song": "itunes",
    "album": "itunes",
}
# Identifier formats accepted per provider (checked before an id is placed in a URL).
_ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "tmdb": re.compile(r"^\d{1,12}$"),
    "itunes": re.compile(r"^\d{1,15}$"),
    "google_books": re.compile(r"^[A-Za-z0-9_-]{4,40}$"),
}
# Raised when a provider answers with data in an unexpected shape.
_PROVIDER_DATA_ERRORS = (KeyError, IndexError, TypeError, AttributeError, ValueError)

T = TypeVar("T")


@lru_cache(maxsize=1)
def tmdb_client() -> TMDBClient:
    return TMDBClient(get_settings())


@lru_cache(maxsize=1)
def google_books_client() -> GoogleBooksClient:
    return GoogleBooksClient(get_settings())


@lru_cache(maxsize=1)
def itunes_client() -> ITunesClient:
    return ITunesClient(get_settings())


def source_statuses() -> list[MetadataSourceStatus]:
    settings = get_settings()
    return [
        MetadataSourceStatus(
            key="tmdb", name="TMDB", media_types=["movie", "tv"], enabled=settings.tmdb_enabled, requires_key=True,
            note="Configured" if settings.tmdb_enabled else "Add TMDB_READ_ACCESS_TOKEN or TMDB_API_KEY to .env",
        ),
        MetadataSourceStatus(
            key="google_books", name="Google Books", media_types=["book"], enabled=True, requires_key=False,
            note="Using your API key" if settings.google_books_api_key else "Works without a key (shared quota)",
        ),
        MetadataSourceStatus(
            key="itunes", name="iTunes Search", media_types=["song", "album"], enabled=True, requires_key=False,
            note="No key required",
        ),
    ]


def lookup_availability() -> dict[str, bool]:
    """Which media types can currently be looked up online."""
    enabled = {status.key: status.enabled for status in source_statuses()}
    return {media_type: enabled[source] for media_type, source in SOURCE_FOR_TYPE.items()}


def _call(source: str, func: Callable[[], T]) -> T:
    """Run a client call and convert every failure into a user-facing domain error."""
    try:
        return func()
    except MetadataNotConfiguredError as exc:
        raise ServiceNotConfiguredError(str(exc)) from exc
    except MetadataClientError as exc:
        raise ExternalServiceError(str(exc)) from exc
    except _PROVIDER_DATA_ERRORS as exc:
        logger.warning("Unexpected data from %s: %r", source, exc)
        raise ExternalServiceError("The service returned data Curio couldn't read. Please try again later.") from exc


def search(media_type: str, query: str, limit: int = 10) -> list[MetadataResult]:
    query = " ".join(query.split())[:120]
    if len(query) < 2:
        raise CurioError("Type at least two characters to search.")
    if media_type == "book":
        return _call("google_books", lambda: google_books_client().search(query, limit=limit))
    if media_type in ("movie", "tv"):
        return _call("tmdb", lambda: tmdb_client().search(query, kind=media_type, limit=limit))  # type: ignore[arg-type]
    if media_type in ("song", "album"):
        return _call("itunes", lambda: itunes_client().search(query, entity=media_type, limit=limit))  # type: ignore[arg-type]
    raise CurioError("Online lookup isn't available for this type — please enter the details yourself.")


def details(media_type: str, source: str, external_id: str) -> MetadataResult:
    if SOURCE_FOR_TYPE.get(media_type) != source:
        raise CurioError("That source doesn't provide this type of item.")
    if not _ID_PATTERNS[source].fullmatch(external_id or ""):
        raise CurioError("Invalid item identifier.")
    if source == "google_books":
        return _call(source, lambda: google_books_client().details(external_id))
    if source == "tmdb":
        return _call(source, lambda: tmdb_client().details(media_type, external_id))  # type: ignore[arg-type]
    return _call(source, lambda: itunes_client().details(external_id, entity=media_type))  # type: ignore[arg-type]


def discover(media_type: str, genre: str, limit: int = 10) -> list[MetadataResult]:
    """Genre-based candidates from the online catalogue (raises ``CurioError`` on failure)."""
    if media_type == "book":
        return _call("google_books", lambda: google_books_client().discover(genre, limit=limit))
    if media_type in ("movie", "tv"):
        client = tmdb_client()
        if not client.enabled:
            return []
        return _call("tmdb", lambda: client.discover(media_type, genre, limit=limit))  # type: ignore[arg-type]
    if media_type in ("song", "album"):
        return _call("itunes", lambda: itunes_client().discover(genre, entity=media_type, limit=limit))  # type: ignore[arg-type]
    return []
