"""Content-based recommendations and the Discover page."""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import event, select, Select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app import library, metadata
from app.auth import CSRF_PROTECTED, CurrentUser
from app.config import (
    DATA_DIR,
    get_settings,
    MAX_KEYWORDS_PER_ITEM,
    MEDIA_TYPES,
    SOURCE_FOR_TYPE,
    unavailable_lookup_types,
)
from app.database import DbSession, read_engine
from app.models import Collection, collection_items, Item, item_tags, Tag, User
from app.schemas import ItemIn, MetadataResult, RecommendationListOut
from app.utils import (
    canonical_genres,
    CurioError,
    display_genre,
    extract_keywords,
    flash,
    form_data,
    form_errors,
    form_text,
    merge_unique,
    normalise_label,
    query_string,
    redirect,
    render,
    safe_next_url,
    split_creators,
    split_csv,
    TTLCache,
)


logger = logging.getLogger("curio.recommendations")


# Features: every title becomes a small vector of weighted labels
FEATURE_WEIGHTS: dict[str, float] = {"genre": 1.0, "tag": 0.8, "creator": 0.7, "keyword": 0.45, "type": 0.25}
MAX_SCORED_KEYWORDS = 15
FAVOURITE_BONUS = 1.5


@dataclass
class ContentItem:
    """A library item or candidate as the recommendation engine sees it."""

    media_type: str
    title: str
    creator: str | None = None
    release_year: int | None = None
    description: str | None = None
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    image_url: str | None = None
    source: str = "catalogue"  # metadata source used for identity (tmdb, itunes, catalogue...)
    external_id: str | None = None
    external_url: str | None = None
    origin: str = "catalogue"  # where the candidate came from: catalogue, community or online
    rating: int | None = None
    is_favourite: bool = False
    starter: bool = False
    book_subject: str | None = None
    # Memoised feature vector (see feature_vector); never compared or shown.
    vector_cache: dict[str, float] | None = field(default=None, repr=False, compare=False)

    @property
    def identity_keys(self) -> set[str]:
        """Keys used to detect that two records describe the same work."""
        title = normalise_label(self.title)
        if self.media_type in ("album", "song"):
            title = re.sub(r"\s*[\[(](?:\d{4} )?remaster(?:ed)?(?: \d{4})?[\])]$", "", title)
        keys = {f"{self.media_type}:title:{title}"}
        if self.external_id:
            keys.add(f"{self.media_type}:{self.source}:{self.external_id}")
        return keys


def feature_vector(item: ContentItem) -> dict[str, float]:
    """Compute and cache weighted features per item."""
    if item.vector_cache is None:
        item.vector_cache = _compute_vector(item)
    return item.vector_cache


def _compute_vector(item: ContentItem) -> dict[str, float]:
    vector: dict[str, float] = {}
    for genre in canonical_genres(item.genres):
        vector[f"genre:{genre}"] = FEATURE_WEIGHTS["genre"]
    if item.book_subject:
        vector[f"genre:{item.book_subject}"] = FEATURE_WEIGHTS["genre"] * 0.5
    for tag in item.tags:
        if tag.strip():
            vector[f"tag:{normalise_label(tag)}"] = FEATURE_WEIGHTS["tag"]
    for name in split_creators(item.creator):
        vector[f"creator:{normalise_label(name)}"] = FEATURE_WEIGHTS["creator"]
    for keyword in item.keywords[:MAX_SCORED_KEYWORDS]:
        if keyword.strip():
            vector.setdefault(f"keyword:{normalise_label(keyword)}", FEATURE_WEIGHTS["keyword"])
    vector[f"type:{item.media_type}"] = FEATURE_WEIGHTS["type"]
    return vector


def preference_weight(rating: int | None, is_favourite: bool) -> float:
    """Convert ratings and favourites into preference weights."""
    weight = 1.0 if rating is None else (rating - 2.5) * 0.8
    return weight + FAVOURITE_BONUS if is_favourite else weight


