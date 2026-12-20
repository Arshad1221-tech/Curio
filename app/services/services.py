"""Accounts, libraries, collections, cover matching, analytics and PDF exports."""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import unicodedata
from base64 import b64decode
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageTemplate,
    Paragraph,
    Spacer,
)
from sqlalchemy import delete, event, exists, func, insert, literal, or_, select, String
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, load_only, selectinload, Session
from sqlalchemy.orm.exc import StaleDataError

from app.clients import clients
from app.clients.clients import MetadataClientError, OpenLibraryClient, TTLCache
from app.core.core import (
    APP_DIR,
    APP_NAME,
    ConflictError,
    CurioError,
    dummy_hash,
    extract_keywords,
    generate_token,
    get_settings,
    hash_password,
    IMAGES,
    ITEMS_PER_PAGE,
    MAX_KEYWORDS_PER_ITEM,
    MEDIA_TYPE_KEYS,
    MEDIA_TYPES,
    merge_unique,
    needs_rehash,
    NotFoundError,
    parse_int,
    SORT_OPTIONS,
    split_creators,
    SQUARE_ARTWORK_TYPES,
    STATUS_KEYS,
    STATUSES,
    TAGLINE,
    to_csv,
    verify_password,
)
from app.models.models import (
    Collection,
    collection_items,
    collection_name_key,
    Item,
    item_tags,
    Tag,
    User,
    utcnow,
)
from app.schemas.schemas import (
    CollectionIn,
    ItemIn,
    MetadataResult,
    PasswordChange,
    ProfileUpdate,
    UserCreate,
)


# --- Library versions -------------------------------------------------------------------
# Version numbers that change whenever a user's library or the community pool changes.
#
# Cached results (recommendations) remember the versions they were computed
# from; when a version has moved on, the cached result is out of date and is
# recomputed on next use.
#
# Versions are bumped automatically after a successful commit that inserted,
# changed or deleted items, tags or collections (SQLAlchemy session events), so
# service functions don't have to remember to do it. Code that changes rows with
# bulk Core statements calls ``touch_library`` / ``touch_community`` itself.
#
# The numbers live in this process. If Curio ever runs as several worker
# processes, caches built on them also expire after a few minutes (see
# ``recommendation.CACHE_SECONDS``), so other workers catch up shortly.

_lock = threading.Lock()
_library: dict[int, int] = {}
_community = 0
_PENDING = "curio_pending_versions"


def library_version(user_id: int) -> int:
    return _library.get(user_id, 0)


def community_version() -> int:
    return _community


def touch_library(user_id: int) -> None:
    with _lock:
        _library[user_id] = _library.get(user_id, 0) + 1


def touch_community() -> None:
    global _community
    with _lock:
        _community += 1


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
            pending.add(("library", obj.id))
            pending.add(("community", 0))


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


# --- User service -----------------------------------------------------------------------

@dataclass(frozen=True)
class AccountSummary:
    item_count: int
    collection_count: int
    favourite_count: int


def get_user_by_username(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.username) == username.strip().lower()))


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))


