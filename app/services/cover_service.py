"""Automatic cover art for items and recommendations that have no image.

Covers come from the same providers as the metadata lookup (Google Books,
TMDB, iTunes). A result is only accepted when its title matches, so a wrong
cover is less likely than a missing one. Lookups are cached in memory (misses
too), and covers found for library items are saved to the database, so each
title is looked up at most once.
"""

from __future__ import annotations

import re
from functools import lru_cache

from sqlalchemy.orm import Session

from app.clients.base import MetadataClientError, TTLCache
from app.clients.open_library import OpenLibraryClient
from app.config import get_settings
from app.core.errors import CurioError
from app.models import Item, User
from app.schemas.metadata import MetadataResult
from app.services import item_service, metadata_service
from app.services.recommendation_engine import split_creators

_cache = TTLCache(ttl_seconds=24 * 3600, max_entries=2000)
_NON_WORD_RE = re.compile(r"[^\w\s]")
_DATA_ERRORS = (KeyError, IndexError, TypeError, AttributeError, ValueError)


@lru_cache(maxsize=1)
def _open_library() -> OpenLibraryClient:
    return OpenLibraryClient(get_settings())


def _norm(text: str | None) -> str:
    return " ".join(_NON_WORD_RE.sub(" ", (text or "").lower()).split())


def _titles_match(wanted: str, found: str) -> bool:
    return bool(wanted and found) and (found == wanted or found.startswith(wanted + " ") or wanted.startswith(found + " "))


def _best_match(
    results: list[MetadataResult], title: str, creator: str | None, year: int | None
) -> MetadataResult | None:
    wanted = _norm(title)
    first_creator = _norm(split_creators(creator)[0]) if split_creators(creator) else ""
    best: tuple[float, MetadataResult] | None = None
    for result in results:
        found = _norm(result.title)
        if not result.image_url or not _titles_match(wanted, found):
            continue
        score = 0.0 if found == wanted else 1.0
        if year and result.release_year:
            score += min(abs(result.release_year - year), 5) * 0.3
        if first_creator and first_creator in _norm(result.creator):
            score -= 0.75
        if best is None or score < best[0]:
            best = (score, result)
    return best[1] if best else None


def _cache_key(media_type: str, title: str, creator: str | None, year: int | None) -> str:
    return f"{media_type}|{_norm(title)}|{_norm(creator)}|{year or ''}"


def known_cover(media_type: str, title: str, creator: str | None = None, year: int | None = None) -> str | None:
    """A cover already found for this title, from memory only (never calls a provider)."""
    if not get_settings().auto_covers:
        return None
    return _cache.get(_cache_key(media_type, title, creator, year)) or None


def find_cover(media_type: str, title: str, creator: str | None = None, year: int | None = None) -> str | None:
    """Return a cover URL for a title, or ``None`` when no confident match exists."""
    if not get_settings().auto_covers or media_type not in metadata_service.SOURCE_FOR_TYPE or not _norm(title):
        return None
    if media_type in ("movie", "tv") and not metadata_service.lookup_availability()[media_type]:
        return None  # TMDB is not configured

    key = _cache_key(media_type, title, creator, year)
    cached = _cache.get(key)
    if cached is not None:
        return cached or None

    names = split_creators(creator)
    # Books and music are matched better with the author/artist in the query.
    query = title if media_type in ("movie", "tv") or not names else f"{title} {names[0]}"
    provider_failed = False
    try:
        match = _best_match(metadata_service.search(media_type, query, limit=10), title, creator, year)
    except CurioError:
        match, provider_failed = None, True

    if match is None and media_type == "book":
        # Fallback: Open Library covers need no key (Google Books' keyless quota runs out quickly).
        try:
            main_title = title.split(":")[0].strip() or title  # subtitles narrow the search too much
            fallback = _open_library().search_covers(main_title, names[0] if names else None)
            match = _best_match(fallback, title, creator, year)
            provider_failed = False
        except (MetadataClientError, *_DATA_ERRORS):
            pass

    url = match.image_url if match else None
    if url or not provider_failed:  # don't remember failures caused by an outage or rate limit
        _cache.set(key, url or "")
    return url


def ensure_item_cover(db: Session, user: User, item_id: int) -> Item:
    """Find and save a cover for one of the user's items if it has none yet."""
    item = item_service.get_item(db, user, item_id)
    if not item.image_url:
        url = find_cover(item.media_type, item.title, item.creator, item.release_year)
        if url:
            item.image_url = url
            db.commit()
    return item


def fill_missing_covers(db: Session, items: list[Item]) -> int:
    """Look up covers for several items (used by the backfill script and demo data)."""
    found = 0
    for item in items:
        if item.image_url:
            continue
        url = find_cover(item.media_type, item.title, item.creator, item.release_year)
        if url:
            item.image_url = url
            found += 1
    db.commit()
    return found