def build_profile(items: Iterable[ContentItem]) -> dict[str, float]:
    profile: dict[str, float] = defaultdict(float)
    for item in items:
        weight = preference_weight(item.rating, item.is_favourite)
        for feature, value in feature_vector(item).items():
            profile[feature] += weight * value
    return dict(profile)


# Scoring
@dataclass
class Recommendation:
    item: ContentItem
    score: float
    reasons: list[str]
    match_percent: int = 0


def inverse_document_frequency(vectors: Sequence[dict[str, float]]) -> dict[str, float]:
    total = len(vectors)
    document_frequency: Counter[str] = Counter()
    for vector in vectors:
        document_frequency.update(vector.keys())
    return {feature: math.log((1 + total) / (1 + count)) + 1.0 for feature, count in document_frequency.items()}


def weighted_norm(vector: dict[str, float], idf: dict[str, float]) -> float:
    return math.sqrt(sum((v * idf.get(f, 1.0)) ** 2 for f, v in vector.items()))


def cosine_similarity(
    profile: dict[str, float],
    vector: dict[str, float],
    idf: dict[str, float],
    profile_norm: float | None = None,
) -> tuple[float, dict[str, float]]:
    """Return IDF-weighted cosine similarity and each feature's contribution."""
    contributions: dict[str, float] = {}
    for feature, candidate_value in vector.items():
        profile_value = profile.get(feature)
        if profile_value:
            weight = idf.get(feature, 1.0)
            contributions[feature] = (profile_value * weight) * (candidate_value * weight)
    if profile_norm is None:
        profile_norm = weighted_norm(profile, idf)
    vector_norm = weighted_norm(vector, idf)
    if profile_norm == 0 or vector_norm == 0:
        return 0.0, {}
    return sum(contributions.values()) / (profile_norm * vector_norm), contributions


def _join(values: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(values[:-1]), values[-1]]))


def explain(item: ContentItem, contributions: dict[str, float], max_reasons: int = 3) -> list[str]:
    """Turn the strongest positive feature contributions into readable reasons."""
    grouped: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for feature, value in contributions.items():
        kind, _, name = feature.partition(":")
        if value <= 0 or kind == "type":
            continue
        if kind == "genre" and name == item.book_subject:
            kind = "subject"
        grouped[kind].append((value, name))

    creators = {normalise_label(n): n for n in split_creators(item.creator)}
    reasons: list[str] = []
    for kind in sorted(grouped, key=lambda kind: -max(v for v, _ in grouped[kind]))[:max_reasons]:
        names = [name for _, name in sorted(grouped[kind], reverse=True)][:2]
        quoted = [f"“{name}”" for name in names]
        if kind == "genre":
            reasons.append(f"Matches your taste for {_join([display_genre(n) for n in names])}")
        elif kind == "subject":
            reasons.append(f"Found in Google Books’ {display_genre(names[0])} results")
        elif kind == "creator":
            reasons.append(f"More from {_join([creators.get(n, n.title()) for n in names])}")
        elif kind == "tag":
            reasons.append(f"Similar to things you tagged {_join(quoted)}")
        else:
            reasons.append(f"Shares themes like {_join(quoted)}")
    return reasons


def _owned_keys(items: Iterable[ContentItem]) -> set[str]:
    return {key for item in items for key in item.identity_keys}