def register_user(db: Session, data: UserCreate) -> User:
    """Create a new account; raises ``ConflictError`` for duplicate username/email."""
    if get_user_by_username(db, data.username):
        raise ConflictError("That username is already taken.", field="username")
    if get_user_by_email(db, data.email):
        raise ConflictError("An account with that email already exists.", field="email")

    user = User(
        username=data.username,
        email=data.email,
        display_name=data.display_name,
        password_hash=hash_password(data.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:  # race condition between check and insert
        db.rollback()
        raise ConflictError("That username or email is already registered.") from exc
    db.refresh(user)
    return user


def authenticate(db: Session, identifier: str, password: str) -> User | None:
    """Return the user for a valid username/email + password, else ``None``."""
    identifier = identifier.strip()
    user = get_user_by_email(db, identifier) if "@" in identifier else get_user_by_username(db, identifier)
    if user is None:
        verify_password(password, dummy_hash())  # equalise timing to avoid user enumeration
        return None
    if not verify_password(password, user.password_hash):
        return None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        db.commit()
    return user


def update_profile(db: Session, user: User, data: ProfileUpdate) -> User:
    existing = get_user_by_email(db, data.email)
    if existing is not None and existing.id != user.id:
        raise ConflictError("Another account already uses that email.", field="email")
    user.display_name = data.display_name
    user.email = data.email
    user.bio = data.bio
    db.commit()
    db.refresh(user)
    return user


def change_password(db: Session, user: User, data: PasswordChange) -> None:
    if not verify_password(data.current_password, user.password_hash):
        raise CurioError("Your current password is incorrect.", field="current_password")
    if data.current_password == data.new_password:
        raise CurioError("Choose a password different from your current one.", field="new_password")
    user.password_hash = hash_password(data.new_password)
    db.commit()


def delete_account(db: Session, user: User, password: str) -> None:
    """Permanently delete the account and all of its items, tags and collections."""
    if not verify_password(password, user.password_hash):
        raise CurioError("Password is incorrect; your account was not deleted.", field="delete_password")
    db.delete(user)
    db.commit()


def account_summary(db: Session, user: User) -> AccountSummary:
    """Item, favourite and collection counts in one query."""
    item_count, favourite_count, collection_count = db.execute(
        select(
            select(func.count(Item.id)).where(Item.user_id == user.id).scalar_subquery(),
            select(func.count(Item.id)).where(Item.user_id == user.id, Item.is_favourite.is_(True)).scalar_subquery(),
            select(func.count(Collection.id)).where(Collection.user_id == user.id).scalar_subquery(),
        )
    ).one()
    return AccountSummary(item_count=item_count, collection_count=collection_count, favourite_count=favourite_count)


# --- Item service -----------------------------------------------------------------------

LIKE_ESCAPE = "\\"


def _like_pattern(value: str) -> str:
    """Escape LIKE wildcards so user input is matched literally."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# --- Filtering -----------------------------------------------------------------
@dataclass
class ItemFilters:
    q: str = ""
    media_type: str = ""
    tag: str = ""
    genre: str = ""
    status: str = ""
    favourites_only: bool = False
    min_rating: int | None = None
    collection_id: int | None = None
    sort: str = "recent"
    page: int = 1
    per_page: int = ITEMS_PER_PAGE

    @classmethod
    def from_params(
        cls,
        *,
        q: str = "",
        media_type: str = "",
        tag: str = "",
        genre: str = "",
        status: str = "",
        favourites: str = "",
        rating: str = "",
        sort: str = "",
        page: str = "",
        collection_id: int | None = None,
        per_page: int = ITEMS_PER_PAGE,
    ) -> ItemFilters:
        """Build filters from raw query parameters, discarding invalid values."""
        return cls(
            q=q.strip()[:100],
            media_type=media_type if media_type in MEDIA_TYPE_KEYS else "",
            tag=tag.strip().lower()[:40],
            genre=genre.strip()[:60],
            status=status if status in STATUS_KEYS else "",
            favourites_only=favourites.strip().lower() in {"1", "true", "on", "yes"},
            min_rating=parse_int(rating, minimum=1, maximum=5),
            collection_id=collection_id,
            sort=sort if sort in SORT_OPTIONS else "recent",
            page=parse_int(page) or 1,
            per_page=per_page,
        )

    def as_query(self) -> dict[str, Any]:
        """Current filters as URL query parameters (used for links and pagination)."""
        return {
            "q": self.q,
            "type": self.media_type,
            "tag": self.tag,
            "genre": self.genre,
            "status": self.status,
            "favourites": "1" if self.favourites_only else "",
            "rating": self.min_rating or "",
            "sort": self.sort if self.sort != "recent" else "",
        }

    @property
    def has_filters(self) -> bool:
        return any([self.q, self.media_type, self.tag, self.genre, self.status, self.favourites_only, self.min_rating])


@dataclass
class ItemPage:
    items: list[Item]
    total: int
    page: int
    per_page: int
    pages: int = field(init=False)

    def __post_init__(self) -> None:
        self.pages = max(1, math.ceil(self.total / self.per_page)) if self.per_page else 1


def _filtered_statement(user: User, filters: ItemFilters):
    stmt = select(Item).where(Item.user_id == user.id)

    if filters.q:
        pattern = _like_pattern(filters.q)
        stmt = stmt.where(
            or_(
                Item.title.ilike(pattern, escape=LIKE_ESCAPE),
                Item.creator.ilike(pattern, escape=LIKE_ESCAPE),
                Item.description.ilike(pattern, escape=LIKE_ESCAPE),
                Item.notes.ilike(pattern, escape=LIKE_ESCAPE),
                Item.genres.ilike(pattern, escape=LIKE_ESCAPE),
                Item.tags.any(Tag.name.ilike(pattern, escape=LIKE_ESCAPE)),
            )
        )
    if filters.media_type:
        stmt = stmt.where(Item.media_type == filters.media_type)
    if filters.tag:
        stmt = stmt.where(Item.tags.any(Tag.name == filters.tag))
    if filters.genre:
        # Genres are stored as "A,B,C"; wrap in commas to match whole entries only.
        wrapped = literal(",", String) + func.lower(Item.genres, type_=String) + literal(",", String)
        escaped = _like_pattern(filters.genre.lower())[1:-1]
        stmt = stmt.where(wrapped.like(f"%,{escaped},%", escape=LIKE_ESCAPE))
    if filters.status:
        stmt = stmt.where(Item.status == filters.status)
    if filters.favourites_only:
        stmt = stmt.where(Item.is_favourite.is_(True))
    if filters.min_rating:
        stmt = stmt.where(Item.rating >= filters.min_rating)
    if filters.collection_id is not None:
        stmt = stmt.where(Item.collections.any(Collection.id == filters.collection_id))
    return stmt


_SORTS = {
    "recent": (Item.created_at.desc(), Item.id.desc()),
    "title": (func.lower(Item.title).asc(), Item.id.asc()),
    "rating": (Item.rating.desc().nulls_last(), Item.created_at.desc()),
    "year": (Item.release_year.desc().nulls_last(), func.lower(Item.title).asc()),
}


def _fetch_page(db: Session, stmt, page: int, per_page: int, with_tags: bool) -> tuple[int, list[Item]]:
    """One page of items plus the total number of matches, in a single query (``count(*) OVER ()``)."""
    stmt = stmt.add_columns(func.count().over().label("total")).offset((page - 1) * per_page).limit(per_page)
    if with_tags:
        stmt = stmt.options(selectinload(Item.tags))
    rows = db.execute(stmt).all()
    return (rows[0].total if rows else 0), [row[0] for row in rows]


def list_items(db: Session, user: User, filters: ItemFilters, *, with_tags: bool = True) -> ItemPage:
    """Search, filter, sort and paginate the user's items.

    Item cards don't show tags, so pages pass ``with_tags=False``; the JSON API
    keeps them.
    """
    stmt = _filtered_statement(user, filters).order_by(*_SORTS.get(filters.sort, _SORTS["recent"]))
    page = max(1, filters.page)
    total, items = _fetch_page(db, stmt, page, filters.per_page, with_tags)
    if not items and page > 1:  # past the last page (e.g. after deleting items): show the last one
        total = db.scalar(select(func.count()).select_from(_filtered_statement(user, filters).subquery())) or 0
        page = max(1, math.ceil(total / filters.per_page))
        total, items = _fetch_page(db, stmt, page, filters.per_page, with_tags)
    return ItemPage(items=items, total=total, page=page, per_page=filters.per_page)


def all_items(db: Session, user: User) -> list[Item]:
    stmt = (
        select(Item)
        .where(Item.user_id == user.id)
        .options(selectinload(Item.tags))
        .order_by(Item.media_type, func.lower(Item.title))
    )
    return list(db.scalars(stmt).all())


# --- CRUD ------------------------------------------------------------------------
def get_item(db: Session, user: User, item_id: int) -> Item:
    item = db.get(Item, item_id)
    if item is None or item.user_id != user.id:
        raise NotFoundError("That item doesn't exist or isn't in your library.")
    return item


def get_item_with_tags(db: Session, user: User, item_id: int) -> Item:
    """An item and its tags in one query (item page, edit form)."""
    item = db.execute(
        select(Item).where(Item.id == item_id, Item.user_id == user.id).options(joinedload(Item.tags))
    ).unique().scalar_one_or_none()
    if item is None:
        raise NotFoundError("That item doesn't exist or isn't in your library.")
    return item


def get_or_create_tags(db: Session, user: User, names: Iterable[str]) -> list[Tag]:
    names = [n for n in dict.fromkeys(names) if n]
    if not names:
        return []
    existing = {t.name: t for t in db.scalars(select(Tag).where(Tag.user_id == user.id, Tag.name.in_(names)))}
    tags: list[Tag] = []
    for name in names:
        tag = existing.get(name)
        if tag is None:
            tag = Tag(user_id=user.id, name=name)
            db.add(tag)
            existing[name] = tag
        tags.append(tag)
    return tags


def prune_unused_tags(db: Session, user: User, *, commit: bool = True) -> None:
    db.execute(delete(Tag).where(Tag.user_id == user.id, ~Tag.items.any()).execution_options(synchronize_session=False))
    if commit:
        db.commit()


def _save(db: Session, build: Callable[[], Item]) -> Item:
    """Apply changes with ``build`` and commit.

    If a simultaneous request got there first (e.g. a double-clicked Save that
    links the same collection, or creates the same new tag), the commit fails
    on a unique constraint; the changes are then re-applied once on top of the
    other request's result, which normally succeeds with nothing left to do.
    """
    for attempt in (1, 2):
        try:
            item = build()  # may flush, so the conflict can surface here too
            db.commit()
            return item
        except (IntegrityError, StaleDataError):
            db.rollback()
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def owned_collections(db: Session, user: User, collection_ids: Iterable[int]) -> list[Collection]:
    ids = list(set(collection_ids))
    if not ids:
        return []
    stmt = select(Collection).where(Collection.user_id == user.id, Collection.id.in_(ids))
    return list(db.scalars(stmt).all())


def _assign_collections(db: Session, user: User, item: Item, collection_ids: Iterable[int]) -> None:
    """Set an item's collections and bump ``updated_at`` on every collection that changed."""
    new_collections = owned_collections(db, user, collection_ids)
    changed = {c.id for c in item.collections} ^ {c.id for c in new_collections}
    now = utcnow()
    for collection in [*item.collections, *new_collections]:
        if collection.id in changed:
            collection.updated_at = now
    item.collections = new_collections


def _apply_data(db: Session, user: User, item: Item, data: ItemIn) -> None:
    item.media_type = data.media_type
    item.title = data.title
    item.creator = data.creator
    item.release_year = data.release_year
    item.description = data.description
    item.genres = to_csv(data.genres)
    item.keywords = to_csv(
        merge_unique(data.keywords, extract_keywords(data.title, data.description), limit=MAX_KEYWORDS_PER_ITEM)
    )
    item.image_url = data.image_url
    item.external_source = data.external_source
    item.external_id = data.external_id
    item.external_url = data.external_url
    item.rating = data.rating
    item.is_favourite = data.is_favourite
    item.status = data.status
    item.notes = data.notes
    item.tags = get_or_create_tags(db, user, data.tags)


def create_item(db: Session, user: User, data: ItemIn, collection_ids: Iterable[int] = ()) -> Item:
    collection_ids = list(collection_ids)

    def build() -> Item:
        item = Item(user_id=user.id)
        _apply_data(db, user, item, data)
        _assign_collections(db, user, item, collection_ids)
        db.add(item)
        return item

    return _save(db, build)


def update_item(
    db: Session, user: User, item_id: int, data: ItemIn, collection_ids: Iterable[int] | None = None
) -> Item:
    collection_ids = None if collection_ids is None else list(collection_ids)

    def build() -> Item:
        item = get_item(db, user, item_id)
        _apply_data(db, user, item, data)
        if collection_ids is not None:
            _assign_collections(db, user, item, collection_ids)
        db.flush()
        prune_unused_tags(db, user, commit=False)  # same transaction: one commit instead of two
        return item

    return _save(db, build)


def delete_item(db: Session, user: User, item_id: int) -> str:
    item = get_item(db, user, item_id)
    title = item.title
    db.delete(item)
    db.flush()
    prune_unused_tags(db, user, commit=False)
    db.commit()
    return title


def toggle_favourite(db: Session, user: User, item_id: int) -> Item:
    item = get_item(db, user, item_id)
    item.is_favourite = not item.is_favourite
    db.commit()
    return item


def set_item_collections(db: Session, user: User, item_id: int, collection_ids: Iterable[int]) -> Item:
    collection_ids = list(collection_ids)

    def build() -> Item:
        item = get_item(db, user, item_id)
        _assign_collections(db, user, item, collection_ids)
        return item

    return _save(db, build)


def find_duplicate(db: Session, user: User, media_type: str, title: str, external_id: str | None = None) -> Item | None:
    """Return an existing item that looks like the same title (used to avoid duplicates)."""
    stmt = select(Item).where(Item.user_id == user.id, Item.media_type == media_type)
    if external_id:
        match = db.scalar(stmt.where(Item.external_id == external_id))
        if match:
            return match
    return db.scalar(stmt.where(func.lower(Item.title) == title.strip().lower()))


# --- Facets used by filters and the dashboard ------------------------------------
def library_facets(db: Session, user: User) -> tuple[dict[str, int], list[tuple[str, int]]]:
    """Item counts per media type and per genre, from a single query."""
    types = {key: 0 for key in MEDIA_TYPE_KEYS}
    genres: Counter[str] = Counter()
    for media_type, genre_csv in db.execute(select(Item.media_type, Item.genres).where(Item.user_id == user.id)):
        types[media_type] = types.get(media_type, 0) + 1
        genres.update(g.strip() for g in (genre_csv or "").split(",") if g.strip())
    return types, sorted(genres.items(), key=lambda pair: (-pair[1], pair[0]))


def type_counts(db: Session, user: User) -> dict[str, int]:
    rows = db.execute(
        select(Item.media_type, func.count(Item.id)).where(Item.user_id == user.id).group_by(Item.media_type)
    ).all()
    counts = {key: 0 for key in MEDIA_TYPE_KEYS}
    counts.update({media_type: count for media_type, count in rows})
    return counts


def tag_counts(db: Session, user: User) -> list[tuple[str, int]]:
    stmt = (
        select(Tag.name, func.count(item_tags.c.item_id))
        .join(item_tags, item_tags.c.tag_id == Tag.id)
        .where(Tag.user_id == user.id)
        .group_by(Tag.name)
        .order_by(func.count(item_tags.c.item_id).desc(), Tag.name)
    )
    return [(name, count) for name, count in db.execute(stmt).all()]


def genre_counts(db: Session, user: User) -> list[tuple[str, int]]:
    counter: Counter[str] = Counter()
    for (genres,) in db.execute(select(Item.genres).where(Item.user_id == user.id)).all():
        counter.update(g.strip() for g in (genres or "").split(",") if g.strip())
    return sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))


# --- Collection service -----------------------------------------------------------------
# Collection management: create, rename, delete and organise items.
#
# Duplicate protection
# --------------------
# * **Names** - a user can't have two collections whose names differ only by case or
#   spacing ("Movies", "movies", "MOVIES", "Movies  "). Names are compared through
#   ``Collection.name_key`` and the unique index ``uq_collections_user_name_key``
#   backs the check up, so two simultaneous requests can't both succeed. Different
#   users may use the same name.
# * **Membership** - an item can be in a collection only once (composite primary
#   key on ``collection_items``). Adding uses ``INSERT ... ON CONFLICT DO NOTHING``,
#   so repeated clicks and simultaneous requests are harmless. The same item may
#   belong to any number of *different* collections.

MOSAIC_SIZE = 4


@dataclass
class AddItemsResult:
    """What happened when items were added to a collection."""

    added: list[str] = field(default_factory=list)  # titles now in the collection
    already: list[str] = field(default_factory=list)  # titles that were in it already

    def message(self, collection_name: str) -> tuple[str, str]:
        """A friendly (message, category) pair for a flash message."""
        if not self.added and not self.already:
            return "Choose at least one item to add.", "info"
        if not self.added:
            if len(self.already) == 1:
                return f"“{self.already[0]}” is already in {collection_name}.", "info"
            return f"Those {len(self.already)} items are already in {collection_name}.", "info"
        if len(self.added) == 1:
            text = f"Added “{self.added[0]}” to {collection_name}."
        else:
            text = f"Added {len(self.added)} items to {collection_name}."
        if self.already:
            skipped = len(self.already)
            text += f" {skipped} {'was' if skipped == 1 else 'were'} already in it."
        return text, "success"


