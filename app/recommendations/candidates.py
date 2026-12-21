from __future__ import annotations

import json
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from sqlalchemy import select, Select
from sqlalchemy.orm import Session

from app.core.config import APP_DIR
from app.core.constants import MAX_KEYWORDS_PER_ITEM
from app.core.exceptions import CurioError
from app.core.utils import canonical_genres, display_genre, extract_keywords, merge_unique, normalise_label
from app.models import Collection, collection_items, Item, item_tags, Tag, User
from app.recommendations.features import ContentItem, preference_weight
from app.schemas.metadata import MetadataResult
from app.services import metadata_service


logger = logging.getLogger("curio.recommendations")

CATALOGUE_PATH = APP_DIR / "data" / "catalogue.json"
MAX_ONLINE_TYPES = 3
GENRES_PER_TYPE = 2
ONLINE_RESULTS_PER_QUERY = 20
COMMUNITY_POOL_SIZE = 1000  # most recently shared items considered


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


# Loading (only the owner's library includes private preferences)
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


def _online_queries(library: list[ContentItem]) -> list[tuple[str, str]]:
    """Select favourite genres separately for each media type."""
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