def recommend(
    library_items: Sequence[ContentItem],
    candidates: Iterable[ContentItem],
    *,
    limit: int | None = 12,
    media_type: str | None = None,
    profile: dict[str, float] | None = None,
) -> list[Recommendation]:
    """Rank unseen matches, optionally reusing a cached profile."""
    if profile is None:
        profile = build_profile(library_items)
    if not any(value > 0 for feature, value in profile.items() if not feature.startswith("type:")):
        return []  # nothing the user likes yet

    seen = _owned_keys(library_items)
    pool: list[ContentItem] = []
    for candidate in candidates:
        if media_type and candidate.media_type != media_type:
            continue
        keys = candidate.identity_keys
        if keys & seen:
            continue
        seen |= keys
        pool.append(candidate)

    vectors = [feature_vector(c) for c in pool]
    idf = inverse_document_frequency(vectors + [feature_vector(i) for i in library_items])
    profile_norm = weighted_norm(profile, idf)

    matches: list[Recommendation] = []
    for candidate, vector in zip(pool, vectors, strict=True):
        score, contributions = cosine_similarity(profile, vector, idf, profile_norm)
        meaningful = {f: v for f, v in contributions.items() if v > 0 and not f.startswith("type:")}
        if score > 0 and meaningful:
            matches.append(Recommendation(item=candidate, score=score, reasons=explain(candidate, meaningful)))

    matches.sort(key=lambda r: (-r.score, r.item.title.lower()))
    top = matches if limit is None else matches[:limit]
    # Present scores relative to the best match so the strongest suggestion reads ~95%.
    for rec in top:
        rec.match_percent = max(1, min(99, round(95 * rec.score / top[0].score)))
    return top


def starter_picks(
    candidates: Iterable[ContentItem], *, limit: int = 12, media_type: str | None = None
) -> list[Recommendation]:
    """Cold-start suggestions when the user has not saved enough to build a profile."""
    picks = [c for c in candidates if c.starter and (not media_type or c.media_type == media_type)]
    return [
        Recommendation(item=c, score=0.0, reasons=["A well-loved pick to start your collection"])
        for c in picks[:limit]
    ]


def top_preferences(
    profile: dict[str, float], items: Iterable[ContentItem] = (), limit: int = 8
) -> list[tuple[str, str]]:
    """Return the strongest positive genres, creators and tags."""
    creators: dict[str, str] = {}
    for item in items:
        for name in split_creators(item.creator):
            creators.setdefault(normalise_label(name), name)

    ranked = sorted(
        (
            (value, feature)
            for feature, value in profile.items()
            if value > 0 and feature.split(":", 1)[0] in {"genre", "creator", "tag"}
        ),
        reverse=True,
    )
    result: list[tuple[str, str]] = []
    for _, feature in ranked[:limit]:
        kind, _, name = feature.partition(":")
        if kind == "genre":
            label = display_genre(name)
        elif kind == "tag":
            label = f"#{name}"
        else:
            label = creators.get(name, name.title())
        result.append((kind, label))
    return result


def select_matches(ranked: list[Recommendation], limit: int) -> list[Recommendation]:
    """Reserve up to half the list for other media without leaving empty slots."""
    if len(ranked) <= limit:
        return ranked[:]
    counts: Counter[str] = Counter()
    selected, overflow = [], []
    for rec in ranked:
        kind = rec.item.media_type
        counts[kind] += 1
        if counts[kind] <= (limit + 1) // 2:
            selected.append(rec)
            if len(selected) == limit:
                return selected
        else:
            overflow.append(rec)
    selected.extend(overflow[:limit - len(selected)])
    return sorted(selected, key=lambda rec: (-rec.score, rec.item.title.lower()))


# Candidates: bundled catalogue
CATALOGUE_PATH = DATA_DIR / "catalogue.json"


def _slug(text: str) -> str:
    return "-".join(normalise_label(text).replace("'", "").split())[:64]