# --- Reading ---------------------------------------------------------------------
def collection_overview(
    db: Session,
    user: User,
    *,
    covers: bool = False,
    member_of: int | None = None,
    only_id: int | None = None,
) -> list[Collection]:
    """The user's collections in name order, each annotated with its item count.

    One query instead of loading every item of every collection:

    * ``covers=True`` also fetches up to four cover images per collection (mosaics).
    * ``member_of=<item id>`` sets ``collection.has_item`` for that item.
    * ``only_id=<collection id>`` limits the result to that collection.
    """
    sizes = (
        select(collection_items.c.collection_id, func.count().label("size"))
        .join(Collection, Collection.id == collection_items.c.collection_id)
        .where(Collection.user_id == user.id)
        .group_by(collection_items.c.collection_id)
        .subquery()
    )
    columns = [Collection, func.coalesce(sizes.c.size, 0)]
    stmt = select(*columns).outerjoin(sizes, sizes.c.collection_id == Collection.id)

    if member_of is not None:
        membership = exists().where(
            collection_items.c.collection_id == Collection.id, collection_items.c.item_id == member_of
        )
        stmt = stmt.add_columns(membership)
    if covers:
        ranked = (
            select(
                collection_items.c.collection_id,
                Item.image_url,
                func.row_number()
                .over(partition_by=collection_items.c.collection_id, order_by=(func.lower(Item.title), Item.id))
                .label("position"),
            )
            .join(Item, Item.id == collection_items.c.item_id)
            .where(Item.user_id == user.id, Item.image_url.is_not(None), Item.image_url != "")
            .subquery()
        )
        stmt = stmt.add_columns(ranked.c.image_url).outerjoin(
            ranked, (ranked.c.collection_id == Collection.id) & (ranked.c.position <= MOSAIC_SIZE)
        )
        stmt = stmt.order_by(func.lower(Collection.name), Collection.id, ranked.c.position)
    else:
        stmt = stmt.order_by(func.lower(Collection.name), Collection.id)

    stmt = stmt.where(Collection.user_id == user.id)
    if only_id is not None:
        stmt = stmt.where(Collection.id == only_id)
    collections: dict[int, Collection] = {}
    for row in db.execute(stmt).all():
        collection, size = row[0], row[1]
        if collection.id not in collections:
            collection.annotate(item_count=size, cover_images=[] if covers else None)
            if member_of is not None:
                collection.has_item = bool(row[2])
            collections[collection.id] = collection
        if covers and row[-1]:
            collection.cover_images.append(row[-1])
    return list(collections.values())


def list_collections(db: Session, user: User) -> list[Collection]:
    """Collections with item counts and mosaic covers (collections page, API)."""
    return collection_overview(db, user, covers=True)


def collection_sizes(db: Session, user: User, limit: int | None = 5) -> list[tuple[Collection, int]]:
    """The user's largest collections with their item counts (for the dashboard)."""
    ranked = sorted(collection_overview(db, user), key=lambda c: (-c.item_count, c.name.lower()))
    return [(c, c.item_count) for c in (ranked if limit is None else ranked[:limit])]


def get_collection(db: Session, user: User, collection_id: int) -> Collection:
    collection = db.get(Collection, collection_id)
    if collection is None or collection.user_id != user.id:
        raise NotFoundError("That collection doesn't exist or doesn't belong to you.")
    return collection


def get_collection_summary(db: Session, user: User, collection_id: int) -> Collection:
    """One collection with its item count and mosaic covers, in a single query (collection page)."""
    found = collection_overview(db, user, covers=True, only_id=collection_id)
    if not found:
        raise NotFoundError("That collection doesn't exist or doesn't belong to you.")
    return found[0]


def get_collection_with_items(db: Session, user: User, collection_id: int) -> Collection:
    """A collection with its items and their tags loaded up front (PDF export: no query per item)."""
    collection = db.scalar(
        select(Collection)
        .where(Collection.id == collection_id, Collection.user_id == user.id)
        .options(selectinload(Collection.items).selectinload(Item.tags))
    )
    if collection is None:
        raise NotFoundError("That collection doesn't exist or doesn't belong to you.")
    return collection


def sorted_items(collection: Collection) -> list[Item]:
    """Items of a collection ordered by type, then title (used for pages and PDFs)."""
    return sorted(collection.items, key=lambda i: (i.media_type, i.title.lower()))


def items_not_in_collection(db: Session, user: User, collection: Collection) -> list[Item]:
    """Library items that could be added (only the columns the picker shows)."""
    in_collection = exists().where(
        collection_items.c.collection_id == collection.id, collection_items.c.item_id == Item.id
    )
    stmt = (
        select(Item)
        .options(load_only(Item.id, Item.media_type, Item.title, Item.creator, Item.image_url))
        .where(Item.user_id == user.id, ~in_collection)
        .order_by(func.lower(Item.title), Item.id)
    )
    return list(db.scalars(stmt).all())


# --- Names -------------------------------------------------------------------------
def find_by_name(db: Session, user: User, name: str, exclude_id: int | None = None) -> Collection | None:
    """The user's collection whose name matches ``name`` ignoring case and spacing."""
    stmt = select(Collection).where(Collection.user_id == user.id, Collection.name_key == collection_name_key(name))
    if exclude_id is not None:
        stmt = stmt.where(Collection.id != exclude_id)
    return db.scalar(stmt)


def _duplicate_error(existing_name: str) -> ConflictError:
    return ConflictError(
        f"You already have a collection called “{existing_name}”. Choose a different name.", field="name"
    )


def _ensure_unique_name(db: Session, user: User, name: str, exclude_id: int | None = None) -> None:
    existing = find_by_name(db, user, name, exclude_id)
    if existing is not None:
        raise _duplicate_error(existing.name)


def _commit_unique(db: Session, name: str) -> None:
    """Commit; a simultaneous request that created the same name first loses with a friendly error."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _duplicate_error(name) from exc


def create_collection(db: Session, user: User, data: CollectionIn) -> Collection:
    _ensure_unique_name(db, user, data.name)
    collection = Collection(user_id=user.id, name=data.name, description=data.description)
    db.add(collection)
    _commit_unique(db, data.name)
    return collection


def update_collection(db: Session, user: User, collection_id: int, data: CollectionIn) -> Collection:
    collection = get_collection(db, user, collection_id)
    _ensure_unique_name(db, user, data.name, exclude_id=collection.id)
    collection.name = data.name
    collection.description = data.description
    _commit_unique(db, data.name)
    return collection


def delete_collection(db: Session, user: User, collection_id: int) -> str:
    """Delete a collection. Items stay in the library; only the grouping is removed."""
    collection = get_collection(db, user, collection_id)
    name = collection.name
    db.delete(collection)
    db.commit()
    return name


# --- Membership ---------------------------------------------------------------------
def _insert_memberships(db: Session, collection_id: int, item_ids: list[int]) -> set[int]:
    """Insert (collection, item) rows, skipping any that exist. Returns the ids actually inserted."""
    if not item_ids:
        return set()
    now = utcnow()
    rows = [{"collection_id": collection_id, "item_id": item_id, "added_at": now} for item_id in item_ids]
    dialect = db.get_bind().dialect
    if dialect.name in ("postgresql", "sqlite") and dialect.insert_returning:
        dialect_insert = postgresql_insert if dialect.name == "postgresql" else sqlite_insert
        stmt = (
            dialect_insert(collection_items)
            .values(rows)
            .on_conflict_do_nothing()
            .returning(collection_items.c.item_id)
        )
        return set(db.scalars(stmt).all())
    inserted: set[int] = set()  # other databases: one savepoint per row
    for row in rows:
        try:
            with db.begin_nested():
                db.execute(insert(collection_items).values(**row))
            inserted.add(row["item_id"])
        except IntegrityError:
            pass
    return inserted


def add_items(db: Session, user: User, collection_id: int, item_ids: Iterable[int]) -> AddItemsResult:
    """Add the user's items to a collection; items already in it are reported, never duplicated."""
    collection = get_collection(db, user, collection_id)
    wanted = list(dict.fromkeys(item_ids))
    if not wanted:
        return AddItemsResult()
    titles = dict(db.execute(select(Item.id, Item.title).where(Item.user_id == user.id, Item.id.in_(wanted))).all())
    owned = [item_id for item_id in wanted if item_id in titles]
    inserted = _insert_memberships(db, collection.id, owned)
    if inserted:
        collection.updated_at = utcnow()
    db.commit()
    if inserted and collection.is_shared:
        touch_community()
    db.expire(collection, ["items"])  # the relationship no longer matches the table
    return AddItemsResult(
        added=[titles[i] for i in owned if i in inserted],
        already=[titles[i] for i in owned if i not in inserted],
    )


def remove_item(db: Session, user: User, collection_id: int, item_id: int) -> str:
    collection = get_collection(db, user, collection_id)
    title = db.scalar(select(Item.title).where(Item.id == item_id, Item.user_id == user.id))
    removed = db.execute(
        delete(collection_items).where(
            collection_items.c.collection_id == collection.id, collection_items.c.item_id == item_id
        )
    ).rowcount
    if not title or not removed:
        db.rollback()
        raise NotFoundError("That item isn't in this collection.")
    collection.updated_at = utcnow()
    db.commit()
    if collection.is_shared:
        touch_community()
    db.expire(collection, ["items"])
    return title


# --- Sharing service --------------------------------------------------------------------
# Public, read-only share links for collections.
#
# A shared collection gets a random 24-character URL-safe token
# (``secrets.token_urlsafe(18)``, ~144 bits of entropy), so links cannot be
# guessed. Turning sharing off deletes the token, which immediately revokes the
# old link; sharing again issues a brand-new token.

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def enable_sharing(db: Session, user: User, collection_id: int) -> Collection:
    collection = get_collection(db, user, collection_id)
    if not collection.share_token:
        collection.share_token = generate_token(18)
        collection.shared_at = utcnow()
        db.commit()
        db.refresh(collection)
    return collection


