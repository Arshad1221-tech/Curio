from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request
from sqlalchemy import create_engine, event, exc, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.migrations import upgrade_schema
from app.models import Base


# Database

# Ping only idle PostgreSQL connections.
PING_AFTER_IDLE_SECONDS = 30.0
# Requests that only read data. Their sessions run in autocommit mode (see ``get_db``).
READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _ensure_sqlite_directory(database_url: str) -> None:
    """Create the parent folder of a file-based SQLite database if needed."""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return
    path = database_url[len(prefix):]
    if not path or path == ":memory:":
        return
    Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)


def normalise_database_url(database_url: str) -> str:
    """Use psycopg 3 for PostgreSQL URLs."""
    for prefix in ("postgres://", "postgresql://"):
        if database_url.startswith(prefix):
            return "postgresql+psycopg://" + database_url[len(prefix):]
    return database_url


def _ping_idle_connections(new_engine: Engine) -> None:
    """Ping pooled connections only after an idle period."""

    @event.listens_for(new_engine, "connect")
    def _fresh(_dbapi_connection, record) -> None:  # pragma: no cover - driver hook
        record.info["curio_last_used"] = time.monotonic()

    @event.listens_for(new_engine, "checkin")
    def _returned(_dbapi_connection, record) -> None:  # pragma: no cover - driver hook
        record.info["curio_last_used"] = time.monotonic()

    @event.listens_for(new_engine, "checkout")
    def _test_if_idle(dbapi_connection, record, _proxy) -> None:  # pragma: no cover - driver hook
        last_used = record.info.get("curio_last_used")
        if last_used is not None and time.monotonic() - last_used < PING_AFTER_IDLE_SECONDS:
            return
        try:
            new_engine.dialect.do_ping(dbapi_connection)
        except Exception as error:  # the pool discards the dead connection and opens a new one
            raise exc.DisconnectionError("Database connection was closed while idle") from error


def build_engine(database_url: str) -> Engine:
    """Create an engine for SQLite (local default) or PostgreSQL (e.g. Neon)."""
    database_url = normalise_database_url(database_url)
    is_sqlite = database_url.startswith("sqlite")
    _ensure_sqlite_directory(database_url)
    if is_sqlite:
        new_engine = create_engine(database_url, connect_args={"check_same_thread": False})

        @event.listens_for(new_engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _record) -> None:  # pragma: no cover - driver hook
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return new_engine

    # Reuse warm connections before opening new ones.
    new_engine = create_engine(database_url, pool_use_lifo=True, pool_recycle=1800)
    _ping_idle_connections(new_engine)
    return new_engine


engine = build_engine(get_settings().database_url)
# Read-only requests skip transaction round trips.
read_engine = engine.execution_options(isolation_level="AUTOCOMMIT")

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
ReadSessionLocal = sessionmaker(bind=read_engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db(request: Request) -> Iterator[Session]:
    """Use autocommit for reads and transactions for writes."""
    factory = ReadSessionLocal if request.method in READ_ONLY_METHODS else SessionLocal
    db = factory()
    try:
        yield db
    finally:
        db.close()


def init_db(bind: Engine | None = None) -> list[str]:
    """Create missing tables and upgrade older schemas."""
    target = bind or engine
    # Avoid checking each table separately.
    with target.connect() as conn:
        existing = set(inspect(conn).get_table_names())
    if not set(Base.metadata.tables) <= existing:
        Base.metadata.create_all(bind=target)
    return upgrade_schema(target)
