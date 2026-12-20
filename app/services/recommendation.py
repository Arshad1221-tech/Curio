"""Content-based recommendations, candidate retrieval and ranking cache."""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache

from sqlalchemy import select, Select
from sqlalchemy.orm import Session

from app.clients import clients
from app.clients.clients import TTLCache
from app.core.core import (
    APP_DIR,
    canonical_genres,
    CurioError,
    display_genre,
    extract_keywords,
    MAX_KEYWORDS_PER_ITEM,
    merge_unique,
    normalise_label,
    split_creators,
)
from app.models.models import Collection, collection_items, Item, item_tags, Tag, User
from app.schemas.schemas import MetadataResult
from app.services import services


# --- Recommendation engine --------------------------------------------------------------
# Content-based recommendation engine (pure Python, no paid AI services).
#
# How it works
# ------------
# 1. **Feature extraction** - every item becomes a sparse vector of weighted
#    features: ``genre:*``, ``tag:*``, ``creator:*``, ``keyword:*`` and
#    ``type:*``. Genres are normalised so "Sci-Fi" and "Science Fiction" match.
# 2. **User profile** - the vectors of the items in the user's library are summed,
#    each multiplied by a *preference weight* derived from the user's rating and
#    favourite flag. Low ratings (1-2 stars) give negative weights, so disliked
#    traits push candidates down.
# 3. **IDF weighting** - features that appear on almost every item (e.g. "Drama")
#    carry less information than rare ones, so each feature is scaled by its
#    inverse document frequency across the library and the candidate pool.
# 4. **Scoring** - each candidate the user doesn't already own is scored with
#    cosine similarity between the profile and the candidate vector. Candidates
#    that only match on media type are ignored.
# 5. **Explanations** - the features that contributed most to the score are
#    turned into human-readable reasons ("You enjoy Science Fiction").

FEATURE_WEIGHTS: dict[str, float] = {
    "genre": 1.0,
    "tag": 0.8,
    "creator": 0.7,
    "keyword": 0.45,
    "type": 0.25,
}
MAX_SCORED_KEYWORDS = 15
FAVOURITE_BONUS = 1.5


@dataclass
class ContentItem:
    """Engine-level representation of a library item or candidate."""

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


@dataclass
class Recommendation:
    item: ContentItem
    score: float
    reasons: list[str]
    match_percent: int = 0


def _creator_names(creator: str | None) -> list[str]:
    return [normalise_label(name) for name in split_creators(creator)]


def feature_vector(item: ContentItem) -> dict[str, float]:
    """Sparse weighted feature vector for one item (computed once per item, then reused)."""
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
    for name in _creator_names(item.creator):
        vector[f"creator:{name}"] = FEATURE_WEIGHTS["creator"]
    for keyword in item.keywords[:MAX_SCORED_KEYWORDS]:
        if keyword.strip():
            vector.setdefault(f"keyword:{normalise_label(keyword)}", FEATURE_WEIGHTS["keyword"])
    vector[f"type:{item.media_type}"] = FEATURE_WEIGHTS["type"]
    return vector


def preference_weight(rating: int | None, is_favourite: bool) -> float:
    """How strongly an item should shape the profile.

    Unrated: 1.0 | 1★: -1.2 | 2★: -0.4 | 3★: 0.4 | 4★: 1.2 | 5★: 2.0, plus 1.5 for favourites.
    """
    weight = 1.0 if rating is None else (rating - 2.5) * 0.8
    if is_favourite:
        weight += FAVOURITE_BONUS
    return weight


def build_profile(library: Iterable[ContentItem]) -> dict[str, float]:
    profile: dict[str, float] = defaultdict(float)
    for item in library:
        weight = preference_weight(item.rating, item.is_favourite)
        for feature, value in feature_vector(item).items():
            profile[feature] += weight * value
    return dict(profile)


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
    """Cosine similarity with IDF weighting; also returns per-feature contributions.

    ``profile_norm`` is the same for every candidate, so ``recommend`` computes it
    once instead of once per candidate (the profile can hold thousands of features).
    """
    contributions: dict[str, float] = {}
    dot = 0.0
    for feature, candidate_value in vector.items():
        profile_value = profile.get(feature)
        if not profile_value:
            continue
        weight = idf.get(feature, 1.0)
        contribution = (profile_value * weight) * (candidate_value * weight)
        contributions[feature] = contribution
        dot += contribution
    if profile_norm is None:
        profile_norm = weighted_norm(profile, idf)
    vector_norm = weighted_norm(vector, idf)
    if profile_norm == 0 or vector_norm == 0:
        return 0.0, {}
    return dot / (profile_norm * vector_norm), contributions


def _quote_list(values: list[str]) -> str:
    quoted = [f"“{v}”" for v in values]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _join(values: list[str]) -> str:
    return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " and " + values[-1]


