"""Collection management: create, rename, delete and organise items.

Duplicate protection
--------------------
* **Names** - a user can't have two collections whose names differ only by case or
  spacing ("Movies", "movies", "MOVIES", "Movies  "). Names are compared through
  ``Collection.name_key`` and the unique index ``uq_collections_user_name_key``
  backs the check up, so two simultaneous requests can't both succeed. Different
  users may use the same name.
* **Membership** - an item can be in a collection only once (composite primary
  key on ``collection_items``). Adding uses ``INSERT ... ON CONFLICT DO NOTHING``,
  so repeated clicks and simultaneous requests are harmless. The same item may
  belong to any number of *different* collections.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import delete, exists, func, insert, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only, selectinload

from app.core.errors import ConflictError, NotFoundError
from app.models import Collection, Item, User, collection_items
from app.models.base import utcnow
from app.models.collection import collection_name_key
from app.schemas.collection import CollectionIn
from app.services import library_versions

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
        library_versions.touch_community()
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
        library_versions.touch_community()
    db.expire(collection, ["items"])
    return title