def disable_sharing(db: Session, user: User, collection_id: int) -> Collection:
    collection = get_collection(db, user, collection_id)
    collection.share_token = None
    collection.shared_at = None
    db.commit()
    db.refresh(collection)
    return collection


def get_shared_collection(db: Session, token: str) -> Collection:
    """Look up a collection by its public token (no authentication)."""
    not_found = NotFoundError("This shared collection link is invalid or sharing has been turned off.")
    if not _TOKEN_RE.fullmatch(token or ""):
        raise not_found
    stmt = (
        select(Collection)
        .where(Collection.share_token == token)
        # Shared pages and PDFs never show tags, so only the items and the owner are loaded.
        .options(selectinload(Collection.items), joinedload(Collection.owner))
    )
    collection = db.scalar(stmt)
    if collection is None:
        raise not_found
    return collection


# --- Cover service ----------------------------------------------------------------------
# Automatic cover art for items and recommendations that have no image.
#
# Covers come from the same providers as the metadata lookup (Google Books,
# TMDB, iTunes). A result is only accepted when its title matches, so a wrong
# cover is less likely than a missing one. Lookups are cached in memory (misses
# too), and covers found for library items are saved to the database, so each
# title is looked up at most once.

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
    if not get_settings().auto_covers or media_type not in clients.SOURCE_FOR_TYPE or not _norm(title):
        return None
    if media_type in ("movie", "tv") and not clients.lookup_availability()[media_type]:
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
        match = _best_match(clients.search(media_type, query, limit=10), title, creator, year)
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
    item = get_item(db, user, item_id)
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


# --- Chart utils ------------------------------------------------------------------------

def axis_ticks(max_value: int) -> list[int]:
    """Clean integer y-axis ticks starting at 0 that cover ``max_value``.

    Picks 3-5 intervals with a 1/2/2.5/5 x 10^n step and keeps the lowest top,
    so bars use as much of the plot height as possible:
    ``axis_ticks(7) -> [0, 2, 4, 6, 8]``, ``axis_ticks(12) -> [0, 5, 10, 15]``.
    """
    if max_value <= 0:
        return [0, 1]
    if max_value <= 4:
        return list(range(max_value + 1))
    best: tuple[float, float, int] | None = None
    for intervals in (3, 4, 5):
        raw = max_value / intervals
        magnitude = 10 ** math.floor(math.log10(raw))
        step = next(
            m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw and float(m * magnitude).is_integer()
        )
        top = step * intervals
        if best is None or top < best[0]:
            best = (top, step, intervals)
    assert best is not None
    _, step, intervals = best
    return [int(step * i) for i in range(intervals + 1)]


def percentages(values: Sequence[int]) -> list[int]:
    """Whole-number shares that always add up to exactly 100 (largest-remainder method)."""
    total = sum(values)
    if total <= 0:
        return [0] * len(values)
    raw = [value * 100 / total for value in values]
    shares = [math.floor(r) for r in raw]
    leftover = 100 - sum(shares)
    by_remainder = sorted(range(len(values)), key=lambda i: raw[i] - shares[i], reverse=True)
    for index in by_remainder[:leftover]:
        shares[index] += 1
    return shares


def share_of(part: int, whole: int) -> int:
    """Rounded percentage of ``part`` in ``whole`` (0 when the whole is empty)."""
    return round(100 * part / whole) if whole > 0 else 0


# --- Stats service ----------------------------------------------------------------------

ACTIVITY_MONTHS = 6
RECENT_LIMIT = 12
IN_PROGRESS_LIMIT = 6
TOP_RATED_LIMIT = 5


@dataclass(frozen=True)
class Segment:
    """One part of a whole (a media type or a status) with its share of the total."""

    key: str
    label: str
    count: int
    share: int  # whole-number percentage; all shares of one whole add up to 100


@dataclass(frozen=True)
class MonthBucket:
    key: str  # "2026-11"
    label: str  # "Nov"
    long_label: str  # "November 2026"
    count: int
    is_current: bool


@dataclass
class DashboardStats:
    total_items: int
    type_counts: dict[str, int]
    type_segments: list[Segment]
    favourites_count: int
    rated_count: int
    average_rating: float | None
    collections_count: int
    shared_collections_count: int
    tags_count: int
    added_last_30_days: int
    added_this_month: int
    status_counts: dict[str, int]
    status_rows: list[Segment]  # all statuses (list beside the bar)
    status_segments: list[Segment]  # non-empty statuses (the bar itself)
    rating_distribution: dict[int, int]
    top_genres: list[tuple[str, int]]
    top_tags: list[tuple[str, int]]
    activity: list[MonthBucket]
    activity_ticks: list[int]
    collections_overview: list[tuple[Collection, int]] = field(default_factory=list)
    recent_items: list[Item] = field(default_factory=list)  # 5 newest (JSON API)
    top_rated: list[Item] = field(default_factory=list)
    recent_list: list[Item] = field(default_factory=list)  # 12 newest ("Recently added" row)
    in_progress: list[Item] = field(default_factory=list)  # 6 newest in progress ("Continue")

    @property
    def favourite_share(self) -> int:
        return share_of(self.favourites_count, self.total_items)

    @property
    def rated_share(self) -> int:
        return share_of(self.rated_count, self.total_items)

    @property
    def completed_share(self) -> int:
        return share_of(self.status_counts.get("completed", 0), self.total_items)

    @property
    def max_genre_count(self) -> int:
        return max((count for _, count in self.top_genres), default=0) or 1

    @property
    def max_rating_count(self) -> int:
        return max(self.rating_distribution.values(), default=0) or 1

    @property
    def max_collection_count(self) -> int:
        return max((count for _, count in self.collections_overview), default=0) or 1

    @property
    def activity_top(self) -> int:
        return self.activity_ticks[-1] or 1


def _segments(labels: dict[str, str], counts: dict[str, int]) -> list[Segment]:
    """Every part in a fixed order (so each part keeps its colour), zeros included."""
    keys = list(labels)
    shares = percentages([counts.get(key, 0) for key in keys])
    return [Segment(key, labels[key], counts.get(key, 0), share) for key, share in zip(keys, shares, strict=True)]


def _non_empty(segments: list[Segment]) -> list[Segment]:
    """Parts drawn in a segmented bar: a part at zero draws nothing."""
    return [segment for segment in segments if segment.count > 0]


def _month_keys(now: datetime, months: int) -> list[tuple[int, int]]:
    """(year, month) pairs for the last ``months`` months, oldest first, ending with ``now``'s month."""
    year, month = now.year, now.month
    keys: list[tuple[int, int]] = []
    for _ in range(months):
        keys.append((year, month))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return list(reversed(keys))


def _activity(created: list[datetime], now: datetime) -> list[MonthBucket]:
    months = _month_keys(now, ACTIVITY_MONTHS)
    counts: dict[tuple[int, int], int] = {key: 0 for key in months}
    for timestamp in created:
        key = (timestamp.year, timestamp.month)
        if key in counts:
            counts[key] += 1
    buckets = []
    for year, month in months:
        sample = datetime(year, month, 1)
        buckets.append(
            MonthBucket(
                key=f"{year}-{month:02d}",
                label=sample.strftime("%b"),
                long_label=sample.strftime("%B %Y"),
                count=counts[(year, month)],
                is_current=(year, month) == (now.year, now.month),
            )
        )
    return buckets


def _tag_counts(db: Session, user: User) -> list[tuple[str, int]]:
    """Every tag of the user with its number of items (unused tags included, with 0)."""
    stmt = (
        select(Tag.name, func.count(item_tags.c.item_id))
        .outerjoin(item_tags, item_tags.c.tag_id == Tag.id)
        .where(Tag.user_id == user.id)
        .group_by(Tag.id, Tag.name)
    )
    return sorted(db.execute(stmt).all(), key=lambda pair: (-pair[1], pair[0]))


def get_dashboard_stats(db: Session, user: User) -> DashboardStats:
    """Everything the overview shows, in four queries.

    One query reads a few small columns of every item and the counts, shares,
    rating spread, activity and genres are worked out from it; a second loads the
    items the page shows (recent, in progress, top rated); then collections and
    tags with their counts.
    """
    now = utcnow()
    rows = db.execute(
        select(
            Item.id, Item.media_type, Item.status, Item.rating, Item.is_favourite,
            Item.created_at, Item.updated_at, Item.genres,
        ).where(Item.user_id == user.id)
    ).all()

    type_counts = {key: 0 for key in MEDIA_TYPE_KEYS}
    status_counts = {key: 0 for key in STATUS_KEYS}
    rating_distribution = {star: 0 for star in range(5, 0, -1)}
    genres: Counter[str] = Counter()
    favourites = added_last_30_days = rating_total = 0
    month_cutoff = now - timedelta(days=30)
    for row in rows:
        type_counts[row.media_type] = type_counts.get(row.media_type, 0) + 1
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
        if row.rating:
            rating_distribution[row.rating] = rating_distribution.get(row.rating, 0) + 1
            rating_total += row.rating
        favourites += bool(row.is_favourite)
        added_last_30_days += row.created_at >= month_cutoff
        genres.update(g.strip() for g in (row.genres or "").split(",") if g.strip())

    newest_first = sorted(rows, key=lambda r: (r.created_at, r.id), reverse=True)
    recent_ids = [r.id for r in newest_first[:RECENT_LIMIT]]
    in_progress_ids = [r.id for r in newest_first if r.status == "in_progress"][:IN_PROGRESS_LIMIT]
    top_rated_ids = [
        r.id for r in sorted(
            (r for r in rows if r.rating), key=lambda r: (r.rating, r.is_favourite, r.updated_at), reverse=True
        )[:TOP_RATED_LIMIT]
    ]
    wanted = set(recent_ids) | set(in_progress_ids) | set(top_rated_ids)
    by_id = {item.id: item for item in db.scalars(select(Item).where(Item.id.in_(wanted)))} if wanted else {}

    rated = sum(rating_distribution.values())
    activity = _activity([r.created_at for r in rows], now)
    collections = collection_sizes(db, user, limit=None)
    tags = _tag_counts(db, user)
    status_rows = _segments(STATUSES, status_counts)
    return DashboardStats(
        total_items=len(rows),
        type_counts=type_counts,
        type_segments=_non_empty(_segments({k: v["plural"] for k, v in MEDIA_TYPES.items()}, type_counts)),
        favourites_count=favourites,
        rated_count=rated,
        average_rating=round(rating_total / rated, 1) if rated else None,
        collections_count=len(collections),
        shared_collections_count=sum(1 for collection, _ in collections if collection.is_shared),
        tags_count=len(tags),
        added_last_30_days=added_last_30_days,
        added_this_month=activity[-1].count,
        status_counts=status_counts,
        status_rows=status_rows,
        status_segments=_non_empty(status_rows),
        rating_distribution=rating_distribution,
        top_genres=sorted(genres.items(), key=lambda pair: (-pair[1], pair[0]))[:6],
        top_tags=[(name, count) for name, count in tags if count][:12],
        activity=activity,
        activity_ticks=axis_ticks(max((bucket.count for bucket in activity), default=0)),
        collections_overview=collections[:5],
        # "if i in by_id": an item deleted between the two queries is simply left out.
        recent_items=[by_id[i] for i in recent_ids[:5] if i in by_id],
        top_rated=[by_id[i] for i in top_rated_ids if i in by_id],
        recent_list=[by_id[i] for i in recent_ids if i in by_id],
        in_progress=[by_id[i] for i in in_progress_ids if i in by_id],
    )


