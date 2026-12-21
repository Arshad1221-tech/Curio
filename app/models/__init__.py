"""Load every mapped class before using the ORM registry."""

from app.models.associations import collection_items, item_tags
from app.models.base import Base, utcnow
from app.models.collection import Collection, collection_name_key
from app.models.item import Item, Tag
from app.models.user import User

__all__ = ["Base", "Collection", "Item", "Tag", "User", "collection_items", "collection_name_key", "item_tags", "utcnow"]
