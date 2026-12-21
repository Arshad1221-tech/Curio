from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, Table

from app.models.base import Base, utcnow


# Associations

# An item can carry many tags; a tag can label many items.
item_tags = Table(
    "item_tags",
    Base.metadata,
    Column("item_id", Integer, ForeignKey("items.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    # The primary key serves lookups by item; this one serves lookups by tag.
    Index("ix_item_tags_tag_id", "tag_id"),
)

# Each item can appear once per collection.
collection_items = Table(
    "collection_items",
    Base.metadata,
    Column("collection_id", Integer, ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True),
    Column("item_id", Integer, ForeignKey("items.id", ondelete="CASCADE"), primary_key=True),
    Column("added_at", DateTime, default=utcnow, nullable=False),
    # Reverse lookup by item.
    Index("ix_collection_items_item_id", "item_id"),
)