# --- Pdf export -------------------------------------------------------------------------
# PDF export of collections and libraries using ReportLab, styled like the web app.
#
# The look mirrors the design system in frontend/static/css/curio.css:
#
# * page one opens with a deep emerald band: soft glows, the Curio mark, a Fraunces display title
#   (with a gold italic accent word), a fan of artwork tiles, statistics and a type-mix bar;
# * items follow on warm ivory pages as artwork cards in two columns, grouped by type, with gold
#   stars, status pills (your own exports only) and a terracotta heart for favourites;
# * personal notes (your own exports only) close the document.
#
# Headings use Fraunces, bundled in app/assets/fonts under the SIL Open Font License; if those files
# are missing the export falls back to the built-in Times. Body text uses the built-in Helvetica,
# which covers Latin-1/Windows-1252. Item titles and creators outside that range switch to Fraunces,
# which also covers Latin Extended; scripts neither font covers (e.g. Chinese, Arabic) are not
# rendered correctly - a documented limitation.
#
# Covers are real thumbnails where possible (see app/clients/clients.py: downloaded only from the
# providers' image servers, cropped like the web's covers, cached). Items without one, or whose cover
# could not be downloaded, get a drawn tile in their type's colours with the title's initial, like the
# web's placeholder.

logger = logging.getLogger(__name__)

# --- Palette: mirrors the tokens in frontend/static/css/curio.css -----------------------------------
EMERALD_850 = HexColor("#0d2a1f")  # deep band
EMERALD_700 = HexColor("#154431")  # band glow
NIGHT_TEXT = HexColor("#f6f1e6")
NIGHT_MUTED = HexColor("#b9bdb2")  # --night-muted (74% cream) mixed onto the band: at least 5.7:1 everywhere
NIGHT_GLASS = HexColor("#1b372c")  # white at 6% on the band
NIGHT_LINE = HexColor("#2f483e")  # white at 14% on the band
GOLD_300 = HexColor("#e3c27a")
GOLD_GLOW = HexColor("#e8c983")
GOLD_GLOW_DIM = HexColor("#233a29")  # gold glow at 10% on the band
GOLD_600 = HexColor("#a27a26")  # --star
IVORY_0 = HexColor("#fffdf9")  # cards
IVORY_50 = HexColor("#fbf8f2")  # page
LINE = HexColor("#ebe4d6")
LINE_STRONG = HexColor("#ddd3c1")
INK_900 = HexColor("#1e211d")
INK_800 = HexColor("#2b2f2a")
INK_500 = HexColor("#5f655c")
INK_300 = HexColor("#b6b9b0")
SAGE_700 = HexColor("#4f6449")
TERRA_600 = HexColor("#b0502b")
BLACK = Color(0, 0, 0)
WHITE = Color(1, 1, 1)

# Artwork placeholders (top colour, bottom colour, letter colour): the web's .cover[data-type] gradients.
ART = {
    "book": (HexColor("#3d7259"), HexColor("#142e22"), NIGHT_TEXT),
    "movie": (HexColor("#424840"), HexColor("#161815"), NIGHT_TEXT),
    "tv": (HexColor("#849679"), HexColor("#4f6449"), NIGHT_TEXT),
    "song": (HexColor("#c75f3c"), HexColor("#96401f"), NIGHT_TEXT),
    "album": (HexColor("#bf9238"), HexColor("#6b4e14"), NIGHT_TEXT),
    "other": (HexColor("#d8cdb7"), HexColor("#b6a684"), INK_900),
}
# Chart series colours (--series-*), validated for colour-vision deficiency; used by the mix bar.
SERIES = {
    "book": HexColor("#2e7d4f"),
    "movie": HexColor("#c48a1a"),
    "tv": HexColor("#2f6fa8"),
    "song": HexColor("#c4573a"),
    "album": HexColor("#7b5ea7"),
    "other": HexColor("#8a8f2a"),
}
# Status pills (background, text, outline): the web's .status-pill[data-status].
STATUS_PILL = {
    "wishlist": (HexColor("#faf5e8"), HexColor("#6b4e14"), HexColor("#ecdcb3")),
    "in_progress": (HexColor("#f0f5f1"), HexColor("#214a37"), HexColor("#c3d7ca")),
    "completed": (HexColor("#e9eee3"), HexColor("#4f6449"), None),
}

LOGO = ImageReader(BytesIO(IMAGES["logo-mark.png"]))
LOGO_RATIO = 171 / 160
FONT_FILE = APP_DIR / "assets" / "fonts" / "fonts.json"

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 18 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
BOTTOM_MARGIN = 20 * mm
RUNNING_HEADER = 13 * mm
COLUMN_GAP = 4 * mm
ROW_GAP = 3.2 * mm


def _register_display_fonts() -> tuple[str, str]:
    """Register Fraunces for headings; fall back to the built-in Times if the files are missing."""
    try:
        fonts = json.loads(FONT_FILE.read_text(encoding="utf-8"))
        for name in ("Fraunces-SemiBold", "Fraunces-SemiBoldItalic"):
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, BytesIO(b64decode(fonts[f"{name}.ttf"]))))
        return "Fraunces-SemiBold", "Fraunces-SemiBoldItalic"
    except Exception:  # pragma: no cover - a deployment without the font files
        logger.warning("Fraunces fonts not found in %s; PDF headings use Times instead", FONT_FILE)
        return "Times-Bold", "Times-BoldItalic"


DISPLAY, DISPLAY_ITALIC = _register_display_fonts()
SANS, SANS_BOLD = "Helvetica", "Helvetica-Bold"


# --- Small helpers ---------------------------------------------------------------------------------
def _text(value: str | None) -> str:
    """Escape user text for ReportLab's mini-HTML and keep line breaks."""
    return escape(value or "").replace("\n", "<br/>")


def safe_filename(name: str, default: str = "collection") -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-").lower()
    return f"curio-{slug or default}.pdf"


def _type_name(media_type: str, count: int) -> str:
    meta = MEDIA_TYPES.get(media_type, MEDIA_TYPES["other"])
    return meta["label"] if count == 1 else meta["plural"]


def _in_latin1(text: str) -> bool:
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def _display_has(char: str) -> bool:
    font = pdfmetrics.getFont(DISPLAY)
    face = getattr(font, "face", None)
    return ord(char) in face.charToGlyph if face is not None else _in_latin1(char)


def _item_font(text: str, bold: bool = False) -> str:
    """Helvetica for item text, or Fraunces when the text has letters Helvetica cannot show."""
    if _in_latin1(text):
        return SANS_BOLD if bold else SANS
    return DISPLAY


def _fit(text: str, font: str, size: float, width: float, char_space: float = 0) -> str:
    """Shorten text with an ellipsis so it fits on one line (``char_space``: extra tracking per letter)."""

    def measure(value: str) -> float:
        return pdfmetrics.stringWidth(value, font, size) + char_space * len(value)

    if measure(text) <= width:
        return text
    while text and measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip(" ,·-") + "…"


def _wrap(text: str, font: str, size: float, width: float, max_lines: int) -> list[str]:
    """Wrap text to at most ``max_lines`` lines, breaking words too long for a line, ending in an ellipsis."""
    lines: list[str] = []
    for line in simpleSplit(text, font, size, width) or [""]:
        while len(line) > 1 and pdfmetrics.stringWidth(line, font, size) > width:
            cut = len(line) - 1
            while cut > 1 and pdfmetrics.stringWidth(line[:cut], font, size) > width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [_fit(" ".join(lines[max_lines - 1:]), font, size, width)]
    return lines


def _fit_size(text: str, font: str, size: float, width: float, minimum: float) -> float:
    """The largest font size, down to ``minimum``, at which text fits on one line."""
    while size > minimum and pdfmetrics.stringWidth(text, font, size) > width:
        size -= 0.5
    return size


def _initial(item: Item) -> str:
    for char in item.title:
        if char.isalnum() and _display_has(char.upper()):
            return char.upper()
    return MEDIA_TYPES.get(item.media_type, MEDIA_TYPES["other"])["label"][0]


def _art_size(media_type: str, width: float) -> tuple[float, float]:
    """Square artwork for music, portrait 2:3 covers and posters for everything else (as on the web)."""
    return (width, width) if media_type in SQUARE_ARTWORK_TYPES else (width, width * clients.PORTRAIT)


Covers = dict[tuple[str, bool], bytes]


def _cover_key(item: Item) -> tuple[str, bool]:
    return item.image_url or "", item.media_type in SQUARE_ARTWORK_TYPES


def _cover_for(covers: Covers, item: Item) -> bytes | None:
    return covers.get(_cover_key(item)) if item.image_url else None


