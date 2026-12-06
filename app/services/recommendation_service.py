"""Builds the candidate pool and runs the recommendation engine for a user.

Candidate sources
-----------------
* **Curio catalogue** - a bundled list of well-known titles (``app/data/catalogue.json``)
  so recommendations work offline and without API keys.
* **Community** - items in collections that *other* users have chosen to share publicly.
* **Online (optional)** - genre-based discovery results from TMDB, Google Books and
  iTunes, based on the user's strongest genres per media type. The provider
  requests run in parallel, and pages load them in the background.

Caching
-------
Loading the library and the community pool costs database round trips (each one
a full network round trip to a hosted database), and scoring every candidate
costs CPU. The complete ranking is therefore cached per user and media-type
filter. A cached ranking is reused only while the user's library and the shared
community pool are unchanged (``library_versions``: any committed change to the
user's items, tags or collections makes it stale) and for at most
``CACHE_SECONDS``.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.clients.base import TTLCache
from app.config import APP_DIR
from app.core.constants import MAX_KEYWORDS_PER_ITEM
from app.core.errors import CurioError
from app.models import Collection, Item, Tag, User, collection_items, item_tags
from app.schemas.metadata import MetadataResult
from app.services import cover_service, library_versions, metadata_service
from app.services.recommendation_engine import (
    ContentItem,
    Recommendation,
    build_profile,
    preference_weight,
    recommend,
    starter_picks,
    top_preferences,
)
from app.services.text_utils import canonical_genres, display_genre, extract_keywords, merge_unique, normalise_label

logger = logging.getLogger("curio.recommendations")

CATALOGUE_PATH = APP_DIR / "data" / "catalogue.json"
MAX_ONLINE_TYPES = 3
GENRES_PER_TYPE = 2
ONLINE_RESULTS_PER_QUERY = 8
CACHE_SECONDS = 300
COMMUNITY_POOL_SIZE = 1000  # most recently shared items considered
COMMUNITY_PER_USER = 400


@dataclass
class RecommendationResult:
    recommendations: list[Recommendation]
    cold_start: bool
    library_size: int
    preferences: list[tuple[str, str]] = field(default_factory=list)
    online_used: bool = False
    online_errors: list[str] = field(default_factory=list)


def _slug(text: str) -> str:
    return "-".join(normalise_label(text).replace("'", "").split())[:64]


@lru_cache(maxsize=1)
def load_catalogue() -> tuple[ContentItem, ...]:
    """Load and cache the bundled starter catalogue."""
    try:
        raw_entries = json.loads(CATALOGUE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Could not load the recommendation catalogue at %s", CATALOGUE_PATH)
        return ()
    items: list[ContentItem] = []
    for entry in raw_entries:
        keywords = merge_unique(
            entry.get("keywords", []),
            extract_keywords(entry.get("title"), entry.get("description")),
            limit=MAX_KEYWORDS_PER_ITEM,
        )
        items.append(
            ContentItem(
                media_type=entry["media_type"],
                title=entry["title"],
                creator=entry.get("creator"),
                release_year=entry.get("release_year"),
                description=entry.get("description"),
                genres=list(entry.get("genres", [])),
                keywords=keywords,
                source="catalogue",
                external_id=f"{entry['media_type']}-{_slug(entry['title'])}-{entry.get('release_year', '')}",
                origin="catalogue",
                starter=bool(entry.get("starter")),
            )
        )
    return tuple(items)


def item_to_content(item: Item, origin: str = "library") -> ContentItem:
    return ContentItem(
        media_type=item.media_type,
        title=item.title,
        creator=item.creator,
        release_year=item.release_year,
        description=item.description,
        genres=item.genre_list,
        tags=item.tag_names,
        keywords=item.keyword_list,
        image_url=item.image_url,
        source=item.external_source,
        external_id=item.external_id,
        external_url=item.external_url,
        origin=origin,
        rating=item.rating,
        is_favourite=item.is_favourite,
    )


def metadata_to_content(result: MetadataResult) -> ContentItem:
    return ContentItem(
        media_type=result.media_type,
        title=result.title,
        creator=result.creator,
        release_year=result.release_year,
        description=result.description,
        genres=[display_genre(g) for g in canonical_genres(result.genres)],
        keywords=merge_unique(result.keywords, extract_keywords(result.title, result.description), limit=MAX_KEYWORDS_PER_ITEM),
        image_url=result.image_url,
        source=result.source,
        external_id=result.external_id,
        external_url=result.external_url,
        origin="online",
    )


# --- Loading (one query each: items joined with their tags) ---------------------------
_CONTENT_COLUMNS = (
    Item.id, Item.user_id, Item.media_type, Item.title, Item.creator, Item.release_year, Item.genres,
    Item.keywords, Item.image_url, Item.external_source, Item.external_id, Item.external_url, Item.rating,
    Item.is_favourite,
)


def _csv(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _with_tags(stmt: Select) -> Select:
    return stmt.outerjoin(item_tags, item_tags.c.item_id == Item.id).outerjoin(Tag, Tag.id == item_tags.c.tag_id)


def _load_content(db: Session, stmt: Select, origin: str) -> list[tuple[int, ContentItem]]:
    """Turn rows of item columns + one tag name into (owner id, ContentItem) pairs."""
    loaded: dict[int, tuple[int, ContentItem]] = {}
    for row in db.execute(stmt):
        entry = loaded.get(row.id)
        if entry is None:
            content = ContentItem(
                media_type=row.media_type,
                title=row.title,
                creator=row.creator,
                release_year=row.release_year,
                description=row._mapping.get("description"),
                genres=_csv(row.genres),
                keywords=_csv(row.keywords),
                image_url=row.image_url,
                source=row.external_source,
                external_id=row.external_id,
                external_url=row.external_url,
                origin=origin,
                rating=row.rating,
                is_favourite=row.is_favourite,
            )
            entry = loaded[row.id] = (row.user_id, content)
        if row.tag:
            entry[1].tags.append(row.tag)
    return list(loaded.values())


def _query_library(db: Session, user: User) -> list[ContentItem]:
    stmt = _with_tags(select(*_CONTENT_COLUMNS, Tag.name.label("tag"))).where(Item.user_id == user.id)
    return [content for _, content in _load_content(db, stmt.order_by(Item.id, Tag.name), "library")]


def _query_community(db: Session) -> list[tuple[int, ContentItem]]:
    """Items in publicly shared collections (all users; callers leave out their own)."""
    shared = (
        select(collection_items.c.item_id)
        .join(Collection, Collection.id == collection_items.c.collection_id)
        .where(Collection.share_token.is_not(None))
        .distinct()
        .order_by(collection_items.c.item_id.desc())
        .limit(COMMUNITY_POOL_SIZE)
        .subquery()
    )
    stmt = _with_tags(
        select(*_CONTENT_COLUMNS, Item.description, Tag.name.label("tag")).join(shared, shared.c.item_id == Item.id)
    )
    return _load_content(db, stmt.order_by(Item.id.desc(), Tag.name), "community")


# --- Caches ------------------------------------------------------------------------------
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
    items = _query_library(db, user)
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
    pool = _query_community(db)
    _community.set("community", (version, pool))
    return pool


def library_content(db: Session, user: User) -> list[ContentItem]:
    return _library(db, user).items


def community_content(db: Session, user: User, limit: int = COMMUNITY_PER_USER) -> list[ContentItem]:
    """Items from other users' publicly shared collections."""
    return [content for owner, content in _community_pool(db) if owner != user.id][:limit]


