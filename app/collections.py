"""Collections: grouping items, public share links and PDF exports."""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, load_only, selectinload, Session
from starlette.datastructures import FormData

from app import pdf
from app.auth import CSRF_PROTECTED, CurrentUser, OptionalUser
from app.database import DbSession
from app.library import collection_overview, item_filters, list_items, MOSAIC_SIZE
from app.models import Collection, collection_items, collection_name_key, Item, User, utcnow
from app.recommendations import touch_community
from app.schemas import CollectionIn, CollectionOut
from app.utils import (
    ConflictError,
    EntityId,
    flash,
    form_data,
    form_errors,
    NotFoundError,
    parse_id_list,
    redirect,
    render,
)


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


# Reading
COLLECTION_NOT_FOUND = "That collection doesn't exist or doesn't belong to you."


def get_collection(db: Session, user: User, collection_id: int) -> Collection:
    collection = db.get(Collection, collection_id)
    if collection is None or collection.user_id != user.id:
        raise NotFoundError(COLLECTION_NOT_FOUND)
    return collection


def get_collection_summary(db: Session, user: User, collection_id: int) -> Collection:
    """Fetch a collection, its item count and its cover mosaic."""
    found = collection_overview(db, user, covers=True, only_id=collection_id)
    if not found:
        raise NotFoundError(COLLECTION_NOT_FOUND)
    return found[0]


def get_collection_with_items(db: Session, user: User, collection_id: int) -> Collection:
    """Preload items and tags for PDF export."""
    collection = db.scalar(
        select(Collection)
        .where(Collection.id == collection_id, Collection.user_id == user.id)
        .options(selectinload(Collection.items).selectinload(Item.tags))
    )
    if collection is None:
        raise NotFoundError(COLLECTION_NOT_FOUND)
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
    return list(db.scalars(stmt))


# Creating and editing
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
    """Report concurrent name conflicts on commit."""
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
    db.delete(collection)
    db.commit()
    return collection.name


# Membership
def _insert_memberships(db: Session, collection_id: int, item_ids: list[int]) -> set[int]:
    """Insert missing memberships and return their item IDs."""
    if not item_ids:
        return set()
    now = utcnow()
    rows = [{"collection_id": collection_id, "item_id": item_id, "added_at": now} for item_id in item_ids]
    dialect = postgresql if db.get_bind().dialect.name == "postgresql" else sqlite
    stmt = dialect.insert(collection_items).values(rows).on_conflict_do_nothing()
    return set(db.scalars(stmt.returning(collection_items.c.item_id)))


def _membership_changed(db: Session, collection: Collection) -> None:
    db.commit()
    if collection.is_shared:
        touch_community()
    db.expire(collection, ["items"])  # the relationship no longer matches the table


def add_items(db: Session, user: User, collection_id: int, item_ids: Iterable[int]) -> AddItemsResult:
    """Add owned items and report existing memberships."""
    collection = get_collection(db, user, collection_id)
    wanted = list(dict.fromkeys(item_ids))
    if not wanted:
        return AddItemsResult()
    titles = dict(db.execute(select(Item.id, Item.title).where(Item.user_id == user.id, Item.id.in_(wanted))).all())
    owned = [item_id for item_id in wanted if item_id in titles]
    inserted = _insert_memberships(db, collection.id, owned)
    if inserted:
        collection.updated_at = utcnow()
        _membership_changed(db, collection)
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
    _membership_changed(db, collection)
    return title


# Public sharing
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def enable_sharing(db: Session, user: User, collection_id: int) -> Collection:
    collection = get_collection(db, user, collection_id)
    if not collection.share_token:
        collection.share_token = secrets.token_urlsafe(18)
        collection.shared_at = utcnow()
        db.commit()
    return collection


def disable_sharing(db: Session, user: User, collection_id: int) -> Collection:
    collection = get_collection(db, user, collection_id)
    collection.share_token = None
    collection.shared_at = None
    db.commit()
    return collection