def _clip_round_rect(c: Canvas, x: float, y: float, w: float, h: float, r: float) -> None:
    path = c.beginPath()
    path.roundRect(x, y, w, h, r)
    c.clipPath(path, stroke=0, fill=0)


def _draw_art(c: Canvas, item: Item, x: float, y: float, w: float, h: float, letter_size: float,
              cover: bytes | None = None) -> None:
    """The item's cover thumbnail, or a drawn tile: the type's gradient, a spine for books, the title's initial."""
    radius = min(w, h) * 0.09
    if cover:
        c.saveState()
        _clip_round_rect(c, x, y, w, h, radius)
        c.drawImage(ImageReader(BytesIO(cover)), x, y, width=w, height=h)
        c.restoreState()
        c.saveState()
        c.setStrokeColor(BLACK)
        c.setStrokeAlpha(0.12)
        c.setLineWidth(0.5)
        c.roundRect(x + 0.25, y + 0.25, w - 0.5, h - 0.5, radius, stroke=1, fill=0)
        c.restoreState()
        return
    top, bottom, ink = ART.get(item.media_type, ART["other"])
    c.saveState()
    _clip_round_rect(c, x, y, w, h, radius)
    c.linearGradient(x, y + h, x + w * 0.4, y, (top, bottom), extend=True)
    if item.media_type == "book":
        c.setFillColor(BLACK)
        c.setFillAlpha(0.2)
        c.rect(x, y, w * 0.075, h, stroke=0, fill=1)
        c.setFillColor(WHITE)
        c.setFillAlpha(0.14)
        c.rect(x + w * 0.075, y, 0.35, h, stroke=0, fill=1)
    c.restoreState()
    c.saveState()
    c.setStrokeColor(WHITE)
    c.setStrokeAlpha(0.14)
    c.setLineWidth(0.5)
    c.roundRect(x + 0.25, y + 0.25, w - 0.5, h - 0.5, radius, stroke=1, fill=0)
    c.setFillColor(ink)
    c.setFillAlpha(0.92)
    c.setFont(DISPLAY_ITALIC, letter_size)
    c.drawString(x + w * 0.16, y + h * 0.1, _initial(item))
    c.restoreState()


def _star(c: Canvas, cx: float, cy: float, radius: float, filled: bool) -> None:
    path = c.beginPath()
    for point in range(10):
        angle = math.pi / 2 + point * math.pi / 5
        reach = radius if point % 2 == 0 else radius * 0.45
        px, py = cx + reach * math.cos(angle), cy + reach * math.sin(angle)
        path.moveTo(px, py) if point == 0 else path.lineTo(px, py)
    path.close()
    if filled:
        c.setFillColor(GOLD_600)
        c.drawPath(path, stroke=0, fill=1)
    else:
        c.setStrokeColor(INK_300)
        c.setLineWidth(0.55)
        c.setLineJoin(1)
        c.drawPath(path, stroke=1, fill=0)


def _heart(c: Canvas, cx: float, cy: float, size: float, colour: Color) -> None:
    """A filled heart drawn from two circles and a point (no icon font needed)."""
    lobe = size * 0.27
    c.saveState()
    c.setFillColor(colour)
    for side in (-1, 1):
        c.circle(cx + side * size * 0.235, cy + size * 0.13, lobe, stroke=0, fill=1)
    path = c.beginPath()
    path.moveTo(cx - size * 0.485, cy + size * 0.07)
    path.lineTo(cx, cy - size * 0.45)
    path.lineTo(cx + size * 0.485, cy + size * 0.07)
    path.lineTo(cx, cy + size * 0.2)
    path.close()
    c.drawPath(path, stroke=0, fill=1)
    c.restoreState()


def _pill(c: Canvas, x: float, cy: float, status: str) -> float:
    """A status pill whose left edge is at x; returns its width."""
    label = STATUSES.get(status, status)
    background, ink, outline = STATUS_PILL.get(status, STATUS_PILL["completed"])
    size, height = 6.3, 4.2 * mm
    width = 1.6 * mm + 1.1 * mm + 1.1 * mm + pdfmetrics.stringWidth(label, SANS_BOLD, size) + 1.8 * mm
    c.saveState()
    c.setFillColor(background)
    if outline is not None:
        c.setStrokeColor(outline)
        c.setLineWidth(0.5)
    c.roundRect(x, cy - height / 2, width, height, height / 2, stroke=1 if outline is not None else 0, fill=1)
    c.setFillColor(ink)
    c.circle(x + 1.6 * mm + 0.55 * mm, cy, 0.55 * mm, stroke=0, fill=1)
    c.setFont(SANS_BOLD, size)
    c.drawString(x + 1.6 * mm + 2.2 * mm, cy - size * 0.35, label)
    c.restoreState()
    return width


