from __future__ import annotations

from dataclasses import dataclass, field, replace

from sqlalchemy.orm import Session

from app.clients.base import TTLCache
from app.database import read_engine
from app.models import User
from app.recommendations.candidates import load_catalogue, online_content, query_community, query_library
from app.recommendations.engine import recommend, Recommendation, select_matches, starter_picks, top_preferences
from app.recommendations.features import build_profile, ContentItem
from app.services import cover_service, library_versions


@dataclass
class RecommendationResult:
    recommendations: list[Recommendation]
    cold_start: bool
    library_size: int
    preferences: list[tuple[str, str]] = field(default_factory=list)
    online_used: bool = False
    online_errors: list[str] = field(default_factory=list)


CACHE_SECONDS = 300
COMMUNITY_PER_USER = 400


@dataclass
class _Library:
    items: list[ContentItem]
    owned: set[str]
    profile: dict[str, float]
    preferences: list[tuple[str, str]]


@dataclass
class _Ranking:
    recommendations: list[Recommendation]  # every match, best first
    library_size: int
    owned: set[str]
    preferences: list[tuple[str, str]]
    online_used: bool = False
    online_errors: list[str] = field(default_factory=list)


_libraries = TTLCache(ttl_seconds=CACHE_SECONDS, max_entries=256)
_community = TTLCache(ttl_seconds=CACHE_SECONDS, max_entries=2)
_rankings = TTLCache(ttl_seconds=CACHE_SECONDS, max_entries=1024)


def reset_caches() -> None:
    """Forget every cached library, community pool and ranking (used by tests)."""
    for cache in (_libraries, _community, _rankings):
        cache.clear()


def _library(db: Session, user: User) -> _Library:
    version = library_versions.library_version(user.id)  # read before loading, so a change made meanwhile wins
    cached = _libraries.get(f"library:{user.id}")
    if cached is not None and cached[0] == version:
        return cached[1]
    items = query_library(db, user)
    profile = build_profile(items)
    library = _Library(
        items=items,
        owned=set().union(*(i.identity_keys for i in items)) if items else set(),
        profile=profile,
        preferences=top_preferences(profile, items),
    )
    _libraries.set(f"library:{user.id}", (version, library))
    return library


def _community_pool(db: Session) -> list[tuple[int, ContentItem]]:
    version = library_versions.community_version()
    cached = _community.get("community")
    if cached is not None and cached[0] == version:
        return cached[1]
    pool = query_community(db)
    _community.set("community", (version, pool))
    return pool


def library_content(db: Session, user: User) -> list[ContentItem]:
    return _library(db, user).items


def community_content(db: Session, user: User, limit: int = COMMUNITY_PER_USER) -> list[ContentItem]:
    """Items from other users' publicly shared collections."""
    return [content for owner, content in _community_pool(db) if owner != user.id][:limit]


def _ranking(db: Session, user: User, media_type: str | None, online: bool) -> _Ranking:
    """Cache ranked matches by user, media type and search mode."""
    key = f"ranking:{user.id}:{media_type or ''}:{int(online)}"
    versions = (library_versions.library_version(user.id), library_versions.community_version())
    cached = _rankings.get(key)
    if cached is not None and cached[0] == versions:
        return cached[1]

    library = _library(db, user)
    matches: list[Recommendation] = []
    online_errors: list[str] = []
    if online and library.items:
        if db.get_bind() is read_engine:
            db.close()  # Local fallback can check out a connection again.
        found, online_errors = online_content(library.items, media_type)
        matches = recommend(library.items, found, limit=None, media_type=media_type, profile=library.profile)

    # Providers can return only duplicates or unrelated titles. Fall back after scoring.
    online_used = bool(matches)
    if not matches:
        local = [*community_content(db, user), *load_catalogue()]
        matches = recommend(library.items, local, limit=None, media_type=media_type, profile=library.profile)

    ranking = _Ranking(
        recommendations=matches,
        library_size=len(library.items),
        owned=library.owned,
        preferences=library.preferences,
        online_used=online_used,
        online_errors=online_errors,
    )
    if not online_errors:  # after a provider outage, try again next time
        _rankings.set(key, (versions, ranking))
    return ranking


def get_recommendations(
    db: Session,
    user: User,
    *,
    media_type: str | None = None,
    include_online: bool = True,
    limit: int = 24,
) -> RecommendationResult:
    ranking = _ranking(db, user, media_type, include_online)
    recommendations = select_matches(ranking.recommendations, limit)
    cold_start = not ranking.recommendations and ranking.library_size < 3
    if cold_start:
        fresh = [c for c in load_catalogue() if not (c.identity_keys & ranking.owned)]
        recommendations = starter_picks(fresh, limit=limit, media_type=media_type)

    return RecommendationResult(
        recommendations=with_known_covers(recommendations),
        cold_start=cold_start,
        library_size=ranking.library_size,
        preferences=ranking.preferences,
        online_used=ranking.online_used,
        online_errors=ranking.online_errors,
    )


def popular_picks(db: Session, user: User, *, limit: int = 12, media_type: str | None = None) -> list[Recommendation]:
    """Return unseen starter titles for Discover."""
    owned = _library(db, user).owned
    fresh = [c for c in load_catalogue() if not (c.identity_keys & owned)]
    return starter_picks(fresh, limit=limit, media_type=media_type)


def with_known_covers(recommendations: list[Recommendation]) -> list[Recommendation]:
    """Attach cached covers without modifying shared results."""
    filled: list[Recommendation] = []
    for rec in recommendations:
        item = rec.item
        if not item.image_url:
            url = cover_service.known_cover(item.media_type, item.title, item.creator, item.release_year)
            if url:
                rec = replace(rec, item=replace(item, image_url=url))
        filled.append(rec)
    return filled