def get_shared_collection(db: Session, token: str) -> Collection:
    """Look up a collection by its public token (no authentication)."""
    collection = None
    if _TOKEN_RE.fullmatch(token):
        collection = db.scalar(
            select(Collection)
            .where(Collection.share_token == token)
            # Skip private tags in shared views.
            .options(selectinload(Collection.items), joinedload(Collection.owner))
        )
    if collection is None:
        raise NotFoundError("This shared collection link is invalid or sharing has been turned off.")
    return collection


# Collection pages
router = APIRouter(include_in_schema=False)
api_router = APIRouter()


def _render_list(request: Request, db: Session, user: User, status_code: int = 200, **extra) -> Response:
    collections = collection_overview(db, user, covers=True)
    context = {
        "active": "collections",
        "collections": collections,
        # Lets the create form warn about a duplicate name before it is sent.
        "taken_names": [c.name for c in collections],
        "values": {},
        "errors": {},
        "open_create": False,
    }
    return render(request, "collections/list.html", context | extra, status_code)


def _render_detail(
    request: Request, db: Session, user: User, collection: Collection, *,
    media_type: str = "", sort: str = "", page: str = "", status_code: int = 200, **extra,
) -> Response:
    filters = item_filters(media_type=media_type, sort=sort or "title", page=page)
    filters.collection_id = collection.id
    share_url = f"{str(request.base_url).rstrip('/')}/shared/{collection.share_token}"
    context = {
        "active": "collections",
        "collection": collection,
        "filters": filters,
        "query": filters.as_query(),
        "result": list_items(db, user, filters, with_tags=False),
        "available_items": items_not_in_collection(db, user, collection),
        "values": {"name": collection.name, "description": collection.description or ""},
        "errors": {},
        "open_edit": False,
        "share_url": share_url if collection.is_shared else None,
    }
    return render(request, "collections/detail.html", context | extra, status_code)


@router.get("/collections")
def collections_page(request: Request, db: DbSession, user: CurrentUser) -> Response:
    return _render_list(request, db, user)


@router.post("/collections", dependencies=CSRF_PROTECTED)
def submit_new_collection(
    request: Request, db: DbSession, user: CurrentUser, name: str = Form(""), description: str = Form("")
) -> Response:
    values = {"name": name, "description": description}
    try:
        collection = create_collection(db, user, CollectionIn(**values))
    except (ValidationError, ConflictError) as exc:
        return _render_list(request, db, user, 400, values=values, errors=form_errors(exc), open_create=True)
    flash(request, f"Collection “{collection.name}” created. Add some items to it!")
    return redirect(f"/collections/{collection.id}")


@router.get("/collections/{collection_id}")
def collection_page(
    request: Request, collection_id: EntityId, db: DbSession, user: CurrentUser,
    media_type: str = Query("", alias="type"), sort: str = "", page: str = "",
) -> Response:
    collection = get_collection_summary(db, user, collection_id)
    return _render_detail(request, db, user, collection, media_type=media_type, sort=sort, page=page)


@router.post("/collections/{collection_id}/edit", dependencies=CSRF_PROTECTED)
def submit_collection_edit(
    request: Request, collection_id: EntityId, db: DbSession, user: CurrentUser,
    name: str = Form(""), description: str = Form(""),
) -> Response:
    collection = get_collection_summary(db, user, collection_id)
    values = {"name": name, "description": description}
    try:
        collection = update_collection(db, user, collection_id, CollectionIn(**values))
    except (ValidationError, ConflictError) as exc:
        return _render_detail(
            request, db, user, collection, status_code=400, values=values, errors=form_errors(exc), open_edit=True
        )
    flash(request, "Collection updated.")
    return redirect(f"/collections/{collection.id}")


@router.post("/collections/{collection_id}/delete", dependencies=CSRF_PROTECTED)
def submit_collection_deletion(
    request: Request, collection_id: EntityId, db: DbSession, user: CurrentUser
) -> Response:
    name = delete_collection(db, user, collection_id)
    flash(request, f"Collection “{name}” was deleted. Its items are still in your library.", "info")
    return redirect("/collections")