@lru_cache(maxsize=1)
def load_catalogue() -> tuple[ContentItem, ...]:
    """Load and cache the bundled starter catalogue."""
    try:
        entries = json.loads(CATALOGUE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Could not load the recommendation catalogue at %s", CATALOGUE_PATH)
        return ()
    return tuple(
        ContentItem(
            media_type=entry["media_type"],
            title=entry["title"],
            creator=entry.get("creator"),
            release_year=entry.get("release_year"),
            description=entry.get("description"),
            genres=list(entry.get("genres", [])),
            keywords=merge_unique(
                entry.get("keywords", []),
                extract_keywords(entry["title"], entry.get("description")),
                limit=MAX_KEYWORDS_PER_ITEM,
            ),
            external_id=f"{entry['media_type']}-{_slug(entry['title'])}-{entry.get('release_year', '')}",
            starter=bool(entry.get("starter")),
        )
        for entry in entries
    )


# Candidates: the database (only the owner's library includes private preferences)
COMMUNITY_POOL_SIZE = 1000  # most recently shared items considered
_PUBLIC_COLUMNS = (
    Item.id, Item.user_id, Item.media_type, Item.title, Item.creator, Item.release_year, Item.genres,
    Item.keywords, Item.image_url, Item.external_source, Item.external_id, Item.external_url,
)


def _load_content(db: Session, stmt: Select, origin: str) -> list[tuple[int, ContentItem]]:
    """Combine each item's rows, including tags only for the user's own library."""
    loaded: dict[int, tuple[int, ContentItem]] = {}
    for row in db.execute(stmt):
        private = row._mapping
        entry = loaded.get(row.id)
        if entry is None:
            content = ContentItem(
                media_type=row.media_type,
                title=row.title,
                creator=row.creator,
                release_year=row.release_year,
                description=private.get("description"),
                genres=split_csv(row.genres),
                keywords=split_csv(row.keywords),
                image_url=row.image_url,
                source=row.external_source,
                external_id=row.external_id,
                external_url=row.external_url,
                origin=origin,
                rating=private.get("rating"),
                is_favourite=private.get("is_favourite", False),
            )
            entry = loaded[row.id] = (row.user_id, content)
        if tag := private.get("tag"):
            entry[1].tags.append(tag)
    return list(loaded.values())


def query_library(db: Session, user: User) -> list[ContentItem]:
    stmt = (
        select(*_PUBLIC_COLUMNS, Item.rating, Item.is_favourite, Tag.name.label("tag"))
        .outerjoin(item_tags, item_tags.c.item_id == Item.id)
        .outerjoin(Tag, Tag.id == item_tags.c.tag_id)
        .where(Item.user_id == user.id)
    )
    return [content for _, content in _load_content(db, stmt.order_by(Item.id, Tag.name), "library")]


def query_community(db: Session) -> list[tuple[int, ContentItem]]:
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
    stmt = select(*_PUBLIC_COLUMNS, Item.description).join(shared, shared.c.item_id == Item.id)
    return _load_content(db, stmt.order_by(Item.id.desc()), "community")


# Candidates: online providers
MAX_ONLINE_TYPES = 3
GENRES_PER_TYPE = 2
ONLINE_RESULTS_PER_QUERY = 20


def metadata_to_content(result: MetadataResult, search_genre: str) -> ContentItem:
    genres = canonical_genres(result.genres)
    subject = None
    # A subject search can return books with only a broad shelf label.
    if result.source == "google_books" and set(genres) <= {"fiction", "young adult", "non-fiction"}:
        requested = normalise_label(search_genre)
        if requested not in genres:
            subject = requested
    return ContentItem(
        **result.model_dump(exclude={"genres", "keywords"}),
        genres=[display_genre(g) for g in genres],
        book_subject=subject,
        keywords=merge_unique(
            result.keywords, extract_keywords(result.title, result.description), limit=MAX_KEYWORDS_PER_ITEM
        ),
        origin="online",
    )


def _online_queries(items: Iterable[ContentItem]) -> list[tuple[str, str]]:
    """Select favourite genres separately for each media type."""
    type_weight: dict[str, float] = defaultdict(float)
    genre_weight: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for item in items:
        weight = preference_weight(item.rating, item.is_favourite)
        if item.media_type not in SOURCE_FOR_TYPE or weight <= 0:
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
        return metadata.discover(media_type, genre, limit=ONLINE_RESULTS_PER_QUERY), None
    except CurioError as exc:
        return [], exc.message


def online_content(items: list[ContentItem], media_type: str | None = None) -> tuple[list[ContentItem], list[str]]:
    """Genre-based candidates from the online providers, fetched in parallel."""
    queries = _online_queries(i for i in items if not media_type or i.media_type == media_type)
    if not queries:
        return [], []
    # Up to six provider requests; together they take as long as the slowest, not the sum.
    with ThreadPoolExecutor(max_workers=len(queries), thread_name_prefix="curio-online") as pool:
        outcomes = list(pool.map(_discover, queries))
    candidates: list[ContentItem] = []
    errors: list[str] = []
    for (_, genre), (results, error) in zip(queries, outcomes, strict=True):
        if error and error not in errors:
            errors.append(error)
        candidates.extend(metadata_to_content(r, genre) for r in results)
    return candidates, errors


# Data versions: cached rankings expire when a change is committed
_version_lock = threading.Lock()
_library_versions: Counter[int] = Counter()
_community_version = 0
_PENDING = "curio_pending_versions"


def touch_library(user_id: int) -> None:
    with _version_lock:
        _library_versions[user_id] += 1


def touch_community() -> None:
    global _community_version
    with _version_lock:
        _community_version += 1


@event.listens_for(Session, "after_flush")
def _remember_changes(session: Session, _flush_context) -> None:
    """Note whose data changed; applied only if the transaction commits."""
    pending: set[tuple[str, int]] = session.info.setdefault(_PENDING, set())
    for obj in (*session.new, *session.dirty, *session.deleted):
        if isinstance(obj, (Item, Tag)) and obj.user_id is not None:
            pending.add(("library", obj.user_id))
        elif isinstance(obj, Collection):
            pending.add(("community", 0))
        elif isinstance(obj, User) and obj.id is not None:
            pending.update({("library", obj.id), ("community", 0)})


@event.listens_for(Session, "after_commit")
def _apply_changes(session: Session) -> None:
    for kind, user_id in session.info.pop(_PENDING, ()):
        if kind == "library":
            touch_library(user_id)
        else:
            touch_community()


@event.listens_for(Session, "after_rollback")
def _discard_changes(session: Session) -> None:
    session.info.pop(_PENDING, None)


# Cached results
CACHE_SECONDS = 300
COMMUNITY_PER_USER = 400

_libraries = TTLCache(ttl_seconds=CACHE_SECONDS, max_entries=256)
_community = TTLCache(ttl_seconds=CACHE_SECONDS, max_entries=2)
_rankings = TTLCache(ttl_seconds=CACHE_SECONDS, max_entries=1024)


@dataclass
class UserLibrary:
    items: list[ContentItem]
    profile: dict[str, float]
    preferences: list[tuple[str, str]]


@dataclass
class RecommendationResult:
    recommendations: list[Recommendation]
    library_size: int
    preferences: list[tuple[str, str]] = field(default_factory=list)
    online_used: bool = False
    online_errors: list[str] = field(default_factory=list)
    cold_start: bool = False


def reset_caches() -> None:
    """Forget every cached library, community pool and ranking (used by tests)."""
    for cache in (_libraries, _community, _rankings):
        cache.clear()


def _user_library(db: Session, user: User) -> UserLibrary:
    version = _library_versions[user.id]  # read before loading, so a change made meanwhile wins
    cached = _libraries.get(str(user.id))
    if cached is not None and cached[0] == version:
        return cached[1]
    items = query_library(db, user)
    profile = build_profile(items)
    loaded = UserLibrary(items, profile, top_preferences(profile, items))
    _libraries.set(str(user.id), (version, loaded))
    return loaded


def community_content(db: Session, user: User, limit: int = COMMUNITY_PER_USER) -> list[ContentItem]:
    """Items from other users' publicly shared collections."""
    version = _community_version
    cached = _community.get("community")
    if cached is None or cached[0] != version:
        cached = (version, query_community(db))
        _community.set("community", cached)
    return [content for owner, content in cached[1] if owner != user.id][:limit]


def _ranking(db: Session, user: User, media_type: str | None, online: bool) -> RecommendationResult:
    """Every match, best first, cached by user, media type and search mode."""
    key = f"{user.id}:{media_type or ''}:{int(online)}"
    versions = (_library_versions[user.id], _community_version)
    cached = _rankings.get(key)
    if cached is not None and cached[0] == versions:
        return cached[1]

    own = _user_library(db, user)
    matches: list[Recommendation] = []
    online_errors: list[str] = []
    if online and own.items:
        if db.get_bind() is read_engine:
            db.close()  # Local fallback can check out a connection again.
        found, online_errors = online_content(own.items, media_type)
        matches = recommend(own.items, found, limit=None, media_type=media_type, profile=own.profile)

    # Providers can return only duplicates or unrelated titles. Fall back after scoring.
    online_used = bool(matches)
    if not matches:
        local = [*community_content(db, user), *load_catalogue()]
        matches = recommend(own.items, local, limit=None, media_type=media_type, profile=own.profile)

    ranking = RecommendationResult(matches, len(own.items), own.preferences, online_used, online_errors)
    if not online_errors:  # after a provider outage, try again next time
        _rankings.set(key, (versions, ranking))
    return ranking


def get_recommendations(
    db: Session, user: User, *, media_type: str | None = None, include_online: bool = True, limit: int = 24
) -> RecommendationResult:
    ranking = _ranking(db, user, media_type, include_online)
    cold_start = not ranking.recommendations and ranking.library_size < 3
    if cold_start:
        picks = popular_picks(db, user, limit=limit, media_type=media_type)
    else:
        picks = with_known_covers(select_matches(ranking.recommendations, limit))
    return replace(ranking, recommendations=picks, cold_start=cold_start)


def popular_picks(db: Session, user: User, *, limit: int = 12, media_type: str | None = None) -> list[Recommendation]:
    """Return unseen starter titles."""
    owned = _owned_keys(_user_library(db, user).items)
    fresh = (c for c in load_catalogue() if not c.identity_keys & owned)
    return with_known_covers(starter_picks(fresh, limit=limit, media_type=media_type))


def with_known_covers(recommendations: list[Recommendation]) -> list[Recommendation]:
    """Attach cached covers without modifying shared results."""
    filled: list[Recommendation] = []
    for rec in recommendations:
        item = rec.item
        if not item.image_url:
            url = metadata.known_cover(item.media_type, item.title, item.creator, item.release_year)
            if url:
                rec = replace(rec, item=replace(item, image_url=url))
        filled.append(rec)
    return filled


# Recommendation pages
router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])

