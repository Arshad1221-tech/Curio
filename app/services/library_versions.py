"""Version numbers that change whenever a user's library or the community pool changes.

Cached results (recommendations) remember the versions they were computed
from; when a version has moved on, the cached result is out of date and is
recomputed on next use.

Versions are bumped automatically after a successful commit that inserted,
changed or deleted items, tags or collections (SQLAlchemy session events), so
service functions don't have to remember to do it. Code that changes rows with
bulk Core statements calls ``touch_library`` / ``touch_community`` itself.

The numbers live in this process. If Curio ever runs as several worker
processes, caches built on them also expire after a few minutes (see
``recommendation_service.CACHE_SECONDS``), so other workers catch up shortly.
"""

from __future__ import annotations

import threading

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import Collection, Item, Tag, User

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