def explain(item: ContentItem, contributions: dict[str, float], max_reasons: int = 3) -> list[str]:
    """Turn the strongest positive feature contributions into readable reasons."""
    grouped: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for feature, value in contributions.items():
        if value <= 0:
            continue
        kind, _, name = feature.partition(":")
        if kind == "genre" and name == item.book_subject:
            grouped["subject"].append((value, name))
        elif kind != "type":
            grouped[kind].append((value, name))

    order = sorted(grouped, key=lambda kind: -max(v for v, _ in grouped[kind]))
    original_creators = {normalise_label(n): n for n in split_creators(item.creator)}
    reasons: list[str] = []
    for kind in order:
        names = [name for _, name in sorted(grouped[kind], reverse=True)][:2]
        if kind == "genre":
            reasons.append(f"Matches your taste for {_join([display_genre(n) for n in names])}")
        elif kind == "subject":
            reasons.append(f"Found in Google Books’ {display_genre(names[0])} results")
        elif kind == "creator":
            reasons.append(f"More from {_join([original_creators.get(n, n.title()) for n in names])}")
        elif kind == "tag":
            reasons.append(f"Similar to things you tagged {_quote_list(names)}")
        elif kind == "keyword":
            reasons.append(f"Shares themes like {_quote_list(names)}")
        if len(reasons) >= max_reasons:
            break
    return reasons


def has_positive_preferences(profile: dict[str, float]) -> bool:
    return any(value > 0 for feature, value in profile.items() if not feature.startswith("type:"))


def recommend(
    library: Sequence[ContentItem],
    candidates: Iterable[ContentItem],
    *,
    limit: int | None = 12,
    media_type: str | None = None,
    profile: dict[str, float] | None = None,
) -> list[Recommendation]:
    """Rank ``candidates`` for a user whose saved items are ``library``.

    ``limit=None`` returns every match (used to cache the full ranking). Pass a
    ``profile`` already built from ``library`` to avoid building it twice.
    """
    if profile is None:
        profile = build_profile(library)
    if not has_positive_preferences(profile):
        return []

    owned: set[str] = set()
    for item in library:
        owned |= item.identity_keys

    pool: list[ContentItem] = []
    seen: set[str] = set()
    for candidate in candidates:
        if media_type and candidate.media_type != media_type:
            continue
        keys = candidate.identity_keys
        if keys & owned or keys & seen:
            continue
        seen |= keys
        pool.append(candidate)

    vectors = [feature_vector(c) for c in pool]
    idf = inverse_document_frequency(vectors + [feature_vector(i) for i in library])
    profile_norm = weighted_norm(profile, idf)

    recommendations: list[Recommendation] = []
    for candidate, vector in zip(pool, vectors, strict=True):
        score, contributions = cosine_similarity(profile, vector, idf, profile_norm)
        meaningful = {f: v for f, v in contributions.items() if v > 0 and not f.startswith("type:")}
        if score <= 0 or not meaningful:
            continue
        recommendations.append(Recommendation(item=candidate, score=score, reasons=explain(candidate, meaningful)))

    recommendations.sort(key=lambda r: (-r.score, r.item.title.lower()))
    top = recommendations if limit is None else recommendations[:limit]

    # Present scores relative to the best match so the strongest suggestion reads ~95%.
    best = top[0].score if top else 0.0
    for rec in top:
        rec.match_percent = max(1, min(99, round(95 * rec.score / best))) if best else 0
    return top


def starter_picks(candidates: Iterable[ContentItem], *, limit: int = 12, media_type: str | None = None) -> list[Recommendation]:
    """Cold-start suggestions when the user has not saved enough to build a profile."""
    picks = [c for c in candidates if c.starter and (not media_type or c.media_type == media_type)]
    return [
        Recommendation(item=c, score=0.0, reasons=["A well-loved pick to start your collection"])
        for c in picks[:limit]
    ]


def top_preferences(
    profile: dict[str, float], library: Iterable[ContentItem] = (), limit: int = 8
) -> list[tuple[str, str]]:
    """Strongest positive genre/creator/tag features as ``(kind, display_name)`` pairs.

    Creator names are shown exactly as the user saved them ("Bong Joon-ho"),
    not re-capitalised from the normalised feature key.
    """
    creator_names: dict[str, str] = {}
    for item in library:
        for name in split_creators(item.creator):
            creator_names.setdefault(normalise_label(name), name)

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
            label = creator_names.get(name, name.title())
        result.append((kind, label))
    return result