SAVE_FIELDS = (
    "media_type", "title", "creator", "release_year", "description", "genres", "keywords",
    "image_url", "external_source", "external_id", "external_url",
)


def _results_context(
    db: Session, user: User, media_type: str, online: bool, *, background: bool = False
) -> dict[str, Any]:
    """Prepare full-page or background recommendation results."""
    selected_type = media_type if media_type in MEDIA_TYPES else ""
    result = get_recommendations(db, user, media_type=selected_type or None, include_online=online and not background)
    query = {"type": selected_type, "online": "1" if online else "0"}
    return {
        "result": result,
        "selected_type": selected_type,
        "online": online,
        "online_pending": online and background and result.library_size > 0,
        "query": query,
        # Saving a suggestion returns to the page, not to the background request's URL.
        "next_url": "/recommendations" + query_string(query),
    }


@router.get("/recommendations")
def recommendations_page(
    request: Request, db: DbSession, user: CurrentUser,
    media_type: str = Query("", alias="type"), online: bool = True, wait: bool = False,
) -> Response:
    """Show local picks immediately or wait for online results with wait=1."""
    context = _results_context(db, user, media_type, online, background=not wait)
    context.update(active="recommendations", tmdb_enabled=get_settings().tmdb_enabled)
    return render(request, "recommendations/index.html", context)


