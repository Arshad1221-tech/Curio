"""Collection management: create, rename, delete and organise items."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ConflictError, NotFoundError
from app.models import Collection, Item, User, collection_items
from app.models.base import utcnow
from app.schemas.collection import CollectionIn


def list_collections(db: Session, user: User) -> list[Collection]:
    stmt = (
        select(Collection)
        .where(Collection.user_id == user.id)
        .options(selectinload(Collection.items))
        .order_by(func.lower(Collection.name))
    )
    return list(db.scalars(stmt).all())


def collection_sizes(db: Session, user: User, limit: int = 5) -> list[tuple[Collection, int]]:
    """The user's largest collections with their item counts (for the dashboard)."""
    item_count = func.count(collection_items.c.item_id)
    stmt = (
        select(Collection, item_count)
        .outerjoin(collection_items, collection_items.c.collection_id == Collection.id)
        .where(Collection.user_id == user.id)
        .group_by(Collection.id)
        .order_by(item_count.desc(), func.lower(Collection.name))
        .limit(limit)
    )
    return [(collection, count) for collection, count in db.execute(stmt).all()]


def get_collection(db: Session, user: User, collection_id: int) -> Collection:
    collection = db.get(Collection, collection_id)
    if collection is None or collection.user_id != user.id:
        raise NotFoundError("That collection doesn't exist or doesn't belong to you.")
    return collection


def sorted_items(collection: Collection) -> list[Item]:
    """Items of a collection ordered by type, then title (used for pages and PDFs)."""
    return sorted(collection.items, key=lambda i: (i.media_type, i.title.lower()))


def _ensure_unique_name(db: Session, user: User, name: str, exclude_id: int | None = None) -> None:
    stmt = select(Collection.id).where(Collection.user_id == user.id, func.lower(Collection.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(Collection.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise ConflictError(f"You already have a collection called “{name}”.", field="name")


def _commit_unique(db: Session, name: str) -> None:
    """Commit, turning a race on the unique (user, name) constraint into a friendly error."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"You already have a collection called “{name}”.", field="name") from exc


def create_collection(db: Session, user: User, data: CollectionIn) -> Collection:
    _ensure_unique_name(db, user, data.name)
    collection = Collection(user_id=user.id, name=data.name, description=data.description)
    db.add(collection)
    _commit_unique(db, data.name)
    db.refresh(collection)
    return collection


def update_collection(db: Session, user: User, collection_id: int, data: CollectionIn) -> Collection:
    collection = get_collection(db, user, collection_id)
    _ensure_unique_name(db, user, data.name, exclude_id=collection.id)
    collection.name = data.name
    collection.description = data.description
    _commit_unique(db, data.name)
    db.refresh(collection)
    return collection


def delete_collection(db: Session, user: User, collection_id: int) -> str:
    """Delete a collection. Items stay in the library; only the grouping is removed."""
    collection = get_collection(db, user, collection_id)
    name = collection.name
    db.delete(collection)
    db.commit()
    return name


def add_items(db: Session, user: User, collection_id: int, item_ids: Iterable[int]) -> int:
    collection = get_collection(db, user, collection_id)
    current = {item.id for item in collection.items}
    wanted = set(item_ids) - current
    if not wanted:
        return 0
    new_items = db.scalars(select(Item).where(Item.user_id == user.id, Item.id.in_(wanted))).all()
    if new_items:
        collection.items.extend(new_items)
        collection.updated_at = utcnow()
        db.commit()
    return len(new_items)


def remove_item(db: Session, user: User, collection_id: int, item_id: int) -> str:
    collection = get_collection(db, user, collection_id)
    for item in list(collection.items):
        if item.id == item_id:
            collection.items.remove(item)
            collection.updated_at = utcnow()
            db.commit()
            return item.title
    raise NotFoundError("That item isn't in this collection.")


def items_not_in_collection(db: Session, user: User, collection: Collection) -> list[Item]:
    member_ids = [item.id for item in collection.items]
    stmt = select(Item).where(Item.user_id == user.id)
    if member_ids:
        stmt = stmt.where(Item.id.not_in(member_ids))
    return list(db.scalars(stmt.order_by(func.lower(Item.title))).all())
