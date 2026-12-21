from __future__ import annotations

import unicodedata
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.models.associations import collection_items
from app.models.base import Base, utcnow


# Collection

# Case folding can expand names, e.g. ß to ss.
NAME_KEY_LENGTH = 300


def clean_collection_name(name: str) -> str:
    """The name as stored and displayed: trimmed, with runs of whitespace collapsed."""
    return " ".join(name.split())


def collection_name_key(name: str) -> str:
    """Normalise spacing, Unicode and case for duplicate detection."""
    return clean_collection_name(unicodedata.normalize("NFKC", name)).casefold()[:NAME_KEY_LENGTH]


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_collections_user_name"),
        # Upgrades create the same per-user name index.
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

    # List queries preload counts and covers.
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