def _online_queries(library: list[ContentItem]) -> list[tuple[str, str]]:
    """Pick (media_type, genre) pairs from the user's strongest preferences.

    Each liked item adds its preference weight to its media type and to each of
    its genres *within that type*, so "favourite sci-fi films" drives a sci-fi
    film search rather than a sci-fi song search.
    """
    type_weight: dict[str, float] = defaultdict(float)
    genre_weight: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for item in library:
        weight = preference_weight(item.rating, item.is_favourite)
        if item.media_type not in metadata_service.SOURCE_FOR_TYPE or weight <= 0:
            continue
        type_weight[item.media_type] += weight
        for genre in canonical_genres(item.genres):
            genre_weight[item.media_type][genre] += weight

    queries: list[tuple[str, str]] = []
    for media_type, _ in sorted(type_weight.items(), key=lambda pair: -pair[1])[:MAX_ONLINE_TYPES]:
        genres = sorted(genre_weight[media_type].items(), key=lambda pair: (-pair[1], pair[0]))
        queries.extend((media_type, display_genre(genre)) for genre, _ in genres[:GENRES_PER_TYPE])
    return queries


def _discover(query: tuple[str, str]) -> tuple[list[MetadataResult], str | None]:
    media_type, genre = query
    try:
        return metadata_service.discover(media_type, genre, limit=ONLINE_RESULTS_PER_QUERY), None
    except CurioError as exc:
        return [], exc.message