@router.get("/recommendations/results")
def recommendations_results(
    request: Request, db: DbSession, user: CurrentUser,
    media_type: str = Query("", alias="type"), online: bool = True,
) -> Response:
    """Just the results part of the Recommendations page (fetched in the background)."""
    context = _results_context(db, user, media_type, online)
    return render(request, "recommendations/_results.html", context, fragment=True)


@router.post("/recommendations/save", dependencies=CSRF_PROTECTED)
def save_recommendation(
    request: Request, db: DbSession, user: CurrentUser, form: FormData = Depends(form_data)
) -> Response:
    """Add a recommended title to the library as a wishlist item."""
    back = safe_next_url(form_text(form, "next"), "/recommendations")
    try:
        data = ItemIn(**{name: form_text(form, name) for name in SAVE_FIELDS}, status="wishlist")
    except ValidationError as exc:
        first_error = next(iter(form_errors(exc).values()), "Invalid recommendation data.")
        flash(request, f"Couldn't save that suggestion: {first_error}", "danger")
        return redirect(back)

    existing = library.find_duplicate(db, user, data.media_type, data.title, data.external_id)
    if existing:
        flash(request, f"“{existing.title}” is already in your library.", "info")
    else:
        item = library.create_item(db, user, data)
        flash(request, f"“{item.title}” was added to your wishlist.")
    return redirect(back)


