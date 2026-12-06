"""Many-to-many association tables."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, Table

from app.database import Base
from app.models.base import utcnow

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