# --- Flowables -------------------------------------------------------------------------------------
class _CoverBand(Flowable):
    """The deep emerald opening band on page one; it bleeds to the page edges."""

    TOP = 12 * mm
    BRAND = 8 * mm
    BOTTOM = 11 * mm
    STATS = 18.5 * mm

    def __init__(self, *, eyebrow: str, title: str, accent: str | None, description: str | None,
                 items: Sequence[Item], date_text: str, covers: Covers) -> None:
        super().__init__()
        self.eyebrow = eyebrow.upper()
        self.title = title
        self.accent = accent
        self.description = description
        self.items = list(items)
        self.date_text = date_text
        self.covers = covers
        # Up to three tiles for the fan: real covers first, then favourites, then the best rated.
        self.fan = sorted(self.items, key=lambda i: (_cover_for(covers, i) is None, not i.is_favourite,
                                                     -(i.rating or 0)))[:3]
        counts = Counter(item.media_type for item in self.items)
        self.mix = counts.most_common()
        rated = [item.rating for item in self.items if item.rating]
        years = sorted(item.release_year for item in self.items if item.release_year)
        self.stats = [
            ("Items", str(len(self.items)), ""),
            ("Favourites", str(sum(1 for item in self.items if item.is_favourite)), ""),
            ("Average rating", f"{sum(rated) / len(rated):.1f}" if rated else "–", "/ 5" if rated else "not rated yet"),
            ("Released", (f"{years[0]}–{years[-1]}" if years[0] != years[-1] else str(years[0])) if years else "–", ""),
        ]

    # Layout -------------------------------------------------------------------------------------
    def _title_markup(self) -> str:
        title = self.title.replace("'", "’")
        accent = (self.accent or "").replace("'", "’")
        if accent and title.endswith(accent) and len(title) > len(accent):
            head = title[: -len(accent)]
            return f'{_text(head)}<font name="{DISPLAY_ITALIC}" color="#e8c983">{_text(accent)}</font>'
        return _text(title)

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        self.inner = CONTENT_WIDTH
        self.art_w = 50 * mm if self.fan else 0
        self.text_w = self.inner - (self.art_w + 6 * mm if self.fan else 0)
        size = 32 if len(self.title) <= 34 else 26 if len(self.title) <= 70 else 22
        title_style = ParagraphStyle("CurioCoverTitle", fontName=DISPLAY, fontSize=size, leading=size * 1.08,
                                     textColor=NIGHT_TEXT)
        self.title_para = Paragraph(self._title_markup(), title_style)
        self.title_h = self.title_para.wrap(self.text_w, available_height)[1]
        self.desc_para, self.desc_h = None, 0.0
        if self.description:
            desc_style = ParagraphStyle("CurioCoverLead", fontName=SANS, fontSize=10, leading=14.5,
                                        textColor=NIGHT_MUTED)
            self.desc_para = Paragraph(_text(self.description), desc_style)
            self.desc_h = self.desc_para.wrap(min(self.text_w, 140 * mm), available_height)[1]
        self.text_h = 4 * mm + 3.5 * mm + self.title_h + (3.5 * mm + self.desc_h if self.desc_para else 0)
        self.fan_h = 44 * mm if self.fan else 0
        self.hero_h = max(self.text_h, self.fan_h)
        self.legend_rows = self._legend_rows()
        lower = 0.0
        if self.items:
            lower = 9 * mm + self.STATS + 7 * mm + 2.2 * mm + 2.8 * mm + len(self.legend_rows) * 4.4 * mm
        self.height = self.TOP + self.BRAND + 13 * mm + self.hero_h + lower + self.BOTTOM
        self.width = available_width
        return available_width, self.height

    def _legend_rows(self) -> list[list[tuple[str, str, float]]]:
        rows: list[list[tuple[str, str, float]]] = [[]]
        used = 0.0
        for media_type, count in self.mix:
            label = f"{count} {_type_name(media_type, count)}"
            width = 3.2 * mm + pdfmetrics.stringWidth(label, SANS, 7.6) + 5 * mm
            if rows[-1] and used + width > self.inner:
                rows.append([])
                used = 0.0
            rows[-1].append((media_type, label, width))
            used += width
        return rows if self.mix else []

    # Drawing ------------------------------------------------------------------------------------
    def draw(self) -> None:
        c = self.canv
        c.saveState()
        c.translate(-MARGIN, 0)
        height = self.height
        self._background(c, height)
        x0 = MARGIN
        y = height - self.TOP

        # Brand row: the Curio mark and name, the export date on the right.
        logo_h = 7.2 * mm
        c.drawImage(LOGO, x0, y - logo_h, width=logo_h * LOGO_RATIO, height=logo_h, mask="auto")
        c.setFillColor(NIGHT_TEXT)
        c.setFont(DISPLAY, 15)
        c.drawString(x0 + logo_h * LOGO_RATIO + 2.4 * mm, y - logo_h + 1.9 * mm, APP_NAME)
        c.setFillColor(NIGHT_MUTED)
        c.setFont(SANS, 7.8)
        c.drawRightString(x0 + self.inner, y - logo_h + 2.3 * mm, self.date_text)
        y -= self.BRAND + 13 * mm

        # Eyebrow, title and description, with the artwork fan on the right.
        hero_top = y
        c.setStrokeColor(GOLD_300)
        c.setLineWidth(0.9)
        c.line(x0, y - 1.6 * mm, x0 + 6 * mm, y - 1.6 * mm)
        eyebrow_font = _item_font(self.eyebrow, bold=True)
        eyebrow = _fit(self.eyebrow, eyebrow_font, 7.2, self.text_w - 8.5 * mm, char_space=1.25)
        text = c.beginText(x0 + 8.5 * mm, y - 1.6 * mm - 7.2 * 0.35)
        text.setFont(eyebrow_font, 7.2)
        text.setCharSpace(1.25)
        text.setFillColor(GOLD_300)
        text.textOut(eyebrow)
        text.setCharSpace(0)  # tracking is part of the text state and would carry on to later text
        c.drawText(text)
        y -= 4 * mm + 3.5 * mm
        self.title_para.drawOn(c, x0, y - self.title_h)
        y -= self.title_h
        if self.desc_para is not None:
            y -= 3.5 * mm
            self.desc_para.drawOn(c, x0, y - self.desc_h)
        if self.fan:
            self._fan(c, x0 + self.inner - self.art_w / 2, hero_top - self.fan_h / 2 - 1 * mm)
        y = hero_top - self.hero_h

        if self.items:
            y -= 9 * mm
            self._stat_tiles(c, x0, y)
            y -= self.STATS + 7 * mm
            self._mix(c, x0, y)
        c.restoreState()

    def _background(self, c: Canvas, height: float) -> None:
        bleed = 2 * mm
        c.setFillColor(EMERALD_850)
        c.rect(0, 0, PAGE_WIDTH, height + bleed, stroke=0, fill=1)
        c.saveState()
        path = c.beginPath()
        path.rect(0, 0, PAGE_WIDTH, height + bleed)
        c.clipPath(path, stroke=0, fill=0)
        c.radialGradient(PAGE_WIDTH - 14 * mm, height + bleed, 112 * mm, (EMERALD_700, EMERALD_850), extend=False)
        c.radialGradient(10 * mm, 0, 86 * mm, (GOLD_GLOW_DIM, EMERALD_850), extend=False)
        c.restoreState()
        c.saveState()
        c.setStrokeColor(GOLD_GLOW)
        c.setStrokeAlpha(0.6)
        c.setLineWidth(0.8)
        c.line(0, 0.4, PAGE_WIDTH, 0.4)
        c.restoreState()

    def _fan(self, c: Canvas, cx: float, cy: float) -> None:
        """Up to three artwork tiles fanned like the collection mosaic, the favourite in front."""
        placements = [(-11.5 * mm, -1.2 * mm, 9), (11.5 * mm, -1.2 * mm, -9), (0, 1 * mm, 0)]
        order = {1: [2], 2: [0, 2], 3: [1, 0, 2]}[len(self.fan)]
        picks = list(reversed(self.fan))  # back tiles first, the top pick last (in front)
        for item, slot in zip(picks, order, strict=True):
            dx, dy, angle = placements[slot]
            w, h = _art_size(item.media_type, 25 * mm if item.media_type not in SQUARE_ARTWORK_TYPES else 30 * mm)
            c.saveState()
            c.translate(cx + dx, cy + dy)
            c.rotate(angle)
            c.saveState()
            c.setFillColor(BLACK)
            c.setFillAlpha(0.3)
            c.roundRect(-w / 2 + 0.6 * mm, -h / 2 - 1.6 * mm, w, h, min(w, h) * 0.09, stroke=0, fill=1)
            c.restoreState()
            _draw_art(c, item, -w / 2, -h / 2, w, h, letter_size=22, cover=_cover_for(self.covers, item))
            c.restoreState()

    def _stat_tiles(self, c: Canvas, x0: float, top: float) -> None:
        gap = 3 * mm
        tile_w = (self.inner - gap * (len(self.stats) - 1)) / len(self.stats)
        for index, (label, value, suffix) in enumerate(self.stats):
            x = x0 + index * (tile_w + gap)
            c.saveState()
            c.setFillColor(NIGHT_GLASS)
            c.setStrokeColor(NIGHT_LINE)
            c.setLineWidth(0.6)
            c.roundRect(x, top - self.STATS, tile_w, self.STATS, 2.6 * mm, stroke=1, fill=1)
            label_text = c.beginText(x + 4 * mm, top - 5.6 * mm)
            label_text.setFont(SANS_BOLD, 6.2)
            label_text.setCharSpace(0.9)
            label_text.setFillColor(NIGHT_MUTED)
            label_text.textOut(label.upper())
            label_text.setCharSpace(0)
            c.drawText(label_text)
            room = tile_w - 8 * mm
            suffix_w = pdfmetrics.stringWidth(suffix, SANS, 7.6) + 1.4 * mm if suffix else 0
            size = _fit_size(value, DISPLAY, 20, room - suffix_w, 12)
            c.setFillColor(NIGHT_TEXT)
            c.setFont(DISPLAY, size)
            c.drawString(x + 4 * mm, top - self.STATS + 4.2 * mm, value)
            if suffix:
                c.setFillColor(NIGHT_MUTED)
                c.setFont(SANS, 7.6)
                c.drawString(x + 4 * mm + pdfmetrics.stringWidth(value, DISPLAY, size) + 1.4 * mm,
                             top - self.STATS + 4.2 * mm, _fit(suffix, SANS, 7.6, room))
            c.restoreState()

    def _mix(self, c: Canvas, x0: float, top: float) -> None:
        """The library mix as one bar (like the overview's donut), with a legend."""
        bar_h, gap = 2.2 * mm, 0.7 * mm
        total = sum(count for _, count in self.mix)
        c.saveState()
        c.setFillColor(NIGHT_LINE)
        c.roundRect(x0, top - bar_h, self.inner, bar_h, bar_h / 2, stroke=0, fill=1)
        _clip_round_rect(c, x0, top - bar_h, self.inner, bar_h, bar_h / 2)
        x = x0
        usable = self.inner - gap * (len(self.mix) - 1)
        for media_type, count in self.mix:
            width = usable * count / total
            c.setFillColor(SERIES.get(media_type, SERIES["other"]))
            c.rect(x, top - bar_h, width, bar_h, stroke=0, fill=1)
            x += width + gap
        c.restoreState()
        y = top - bar_h - 2.8 * mm - 2.6 * mm
        for row in self.legend_rows:
            x = x0
            for media_type, label, width in row:
                c.setFillColor(SERIES.get(media_type, SERIES["other"]))
                c.circle(x + 1.1 * mm, y + 0.85 * mm, 1.1 * mm, stroke=0, fill=1)
                c.setFillColor(NIGHT_MUTED)
                c.setFont(SANS, 7.6)
                c.drawString(x + 3.2 * mm, y, label)
                x += width
            y -= 4.4 * mm


class _TypeHeading(Flowable):
    """A section heading: the type's colour, its name in Fraunces, the count and a hairline."""

    def __init__(self, media_type: str, count: int, first: bool) -> None:
        super().__init__()
        self.media_type = media_type
        self.count = count
        self.first = first

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        self.width, self.height = available_width, 10 * mm
        return self.width, self.height

    def getSpaceBefore(self) -> float:  # noqa: N802 - ReportLab API
        return 0 if self.first else 6 * mm

    def draw(self) -> None:
        c = self.canv
        name = _type_name(self.media_type, self.count)
        baseline = 3.4 * mm
        c.setFillColor(SERIES.get(self.media_type, SERIES["other"]))
        c.circle(1.3 * mm, baseline + 1.5 * mm, 1.3 * mm, stroke=0, fill=1)
        c.setFillColor(INK_900)
        c.setFont(DISPLAY, 15)
        c.drawString(4.6 * mm, baseline, name)
        x = 4.6 * mm + pdfmetrics.stringWidth(name, DISPLAY, 15) + 2.4 * mm
        count = f"{self.count} item{'s' if self.count != 1 else ''}"
        c.setFillColor(INK_500)
        c.setFont(SANS, 8.2)
        c.drawString(x, baseline + 0.2 * mm, count)
        x += pdfmetrics.stringWidth(count, SANS, 8.2) + 3 * mm
        c.setStrokeColor(LINE_STRONG)
        c.setLineWidth(0.6)
        c.line(x, baseline + 1.3 * mm, self.width, baseline + 1.3 * mm)


class _Card:
    """One item card: artwork tile, title, creator and year, rating, status, labels and favourite."""

    PAD = 3 * mm
    TITLE_SIZE, TITLE_LEADING = 9.6, 11.6
    META_H = 4.2 * mm

    def __init__(self, item: Item, width: float, include_private: bool, cover: bytes | None) -> None:
        self.item = item
        self.cover = cover
        self.width = width
        self.include_private = include_private
        art_width = 19 * mm if item.media_type in SQUARE_ARTWORK_TYPES else 16 * mm
        self.art_w, self.art_h = _art_size(item.media_type, art_width)
        self.text_x = self.PAD + self.art_w + 3.4 * mm
        self.text_w = width - self.text_x - self.PAD - 4.2 * mm  # room for the favourite heart
        self.title_font = _item_font(item.title, bold=True)
        self.title_lines = _wrap(item.title, self.title_font, self.TITLE_SIZE, self.text_w, max_lines=2)
        byline = " · ".join(str(part) for part in (item.creator, item.release_year) if part)
        self.byline_font = _item_font(byline)
        self.byline = _fit(byline, self.byline_font, 7.8, self.text_w + 4.2 * mm) if byline else ""
        labels = item.tag_names if include_private else item.genre_list
        label_text = " · ".join(labels[:6])
        self.labels_font = _item_font(label_text)
        self.labels = _fit(label_text, self.labels_font, 7, self.text_w + 4.2 * mm) if label_text else ""
        text_h = len(self.title_lines) * self.TITLE_LEADING
        text_h += (1 * mm + 9.4) if self.byline else 0
        text_h += 2.4 * mm + self.META_H
        text_h += (1.8 * mm + 8.2) if self.labels else 0
        self.height = 2 * self.PAD + max(self.art_h, text_h)

    def draw(self, c: Canvas, x: float, y: float, height: float) -> None:
        item = self.item
        c.saveState()
        c.setFillColor(INK_900)
        c.setFillAlpha(0.045)
        c.roundRect(x, y - 0.7 * mm, self.width, height, 2.6 * mm, stroke=0, fill=1)
        c.restoreState()
        c.setFillColor(IVORY_0)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.roundRect(x, y, self.width, height, 2.6 * mm, stroke=1, fill=1)

        top = y + height - self.PAD
        _draw_art(c, item, x + self.PAD, top - self.art_h, self.art_w, self.art_h, letter_size=15, cover=self.cover)
        if item.is_favourite:
            _heart(c, x + self.width - self.PAD - 1.7 * mm, top - 1.6 * mm, 3.3 * mm, TERRA_600)

        tx = x + self.text_x
        ty = top - self.TITLE_SIZE * 0.82
        c.setFillColor(INK_900)
        c.setFont(self.title_font, self.TITLE_SIZE)
        for line in self.title_lines:
            c.drawString(tx, ty, line)
            ty -= self.TITLE_LEADING
        ty += self.TITLE_LEADING - self.TITLE_SIZE * 0.18
        if self.byline:
            ty -= 1 * mm + 9.4
            c.setFillColor(INK_500)
            c.setFont(self.byline_font, 7.8)
            c.drawString(tx, ty + 1.6, self.byline)
        meta_mid = ty - 2.4 * mm - self.META_H / 2
        mx = tx
        if item.rating:
            for star in range(1, 6):
                _star(c, mx + 1.35 * mm, meta_mid, 1.42 * mm, filled=star <= item.rating)
                mx += 3.05 * mm
            mx += 1.6 * mm
        else:
            c.setFillColor(INK_500)
            c.setFont(SANS, 7.2)
            c.drawString(mx, meta_mid - 2.5, "Not rated")
            mx += pdfmetrics.stringWidth("Not rated", SANS, 7.2) + 2.2 * mm
        if self.include_private:  # statuses are personal: the shared page doesn't show them either
            _pill(c, mx, meta_mid, item.status)
        if self.labels:
            c.setFillColor(SAGE_700)
            c.setFont(self.labels_font, 7)
            c.drawString(tx, meta_mid - self.META_H / 2 - 1.8 * mm - 6.2, self.labels)