@api_router.get("", response_model=RecommendationListOut)
def api_recommendations(
    db: DbSession, user: CurrentUser,
    media_type: str = Query("", alias="type"), online: bool = True, limit: int = Query(24, ge=1, le=50),
) -> dict[str, Any]:
    """Ranked recommendations for the signed-in user."""
    selected = media_type if media_type in MEDIA_TYPES else None
    result = get_recommendations(db, user, media_type=selected, include_online=online, limit=limit)
    # The response model keeps only the public fields.
    picks = [vars(r.item) | {"match_percent": r.match_percent, "reasons": r.reasons} for r in result.recommendations]
    return vars(result) | {"recommendations": picks}


# Discover page
def _unique(recommendations: list[Recommendation]) -> list[Recommendation]:
    """Deduplicate personal and starter picks."""
    unique: dict[tuple[str, str], Recommendation] = {}
    for rec in recommendations:
        unique.setdefault((rec.item.media_type, rec.item.title.casefold()), rec)
    return list(unique.values())


@router.get("/discover")
def discover_page(
    request: Request, db: DbSession, user: CurrentUser, genre: str = "", suggestions_only: bool = False
) -> Response:
    """Browse popular picks, media types and genres, and search the online providers."""
    personal = get_recommendations(db, user, limit=48, include_online=suggestions_only)
    picks = popular_picks(db, user, limit=12)
    pool = _unique([*personal.recommendations, *picks])

    genre_counts = Counter(name for rec in pool for name in rec.item.genres)
    wanted = genre.strip()[:60]
    # Match the genre case-insensitively but display it as the catalogue spells it.
    selected_genre = next((name for name in genre_counts if name.casefold() == wanted.casefold()), wanted)
    genre_results = [
        rec for rec in pool if selected_genre and selected_genre.casefold() in {g.casefold() for g in rec.item.genres}
    ]
    rows = [
        (media_type, [rec for rec in personal.recommendations if rec.item.media_type == media_type][:10])
        for media_type in SOURCE_FOR_TYPE
    ]
    context = {
        "active": "discover",
        "personal": personal,
        "picks": picks,
        "rows": [(media_type, recs) for media_type, recs in rows if recs],
        "genres": [name for name, _ in genre_counts.most_common(16)],
        "selected_genre": selected_genre,
        "genre_results": genre_results,
        "next_url": "/discover" + query_string({"genre": wanted}),
        "lookup_unavailable": unavailable_lookup_types(),
    }
    if suggestions_only:
        return render(request, "discover/_suggestions.html", context, fragment=True)
    return render(request, "discover/index.html", context)