# --- Recommendation service -------------------------------------------------------------
# Builds the candidate pool and runs the recommendation engine for a user.
#
# Candidate sources
# -----------------
# * **Curio catalogue** - a bundled list of well-known titles (``app/data/catalogue.json``)
#   so recommendations work offline and without API keys.
# * **Community** - items in collections that *other* users have chosen to share publicly.
# * **Online (default)** - genre-based discovery results from TMDB, Google Books and
#   iTunes, based on the user's strongest genres per media type. The provider
#   requests run in parallel, and pages load them in the background.
#
# Caching
# -------
# Loading the library and the community pool costs database round trips (each one
# a full network round trip to a hosted database), and scoring every candidate
# costs CPU. The complete ranking is therefore cached per user and media-type
# filter. A cached ranking is reused only while the user's library and the shared
# community pool are unchanged (``services``: any committed change to the
# user's items, tags or collections makes it stale) and for at most
# ``CACHE_SECONDS``.

logger = logging.getLogger("curio.recommendations")

CATALOGUE_PATH = APP_DIR / "data" / "catalogue.json"
MAX_ONLINE_TYPES = 3
GENRES_PER_TYPE = 2
ONLINE_RESULTS_PER_QUERY = 20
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


def metadata_to_content(result: MetadataResult, search_genre: str) -> ContentItem:
    genres = canonical_genres(result.genres)
    subject = None
    # A subject search can return books with only a broad shelf label.
    if result.source == "google_books" and set(genres) <= {"fiction", "young adult", "non-fiction"}:
        requested = normalise_label(search_genre)
        if requested not in genres:
            subject = requested
    return ContentItem(
        media_type=result.media_type,
        title=result.title,
        creator=result.creator,
        release_year=result.release_year,
        description=result.description,
        genres=[display_genre(g) for g in genres],
        book_subject=subject,
        keywords=merge_unique(result.keywords, extract_keywords(result.title, result.description), limit=MAX_KEYWORDS_PER_ITEM),
        image_url=result.image_url,
        source=result.source,
        external_id=result.external_id,
        external_url=result.external_url,
        origin="online",
    )


# --- Loading (only the owner's library includes private preferences) --------------------
_PUBLIC_COLUMNS = (
    Item.id, Item.user_id, Item.media_type, Item.title, Item.creator, Item.release_year, Item.genres,
    Item.keywords, Item.image_url, Item.external_source, Item.external_id, Item.external_url,
)


def _csv(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _load_content(db: Session, stmt: Select, origin: str) -> list[tuple[int, ContentItem]]:
    """Combine each item's rows, including tags only for the user's own library."""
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
                rating=row._mapping.get("rating"),
                is_favourite=row._mapping.get("is_favourite", False),
            )
            entry = loaded[row.id] = (row.user_id, content)
        if tag := row._mapping.get("tag"):
            entry[1].tags.append(tag)
    return list(loaded.values())


def _query_library(db: Session, user: User) -> list[ContentItem]:
    stmt = (
        select(*_PUBLIC_COLUMNS, Item.rating, Item.is_favourite, Tag.name.label("tag"))
        .outerjoin(item_tags, item_tags.c.item_id == Item.id)
        .outerjoin(Tag, Tag.id == item_tags.c.tag_id)
        .where(Item.user_id == user.id)
    )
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
    stmt = select(*_PUBLIC_COLUMNS, Item.description).join(shared, shared.c.item_id == Item.id)
    return _load_content(db, stmt.order_by(Item.id.desc()), "community")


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
    version = services.library_version(user.id)  # read before loading, so a change made meanwhile wins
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
    version = services.community_version()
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
        if item.media_type not in clients.SOURCE_FOR_TYPE or weight <= 0:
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
        return clients.discover(media_type, genre, limit=ONLINE_RESULTS_PER_QUERY), None
    except CurioError as exc:
        return [], exc.message


def online_content(library: list[ContentItem], media_type: str | None = None) -> tuple[list[ContentItem], list[str]]:
    """Genre-based candidates from the online providers, fetched in parallel."""
    queries = _online_queries([i for i in library if i.media_type == media_type] if media_type else library)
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


def _ranking(db: Session, user: User, media_type: str | None, online: bool) -> _Ranking:
    """Every candidate scored against the user's library, best first (cached, see module docstring)."""
    key = f"ranking:{user.id}:{media_type or ''}:{int(online)}"
    versions = (services.library_version(user.id), services.community_version())
    cached = _rankings.get(key)
    if cached is not None and cached[0] == versions:
        return cached[1]

    library = _library(db, user)
    matches: list[Recommendation] = []
    online_errors: list[str] = []
    if online and library.items:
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


def _select_matches(ranked: list[Recommendation], limit: int) -> list[Recommendation]:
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


def get_recommendations(
    db: Session,
    user: User,
    *,
    media_type: str | None = None,
    include_online: bool = True,
    limit: int = 24,
) -> RecommendationResult:
    ranking = _ranking(db, user, media_type, include_online)
    recommendations = _select_matches(ranking.recommendations, limit)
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
            url = services.known_cover(item.media_type, item.title, item.creator, item.release_year)
            if url:
                rec = replace(rec, item=replace(item, image_url=url))
        filled.append(rec)
    return filled
