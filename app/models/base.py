from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Registry for all Curio tables."""


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite has no native time-zone support)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