class _CardRow(Flowable):
    """Two item cards side by side, drawn at the taller card's height."""

    def __init__(self, items: Sequence[Item], include_private: bool, covers: Covers) -> None:
        super().__init__()
        self.items = list(items)
        self.include_private = include_private
        self.covers = covers

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        card_w = (available_width - COLUMN_GAP) / 2
        self.cards = [_Card(item, card_w, self.include_private, _cover_for(self.covers, item)) for item in self.items]
        self.width = available_width
        self.height = max(card.height for card in self.cards)
        return self.width, self.height

    def getSpaceAfter(self) -> float:  # noqa: N802 - ReportLab API
        return ROW_GAP

    def draw(self) -> None:
        for index, card in enumerate(self.cards):
            card.draw(self.canv, index * (card.width + COLUMN_GAP), 0, self.height)


class _EmptyState(Flowable):
    """A quiet card for an export with nothing in it."""

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        style = ParagraphStyle("CurioEmpty", fontName=SANS, fontSize=9.5, leading=14, textColor=INK_500, alignment=1)
        self.para = Paragraph(_text(self.message), style)
        self.para_h = self.para.wrap(available_width - 40 * mm, available_height)[1]
        self.width, self.height = available_width, 30 * mm + self.para_h
        return self.width, self.height

    def draw(self) -> None:
        c = self.canv
        c.setFillColor(IVORY_0)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.setDash(2, 2)
        c.roundRect(0, 0, self.width, self.height, 3 * mm, stroke=1, fill=1)
        c.setDash()
        c.setFillColor(INK_900)
        c.setFont(DISPLAY_ITALIC, 17)
        c.drawCentredString(self.width / 2, self.height - 13 * mm, "Nothing here yet")
        self.para.drawOn(c, 20 * mm, 9 * mm)


class _NumberedCanvas(Canvas):
    """Holds pages back until the end so every footer can say "Page 2 of 5"."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []

    def showPage(self) -> None:  # noqa: N802 - ReportLab API
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setFillColor(INK_500)
            self.setFont(SANS, 7.5)
            self.drawRightString(PAGE_WIDTH - MARGIN, 9 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


# --- Document --------------------------------------------------------------------------------------
def _page_background(c: Canvas, date_text: str) -> None:
    c.saveState()
    c.setFillColor(IVORY_50)
    c.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, stroke=0, fill=1)
    c.setStrokeColor(LINE_STRONG)
    c.setLineWidth(0.5)
    c.line(MARGIN, 13.5 * mm, PAGE_WIDTH - MARGIN, 13.5 * mm)
    c.setFillColor(INK_800)
    c.setFont(DISPLAY, 8.5)
    c.drawString(MARGIN, 9 * mm, APP_NAME)
    c.setFillColor(INK_500)
    c.setFont(SANS, 7.5)
    c.drawString(MARGIN + pdfmetrics.stringWidth(APP_NAME, DISPLAY, 8.5) + 2 * mm, 9 * mm,
                 f"·  Exported {date_text}")
    c.restoreState()


def _running_header(c: Canvas, title: str) -> None:
    """The slim emerald strip at the top of every page after the first."""
    c.saveState()
    c.setFillColor(EMERALD_850)
    c.rect(0, PAGE_HEIGHT - RUNNING_HEADER, PAGE_WIDTH, RUNNING_HEADER, stroke=0, fill=1)
    c.setStrokeColor(GOLD_GLOW)
    c.setStrokeAlpha(0.6)
    c.setLineWidth(0.8)
    c.line(0, PAGE_HEIGHT - RUNNING_HEADER + 0.4, PAGE_WIDTH, PAGE_HEIGHT - RUNNING_HEADER + 0.4)
    logo_h = 6 * mm
    y = PAGE_HEIGHT - RUNNING_HEADER / 2
    x = MARGIN
    c.drawImage(LOGO, x, y - logo_h / 2, width=logo_h * LOGO_RATIO, height=logo_h, mask="auto")
    x += logo_h * LOGO_RATIO + 2 * mm
    c.setFillColor(NIGHT_TEXT)
    c.setFont(DISPLAY, 11.5)
    c.drawString(x, y - 3.6, APP_NAME)
    c.setFillColor(NIGHT_MUTED)
    c.setFont(DISPLAY_ITALIC, 9.5)
    c.drawRightString(PAGE_WIDTH - MARGIN, y - 3, _fit(title.replace("'", "’"), DISPLAY_ITALIC, 9.5, 110 * mm))
    c.restoreState()


def _group_by_type(items: Sequence[Item]) -> list[tuple[str, list[Item]]]:
    groups: dict[str, list[Item]] = {}
    for item in items:
        groups.setdefault(item.media_type, []).append(item)
    return list(groups.items())


def build_items_pdf(
    *,
    title: str,
    owner_name: str,
    items: Sequence[Item],
    description: str | None = None,
    include_private: bool = True,
    empty_message: str = "There are no items to show yet.",
    kind: str = "Collection",
    accent: str | None = None,
) -> bytes:
    """Render a list of items as a styled A4 PDF and return the bytes.

    ``include_private=False`` (used for public share links) omits personal notes, tags and
    statuses, matching the shared web page. ``kind`` labels the document ("Collection",
    "Library"); ``accent`` is a final word of the title set in gold italic.
    """
    covers = clients.fetch_covers({_cover_key(item) for item in items if item.image_url})
    now = datetime.now()
    date_text = f"{now.day} {now:%B %Y}"
    buffer = BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=0,
        bottomMargin=BOTTOM_MARGIN,
        title=f"{title} - {APP_NAME}",
        author=owner_name,
        subject=TAGLINE,
        creator=APP_NAME,
    )
    frame_args = {"leftPadding": 0, "rightPadding": 0, "topPadding": 0, "bottomPadding": 0}
    first = Frame(MARGIN, BOTTOM_MARGIN, CONTENT_WIDTH, PAGE_HEIGHT - BOTTOM_MARGIN, id="first", **frame_args)
    later = Frame(MARGIN, BOTTOM_MARGIN, CONTENT_WIDTH, PAGE_HEIGHT - BOTTOM_MARGIN - RUNNING_HEADER - 8 * mm,
                  id="later", **frame_args)
    doc.addPageTemplates([
        PageTemplate("first", [first], onPage=lambda c, d: _page_background(c, date_text)),
        PageTemplate("later", [later], onPage=lambda c, d: (_page_background(c, date_text),
                                                           _running_header(c, title))),
    ])

    story: list = [
        _CoverBand(eyebrow=f"{kind} · Curated by {owner_name}", title=title, accent=accent,
                   description=description, items=items, date_text=date_text, covers=covers),
        NextPageTemplate("later"),
        Spacer(1, 9 * mm),
    ]

    if not items:
        story.append(_EmptyState(empty_message))
    for index, (media_type, group) in enumerate(_group_by_type(items)):
        rows = [_CardRow(group[i:i + 2], include_private, covers) for i in range(0, len(group), 2)]
        story.append(KeepTogether([_TypeHeading(media_type, len(group), first=index == 0), rows[0]]))
        story.extend(rows[1:])

    if include_private:
        noted = [item for item in items if item.notes]
        if noted:
            # A note's card is drawn ``pad`` outside its text, so the spacing below leaves room for it.
            pad = 3.4 * mm
            heading = ParagraphStyle("CurioNotesHeading", fontName=DISPLAY, fontSize=15, leading=18,
                                     textColor=INK_900, spaceBefore=7 * mm, spaceAfter=pad + 3 * mm, keepWithNext=1)
            note = ParagraphStyle("CurioNote", fontName=SANS, fontSize=9, leading=13, textColor=INK_800,
                                  backColor=IVORY_0, borderColor=LINE, borderWidth=0.6, borderRadius=2.6 * mm,
                                  borderPadding=(pad, 4 * mm), leftIndent=4 * mm, rightIndent=4 * mm,
                                  spaceAfter=2 * pad + 3 * mm)
            story.append(Paragraph(f'Personal <font name="{DISPLAY_ITALIC}" color="#b0502b">notes</font>', heading))
            for item in noted:
                title_font = _item_font(item.title, bold=True)
                story.append(Paragraph(
                    f'<font name="{title_font}" color="#1e211d">{_text(item.title)}</font>'
                    f'<font color="#5f655c" size="7.5">  ·  {_text(item.media_label)}</font><br/>{_text(item.notes)}',
                    note,
                ))

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()