def online_content(library: list[ContentItem], media_type: str | None = None) -> tuple[list[ContentItem], list[str]]:
    """Genre-based candidates from the online providers, fetched in parallel."""
    queries = [(t, g) for t, g in _online_queries(library) if not media_type or t == media_type]
    if not queries:
        return [], []
    # Up to six provider requests; together they take as long as the slowest, not the sum.
    with ThreadPoolExecutor(max_workers=len(queries), thread_name_prefix="curio-online") as pool:
        outcomes = list(pool.map(_discover, queries))
    candidates: list[ContentItem] = []
    errors: list[str] = []
    for results, error in outcomes:
        if error and error not in errors:
            errors.append(error)
        candidates.extend(metadata_to_content(r) for r in results)
    return candidates, errors


def _ranking(db: Session, user: User, media_type: str | None, online: bool) -> _Ranking:
    """Every candidate scored against the user's library, best first (cached, see module docstring)."""
    key = f"ranking:{user.id}:{media_type or ''}:{int(online)}"
    versions = (library_versions.library_version(user.id), library_versions.community_version())
    cached = _rankings.get(key)
    if cached is not None and cached[0] == versions:
        return cached[1]

    library = _library(db, user)
    candidates: list[ContentItem] = []
    online_errors: list[str] = []
    online_used = False
    if online and library.items:
        found, online_errors = online_content(library.items, media_type)
        online_used = bool(found)
        candidates.extend(found)
    candidates.extend(community_content(db, user))
    candidates.extend(load_catalogue())

    ranking = _Ranking(
        recommendations=recommend(library.items, candidates, limit=None, media_type=media_type, profile=library.profile),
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
    include_online: bool = False,
    limit: int = 24,
) -> RecommendationResult:
    ranking = _ranking(db, user, media_type, include_online)
    recommendations = ranking.recommendations[:limit]
    cold_start = not ranking.recommendations and ranking.library_size < 3
    if cold_start:
        fresh = [c for c in load_catalogue() if not (c.identity_keys & ranking.owned)]
        recommendations = starter_picks(fresh, limit=limit, media_type=media_type)

    return RecommendationResult(
        recommendations=recommendations,
        cold_start=cold_start,
        library_size=ranking.library_size,
        preferences=ranking.preferences,
        online_used=ranking.online_used,
        online_errors=ranking.online_errors,
    )


def popular_picks(db: Session, user: User, *, limit: int = 12, media_type: str | None = None) -> list[Recommendation]:
    """Well-loved catalogue titles the user has not saved yet (the Discover page's starter row)."""
    owned = _library(db, user).owned
    fresh = [c for c in load_catalogue() if not (c.identity_keys & owned)]
    return starter_picks(fresh, limit=limit, media_type=media_type)


def with_known_covers(recommendations: list[Recommendation]) -> list[Recommendation]:
    """Fill in cover art found earlier (memory only, never a network call).

    Covers are otherwise looked up by the browser after the page loads; once a
    title's cover is known, later pages include it straight away. Returns copies:
    cached recommendations are shared and must not be modified.
    """
    filled: list[Recommendation] = []
    for rec in recommendations:
        item = rec.item
        if not item.image_url:
            url = cover_service.known_cover(item.media_type, item.title, item.creator, item.release_year)
            if url:
                rec = replace(rec, item=replace(item, image_url=url))
        filled.append(rec)
    return filled
