"""SQLAlchemy models and shared association tables."""

from __future__ import annotations

import unicodedata
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, validates

from app.core.core import DEFAULT_STATUS, MEDIA_TYPES, STATUSES

class Base(DeclarativeBase):
    """Registry for all Curio tables."""


# --- Base -------------------------------------------------------------------------------

def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite has no native time-zone support)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- Associations -----------------------------------------------------------------------

# An item can carry many tags; a tag can label many items.
item_tags = Table(
    "item_tags",
    Base.metadata,
    Column("item_id", Integer, ForeignKey("items.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    # The primary key serves lookups by item; this one serves lookups by tag.
    Index("ix_item_tags_tag_id", "tag_id"),
)

# An item can belong to many collections; a collection holds many items.
# The composite primary key means an item can appear only once in a collection
# (the same item can still be in any number of different collections).
collection_items = Table(
    "collection_items",
    Base.metadata,
    Column("collection_id", Integer, ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True),
    Column("item_id", Integer, ForeignKey("items.id", ondelete="CASCADE"), primary_key=True),
    Column("added_at", DateTime, default=utcnow, nullable=False),
    # The primary key serves lookups by collection; this one serves "which collections hold this item".
    Index("ix_collection_items_item_id", "item_id"),
)


# --- User -------------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(30), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(80))
    bio: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    items: Mapped[list["Item"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )
    collections: Mapped[list["Collection"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )
    tags: Mapped[list["Tag"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def name(self) -> str:
        """Friendly name shown in the interface."""
        return self.display_name or self.username

    @property
    def initials(self) -> str:
        parts = self.name.split()
        letters = "".join(p[0] for p in parts[:2]) if parts else self.username[:2]
        return letters.upper()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User id={self.id} username={self.username!r}>"


# --- Tag --------------------------------------------------------------------------------

class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_tags_user_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(40), nullable=False)

    owner: Mapped["User"] = relationship(back_populates="tags")
    items: Mapped[list["Item"]] = relationship(secondary=item_tags, back_populates="tags")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Tag id={self.id} name={self.name!r}>"


# --- Item -------------------------------------------------------------------------------

def _split_csv(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (
        CheckConstraint("rating IS NULL OR (rating >= 1 AND rating <= 5)", name="ck_items_rating_range"),
        Index("ix_items_user_media_type", "user_id", "media_type"),
        Index("ix_items_user_created", "user_id", "created_at"),  # "recently added" lists
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)

    media_type: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    creator: Mapped[str | None] = mapped_column(String(255))
    release_year: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    # Comma-separated lists (normalised by the service layer). Genres and keywords
    # come from metadata APIs or manual input and feed the recommendation engine.
    genres: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    keywords: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(1000))

    external_source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(100))
    external_url: Mapped[str | None] = mapped_column(String(1000))

    rating: Mapped[int | None] = mapped_column(Integer)
    is_favourite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=DEFAULT_STATUS, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    owner: Mapped["User"] = relationship(back_populates="items")
    tags: Mapped[list["Tag"]] = relationship(
        secondary=item_tags, back_populates="items", order_by="Tag.name"
    )
    collections: Mapped[list["Collection"]] = relationship(
        secondary=collection_items, back_populates="items", order_by="Collection.name"
    )

    # --- Convenience properties used by templates and services -----------------
    @property
    def genre_list(self) -> list[str]:
        return _split_csv(self.genres)

    @property
    def keyword_list(self) -> list[str]:
        return _split_csv(self.keywords)

    @property
    def tag_names(self) -> list[str]:
        return [tag.name for tag in self.tags]

    @property
    def media_label(self) -> str:
        return MEDIA_TYPES.get(self.media_type, MEDIA_TYPES["other"])["label"]

    @property
    def media_icon(self) -> str:
        return MEDIA_TYPES.get(self.media_type, MEDIA_TYPES["other"])["icon"]

    @property
    def creator_label(self) -> str:
        return MEDIA_TYPES.get(self.media_type, MEDIA_TYPES["other"])["creator"]

    @property
    def status_label(self) -> str:
        return STATUSES.get(self.status, self.status)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Item id={self.id} type={self.media_type} title={self.title!r}>"


# --- Collection -------------------------------------------------------------------------

# Case folding can lengthen text ("ß" -> "ss"), so the key column is wider than the 100-character name.
NAME_KEY_LENGTH = 300


def clean_collection_name(name: str) -> str:
    """The name as stored and displayed: trimmed, with runs of whitespace collapsed."""
    return " ".join(name.split())


def collection_name_key(name: str) -> str:
    """Comparison key for duplicate detection.

    "Movies", "movies", "MOVIES" and "  Movies  " all share the key "movies".
    NFKC folds look-alike Unicode forms and ``casefold`` handles non-English
    letters (e.g. "STRASSE" and "straße"), which SQL ``lower()`` does not do the
    same way on every database, so the key is computed here and stored.
    """
    return clean_collection_name(unicodedata.normalize("NFKC", name)).casefold()[:NAME_KEY_LENGTH]


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_collections_user_name"),
        # The real duplicate guard: one name per user, ignoring case and spacing. A unique
        # index (not a table constraint) so new and upgraded databases get the same object;
        # app/migrations.py adds it to databases created by earlier versions.
        Index("uq_collections_user_name_key", "user_id", "name_key", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Kept in sync with ``name`` automatically (see ``_sync_name_key``).
    name_key: Mapped[str] = mapped_column(String(NAME_KEY_LENGTH), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    # A non-null, unguessable token means the collection is publicly shared.
    share_token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    shared_at: Mapped[datetime | None] = mapped_column(DateTime)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    owner: Mapped["User"] = relationship(back_populates="collections")
    items: Mapped[list["Item"]] = relationship(
        secondary=collection_items, back_populates="collections", order_by="Item.title"
    )

    # Filled in by list queries (services.collection_overview) so that pages
    # showing counts and mosaics don't have to load every item of every collection.
    _item_count_value = None
    _cover_images_value = None
    has_item = False  # set by collection_overview(member_of=...)

    @validates("name")
    def _sync_name_key(self, _key: str, value: str) -> str:
        self.name_key = collection_name_key(value)
        return value

    @property
    def is_shared(self) -> bool:
        return self.share_token is not None

    @property
    def item_count(self) -> int:
        if self._item_count_value is not None:
            return self._item_count_value
        return len(self.items)

    @property
    def cover_images(self) -> list[str]:
        """Up to four cover images for a collection mosaic."""
        if self._cover_images_value is not None:
            return self._cover_images_value
        return [item.image_url for item in self.items if item.image_url][:4]

    def annotate(self, *, item_count: int | None = None, cover_images: list[str] | None = None) -> Collection:
        """Attach precomputed values (they are not stored in the database)."""
        if item_count is not None:
            self._item_count_value = item_count
        if cover_images is not None:
            self._cover_images_value = cover_images
        return self

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Collection id={self.id} name={self.name!r}>"