@router.post("/collections/{collection_id}/items", dependencies=CSRF_PROTECTED)
def submit_added_items(
    request: Request, collection_id: EntityId, db: DbSession, user: CurrentUser, form: FormData = Depends(form_data)
) -> Response:
    result = add_items(db, user, collection_id, parse_id_list(form.getlist("item_ids")))
    message, category = result.message(get_collection(db, user, collection_id).name)
    flash(request, message, category)
    return redirect(f"/collections/{collection_id}")


@router.post("/collections/{collection_id}/items/{item_id}/remove", dependencies=CSRF_PROTECTED)
def submit_removed_item(
    request: Request, collection_id: EntityId, item_id: EntityId, db: DbSession, user: CurrentUser
) -> Response:
    title = remove_item(db, user, collection_id, item_id)
    flash(request, f"Removed “{title}” from this collection.", "info")
    return redirect(f"/collections/{collection_id}")


@router.post("/collections/{collection_id}/share", dependencies=CSRF_PROTECTED)
def submit_share(request: Request, collection_id: EntityId, db: DbSession, user: CurrentUser) -> Response:
    collection = enable_sharing(db, user, collection_id)
    flash(request, f"Sharing is on for “{collection.name}”. Copy the link below to share it.")
    return redirect(f"/collections/{collection.id}")


@router.post("/collections/{collection_id}/unshare", dependencies=CSRF_PROTECTED)
def submit_unshare(request: Request, collection_id: EntityId, db: DbSession, user: CurrentUser) -> Response:
    collection = disable_sharing(db, user, collection_id)
    flash(request, f"Sharing is off for “{collection.name}”. The old link no longer works.", "info")
    return redirect(f"/collections/{collection.id}")


# Shared pages (no login required)
NO_INDEX = {"X-Robots-Tag": "noindex, nofollow"}
EMPTY_COLLECTION = "This collection doesn't contain any items yet."


@router.get("/shared/{token}")
def shared_collection_page(request: Request, token: str, db: DbSession, _viewer: OptionalUser) -> Response:
    """Public, read-only view of a shared collection."""
    collection = get_shared_collection(db, token)
    collection.cover_images = [item.image_url for item in collection.items if item.image_url][:MOSAIC_SIZE]
    context = {
        "collection": collection,
        "items": sorted_items(collection),
        "owner_name": collection.owner.name,
        "token": token,
    }
    response = render(request, "shared/collection.html", context)
    response.headers.update(NO_INDEX)
    return response


@router.get("/shared/{token}/export.pdf")
def shared_collection_pdf(token: str, db: DbSession) -> Response:
    """PDF of a shared collection; personal notes and tags are never included."""
    collection = get_shared_collection(db, token)
    db.close()  # release the connection while covers download
    document = pdf.build_items_pdf(
        title=collection.name,
        description=collection.description,
        owner_name=collection.owner.name,
        items=sorted_items(collection),
        include_private=False,
        empty_message=EMPTY_COLLECTION,
        kind="Shared collection",
    )
    return pdf.pdf_response(document, collection.name, NO_INDEX)


# PDF export and JSON API
@api_router.get("/collections/{collection_id}/export.pdf", response_class=Response, tags=["export"])
def export_collection(collection_id: EntityId, db: DbSession, user: CurrentUser) -> Response:
    """Download one collection as a PDF (includes your notes and tags)."""
    collection = get_collection_with_items(db, user, collection_id)
    db.close()  # release the connection while covers download
    document = pdf.build_items_pdf(
        title=collection.name,
        description=collection.description,
        owner_name=user.name,
        items=sorted_items(collection),
        empty_message=EMPTY_COLLECTION,
    )
    return pdf.pdf_response(document, collection.name, {"Cache-Control": "no-store"})


@api_router.get("/api/collections", response_model=list[CollectionOut], tags=["collections"])
def api_list_collections(db: DbSession, user: CurrentUser) -> list[Collection]:
    """List the signed-in user's collections."""
    return collection_overview(db, user)
