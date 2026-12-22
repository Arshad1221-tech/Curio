"""Library items: search, filters, editing, tags and the item pages."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import delete, exists, func, literal, or_, select, String
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, load_only, selectinload, Session
from sqlalchemy.orm.exc import StaleDataError
from starlette.datastructures import FormData

from app import metadata, pdf
from app.auth import CSRF_PROTECTED, CurrentUser
from app.config import (
    ITEMS_PER_PAGE,
    MAX_KEYWORDS_PER_ITEM,
    MEDIA_TYPES,
    SORT_OPTIONS,
    STATUSES,
    TRUTHY,
    unavailable_lookup_types,
)
from app.database import DbSession
from app.models import Collection, collection_items, Item, item_tags, Tag, User, utcnow
from app.schemas import CoverOut, FavouriteOut, ItemIn, ItemOut
from app.utils import (
    EntityId,
    extract_keywords,
    flash,
    form_data,
    form_errors,
    form_text,
    merge_unique,
    NotFoundError,
    parse_id_list,
    parse_int,
    redirect,
    render,
    split_csv,
    to_csv,
)


# Filtering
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


def item_filters(
    q: str = "",
    media_type: str = Query("", alias="type"),
    tag: str = "",
    genre: str = "",
    status: str = "",
    favourites: str = "",
    rating: str = "",
    sort: str = "",
    page: str = "",
) -> ItemFilters:
    """Build filters from query parameters, discarding invalid values."""
    return ItemFilters(
        q=q.strip()[:100],
        media_type=media_type if media_type in MEDIA_TYPES else "",
        tag=tag.strip().lower()[:40],
        genre=genre.strip()[:60],
        status=status if status in STATUSES else "",
        favourites_only=favourites.strip().lower() in TRUTHY,
        min_rating=parse_int(rating, maximum=5),
        sort=sort if sort in SORT_OPTIONS else "recent",
        page=parse_int(page) or 1,
    )


@dataclass
class ItemPage:
    items: list[Item]
    total: int
    page: int
    pages: int = field(init=False)

    def __post_init__(self) -> None:
        self.pages = max(1, math.ceil(self.total / ITEMS_PER_PAGE))


LIKE_ESCAPE = "\\"


def _escape_like(value: str) -> str:
    """Escape LIKE wildcards so user input is matched literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filtered_statement(user: User, filters: ItemFilters):
    stmt = select(Item).where(Item.user_id == user.id)

    if filters.q:
        pattern = f"%{_escape_like(filters.q)}%"
        columns = (Item.title, Item.creator, Item.description, Item.notes, Item.genres)
        stmt = stmt.where(
            or_(
                *(column.ilike(pattern, escape=LIKE_ESCAPE) for column in columns),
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
        stmt = stmt.where(wrapped.like(f"%,{_escape_like(filters.genre.lower())},%", escape=LIKE_ESCAPE))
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


def _fetch_page(db: Session, stmt, page: int, with_tags: bool) -> tuple[int, list[Item]]:
    """Fetch a page and the total count in one query."""
    stmt = stmt.add_columns(func.count().over().label("total"))
    stmt = stmt.offset((page - 1) * ITEMS_PER_PAGE).limit(ITEMS_PER_PAGE)
    if with_tags:
        stmt = stmt.options(selectinload(Item.tags))
    else:
        stmt = stmt.options(load_only(
            Item.id, Item.title, Item.media_type, Item.creator, Item.release_year,
            Item.image_url, Item.status, Item.rating, Item.is_favourite, raiseload=True,
        ))
    rows = db.execute(stmt).all()
    return (rows[0].total if rows else 0), [row[0] for row in rows]


def list_items(db: Session, user: User, filters: ItemFilters, *, with_tags: bool = True) -> ItemPage:
    """Filter, sort and paginate the user's library."""
    filtered = _filtered_statement(user, filters)
    stmt = filtered.order_by(*_SORTS[filters.sort])
    page = filters.page
    total, items = _fetch_page(db, stmt, page, with_tags)
    if not items and page > 1:  # past the last page (e.g. after deleting items): show the last one
        total = db.scalar(select(func.count()).select_from(filtered.subquery())) or 0
        page = max(1, math.ceil(total / ITEMS_PER_PAGE))
        total, items = _fetch_page(db, stmt, page, with_tags)
    return ItemPage(items=items, total=total, page=page)


def all_items(db: Session, user: User) -> list[Item]:
    stmt = (
        select(Item)
        .where(Item.user_id == user.id)
        .options(selectinload(Item.tags))
        .order_by(Item.media_type, func.lower(Item.title))
    )
    return list(db.scalars(stmt))


# Counts for the filter menus
def _by_count(counts: Iterable[tuple[str, int]]) -> list[tuple[str, int]]:
    return sorted(counts, key=lambda pair: (-pair[1], pair[0]))


def _tag_counts(user: User):
    return (
        select(literal(None, String), Tag.name, func.count(item_tags.c.item_id))
        .join(item_tags, item_tags.c.tag_id == Tag.id)
        .where(Tag.user_id == user.id)
        .group_by(Tag.name)
    )


def tag_names(db: Session, user: User) -> list[str]:
    """Tags in use, most common first (suggestions on the item form)."""
    return [name for name, _ in _by_count((name, count) for _, name, count in db.execute(_tag_counts(user)))]


def library_facets(db: Session, user: User) -> tuple[dict[str, int], list[tuple[str, int]], list[tuple[str, int]]]:
    """Fetch type, genre and tag counts together without multiplying items by their tags."""
    groups = (
        select(Item.media_type, Item.genres, func.count(Item.id))
        .where(Item.user_id == user.id)
        .group_by(Item.media_type, Item.genres)
    )
    tags: list[tuple[str, int]] = []
    types = dict.fromkeys(MEDIA_TYPES, 0)
    genres: Counter[str] = Counter()
    for media_type, value, count in db.execute(groups.union_all(_tag_counts(user))):
        if media_type is None:
            tags.append((value, count))
            continue
        types[media_type] += count
        for genre in split_csv(value):
            genres[genre] += count
    return types, _by_count(genres.items()), _by_count(tags)


# Collections shown beside items
MOSAIC_SIZE = 4


def collection_overview(
    db: Session,
    user: User,
    *,
    covers: bool = False,
    member_of: int | None = None,
    only_id: int | None = None,
) -> list[Collection]:
    """List collections by name with their item counts, in one query."""
    sizes = (
        select(collection_items.c.collection_id, func.count().label("size"))
        .join(Collection, Collection.id == collection_items.c.collection_id)
        .where(Collection.user_id == user.id)
        .group_by(collection_items.c.collection_id)
        .subquery()
    )
    stmt = (
        select(Collection, func.coalesce(sizes.c.size, 0).label("size"))
        .outerjoin(sizes, sizes.c.collection_id == Collection.id)
        .where(Collection.user_id == user.id)
        .order_by(func.lower(Collection.name), Collection.id)
    )
    if only_id is not None:
        stmt = stmt.where(Collection.id == only_id)
    if member_of is not None:
        membership = exists().where(
            collection_items.c.collection_id == Collection.id, collection_items.c.item_id == member_of
        )
        stmt = stmt.add_columns(membership.label("has_item"))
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
        stmt = (
            stmt.add_columns(ranked.c.image_url)
            .outerjoin(ranked, (ranked.c.collection_id == Collection.id) & (ranked.c.position <= MOSAIC_SIZE))
            .order_by(ranked.c.position)
        )

    collections: dict[int, Collection] = {}
    for row in db.execute(stmt):
        collection = row[0]
        if collection.id not in collections:
            collections[collection.id] = collection
            collection.item_count = row.size
            collection.cover_images = []
            collection.has_item = member_of is not None and bool(row.has_item)
        if covers and row.image_url:
            collection.cover_images.append(row.image_url)
    return list(collections.values())


# Reading and saving items
ITEM_NOT_FOUND = "That item doesn't exist or isn't in your library."


def get_item(db: Session, user: User, item_id: int) -> Item:
    item = db.get(Item, item_id)
    if item is None or item.user_id != user.id:
        raise NotFoundError(ITEM_NOT_FOUND)
    return item


def get_item_with_tags(db: Session, user: User, item_id: int) -> Item:
    """An item and its tags in one query (item page, edit form)."""
    item = db.execute(
        select(Item).where(Item.id == item_id, Item.user_id == user.id).options(joinedload(Item.tags))
    ).unique().scalar_one_or_none()
    if item is None:
        raise NotFoundError(ITEM_NOT_FOUND)
    return item


def find_duplicate(db: Session, user: User, media_type: str, title: str, external_id: str | None = None) -> Item | None:
    """Find a duplicate by provider ID or title."""
    stmt = select(Item).where(Item.user_id == user.id, Item.media_type == media_type)
    if external_id:
        match = db.scalar(stmt.where(Item.external_id == external_id))
        if match:
            return match
    return db.scalar(stmt.where(func.lower(Item.title) == title.strip().lower()))


def _get_or_create_tags(db: Session, user: User, names: list[str]) -> list[Tag]:
    """Reuse the user's tags. Names are already cleaned and unique."""
    if not names:
        return []
    existing = {t.name: t for t in db.scalars(select(Tag).where(Tag.user_id == user.id, Tag.name.in_(names)))}
    return [existing.get(name) or Tag(user_id=user.id, name=name) for name in names]


def _prune_unused_tags(db: Session, user: User) -> None:
    """Delete tags without items as part of the current transaction."""
    db.flush()
    db.execute(delete(Tag).where(Tag.user_id == user.id, ~Tag.items.any()).execution_options(synchronize_session=False))


def _save(db: Session, build: Callable[[], Item]) -> Item:
    """Retry once after a concurrent write conflict."""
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


def _assign_collections(db: Session, user: User, item: Item, collection_ids: list[int]) -> None:
    """Update memberships, ignoring collections the user does not own."""
    new_collections: list[Collection] = []
    if collection_ids:
        stmt = select(Collection).where(Collection.user_id == user.id, Collection.id.in_(collection_ids))
        new_collections = list(db.scalars(stmt))
    now = utcnow()
    for collection in set(item.collections) ^ set(new_collections):
        collection.updated_at = now
    item.collections = new_collections


def _apply_data(db: Session, user: User, item: Item, data: ItemIn) -> None:
    for name, value in data.model_dump(exclude={"genres", "keywords", "tags"}).items():
        setattr(item, name, value)
    item.genres = to_csv(data.genres)
    item.keywords = to_csv(
        merge_unique(data.keywords, extract_keywords(data.title, data.description), limit=MAX_KEYWORDS_PER_ITEM)
    )
    item.tags = _get_or_create_tags(db, user, data.tags)


def create_item(db: Session, user: User, data: ItemIn, collection_ids: list[int] | None = None) -> Item:
    def build() -> Item:
        item = Item(user_id=user.id)
        _apply_data(db, user, item, data)
        _assign_collections(db, user, item, collection_ids or [])
        db.add(item)
        return item

    return _save(db, build)


def update_item(db: Session, user: User, item_id: int, data: ItemIn, collection_ids: list[int]) -> Item:
    def build() -> Item:
        item = get_item(db, user, item_id)
        _apply_data(db, user, item, data)
        _assign_collections(db, user, item, collection_ids)
        _prune_unused_tags(db, user)
        return item

    return _save(db, build)


def set_item_collections(db: Session, user: User, item_id: int, collection_ids: list[int]) -> Item:
    def build() -> Item:
        item = get_item(db, user, item_id)
        _assign_collections(db, user, item, collection_ids)
        return item

    return _save(db, build)


def delete_item(db: Session, user: User, item_id: int) -> str:
    item = get_item(db, user, item_id)
    db.delete(item)
    _prune_unused_tags(db, user)
    db.commit()
    return item.title


def toggle_favourite(db: Session, user: User, item_id: int) -> Item:
    item = get_item(db, user, item_id)
    item.is_favourite = not item.is_favourite
    db.commit()
    return item


def ensure_item_cover(db: Session, user: User, item_id: int) -> Item:
    """Find and save a cover for one of the user's items if it has none yet."""
    item = get_item(db, user, item_id)
    if item.image_url:
        return item
    lookup = (item.media_type, item.title, item.creator, item.release_year)
    db.close()  # release the connection while waiting for the provider
    url = metadata.find_cover(*lookup)
    if not url:
        return item

    # A user may have edited the item during the lookup.
    item = get_item(db, user, item_id)
    if not item.image_url and lookup == (item.media_type, item.title, item.creator, item.release_year):
        item.image_url = url
        db.commit()
    return item


# Item form
router = APIRouter(include_in_schema=False)
api_router = APIRouter()

ITEM_TEXT_FIELDS = (
    "media_type", "title", "creator", "release_year", "description", "genres", "tags", "keywords",
    "image_url", "external_source", "external_id", "external_url", "rating", "status", "notes",
)


@dataclass
class ItemFormData:
    values: dict[str, Any]
    collection_ids: list[int]


def read_item_form(form: FormData = Depends(form_data)) -> ItemFormData:
    """Preserve submitted values for validation errors."""
    values: dict[str, Any] = {name: form_text(form, name) for name in ITEM_TEXT_FIELDS}
    values["is_favourite"] = form_text(form, "is_favourite").strip().lower() in TRUTHY
    return ItemFormData(values=values, collection_ids=parse_id_list(form.getlist("collection_ids")))


def _values_from_item(item: Item) -> dict[str, Any]:
    values = {name: getattr(item, name) or "" for name in ITEM_TEXT_FIELDS}
    return values | {
        "genres": ", ".join(item.genre_list),
        "tags": ", ".join(item.tag_names),
        "keywords": ", ".join(item.keyword_list),
        "is_favourite": item.is_favourite,
    }


def _render_form(
    request: Request,
    db: Session,
    user: User,
    *,
    values: dict[str, Any],
    selected_collections: list[int],
    collections: list[Collection] | None = None,
    item: Item | None = None,
    errors: dict[str, str] | None = None,
) -> Response:
    context = {
        "active": "items",
        "values": values,
        "errors": errors or {},
        "item": item,
        "editing": item is not None,
        "collections": collection_overview(db, user) if collections is None else collections,
        "selected_collections": set(selected_collections),
        "known_tags": tag_names(db, user),
        "lookup_unavailable": unavailable_lookup_types(),
    }
    return render(request, "items/form.html", context, 400 if errors else 200)


# Item pages
@router.get("/items")
def library_page(
    request: Request, db: DbSession, user: CurrentUser, filters: ItemFilters = Depends(item_filters)
) -> Response:
    counts, genres, tags = library_facets(db, user)
    context = {
        "active": "items",
        "filters": filters,
        "query": filters.as_query(),
        "result": list_items(db, user, filters, with_tags=False),
        "type_counts": counts,
        "library_total": sum(counts.values()),
        "tags": tags,
        "genres": genres,
    }
    return render(request, "items/list.html", context)


@router.get("/items/new")
def new_item_page(
    request: Request, db: DbSession, user: CurrentUser, media_type: str = Query("", alias="type"), collection: str = ""
) -> Response:
    values = {"media_type": media_type if media_type in MEDIA_TYPES else "book", "status": "completed"}
    return _render_form(request, db, user, values=values, selected_collections=parse_id_list([collection]))


@router.post("/items/new", dependencies=CSRF_PROTECTED)
def submit_new_item(
    request: Request, db: DbSession, user: CurrentUser, form: ItemFormData = Depends(read_item_form)
) -> Response:
    try:
        data = ItemIn(**form.values)
    except ValidationError as exc:
        return _render_form(
            request, db, user, values=form.values, selected_collections=form.collection_ids, errors=form_errors(exc)
        )
    duplicate = find_duplicate(db, user, data.media_type, data.title, data.external_id)
    item = create_item(db, user, data, form.collection_ids)
    if duplicate:
        flash(request, f"Added “{item.title}”. Note: you already had a similar item in your library.", "warning")
    else:
        flash(request, f"“{item.title}” was added to your library.")
    return redirect(f"/items/{item.id}")


@router.get("/items/{item_id}")
def item_page(request: Request, item_id: EntityId, db: DbSession, user: CurrentUser) -> Response:
    item = get_item_with_tags(db, user, item_id)
    collections = collection_overview(db, user, member_of=item.id)
    item_collections = [c for c in collections if c.has_item]
    context = {
        "active": "items",
        "item": item,
        "collections": collections,
        "item_collections": item_collections,
        "member_ids": {c.id for c in item_collections},
    }
    return render(request, "items/detail.html", context)


@router.get("/items/{item_id}/edit")
def edit_item_page(request: Request, item_id: EntityId, db: DbSession, user: CurrentUser) -> Response:
    item = get_item_with_tags(db, user, item_id)
    collections = collection_overview(db, user, member_of=item.id)
    return _render_form(
        request, db, user, values=_values_from_item(item), item=item, collections=collections,
        selected_collections=[c.id for c in collections if c.has_item],
    )


@router.post("/items/{item_id}/edit", dependencies=CSRF_PROTECTED)
def submit_item_edit(
    request: Request, item_id: EntityId, db: DbSession, user: CurrentUser,
    form: ItemFormData = Depends(read_item_form),
) -> Response:
    item = get_item(db, user, item_id)
    try:
        data = ItemIn(**form.values)
    except ValidationError as exc:
        return _render_form(
            request, db, user, values=form.values, selected_collections=form.collection_ids,
            item=item, errors=form_errors(exc),
        )
    item = update_item(db, user, item_id, data, form.collection_ids)
    flash(request, f"Your changes to “{item.title}” were saved.")
    return redirect(f"/items/{item.id}")


@router.post("/items/{item_id}/delete", dependencies=CSRF_PROTECTED)
def submit_item_deletion(request: Request, item_id: EntityId, db: DbSession, user: CurrentUser) -> Response:
    title = delete_item(db, user, item_id)
    flash(request, f"“{title}” was removed from your library.", "info")
    return redirect("/items")


@router.post("/items/{item_id}/collections", dependencies=CSRF_PROTECTED)
def submit_item_collections(
    request: Request, item_id: EntityId, db: DbSession, user: CurrentUser, form: FormData = Depends(form_data)
) -> Response:
    item = set_item_collections(db, user, item_id, parse_id_list(form.getlist("collection_ids")))
    flash(request, f"Collections updated for “{item.title}”.")
    return redirect(f"/items/{item.id}")


# PDF export and JSON API
@api_router.get("/export/library.pdf", response_class=Response, tags=["export"])
def export_library(db: DbSession, user: CurrentUser) -> Response:
    """Download the whole library as a PDF."""
    items = all_items(db, user)
    db.close()  # release the connection while covers download
    document = pdf.build_items_pdf(
        title=f"{user.name}'s library",
        description="Every book, film, show, song and album in your Curio library.",
        owner_name=user.name,
        items=items,
        empty_message="Your library is empty. Add something you love and export again.",
        kind="Library",
        accent="library",
    )
    return pdf.pdf_response(document, f"{user.username}-library", {"Cache-Control": "no-store"})


@api_router.get("/api/items", response_model=list[ItemOut], tags=["items"])
def api_list_items(db: DbSession, user: CurrentUser, filters: ItemFilters = Depends(item_filters)) -> list[Item]:
    """List the signed-in user's items with optional search and filters."""
    return list_items(db, user, filters).items


@api_router.get("/api/items/{item_id}", response_model=ItemOut, tags=["items"])
def api_get_item(item_id: EntityId, db: DbSession, user: CurrentUser) -> Item:
    return get_item(db, user, item_id)


@api_router.post(
    "/api/items/{item_id}/favourite", response_model=FavouriteOut, dependencies=CSRF_PROTECTED, tags=["items"]
)
def api_toggle_favourite(item_id: EntityId, db: DbSession, user: CurrentUser) -> Item:
    """Toggle the favourite flag (used by the heart buttons in the interface)."""
    return toggle_favourite(db, user, item_id)


@api_router.post("/api/items/{item_id}/cover", response_model=CoverOut, dependencies=CSRF_PROTECTED, tags=["items"])
def api_fill_cover(item_id: EntityId, db: DbSession, user: CurrentUser) -> Item:
    """Find and save missing artwork."""
    return ensure_item_cover(db, user, item_id)
