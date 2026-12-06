"""Database engine, session factory and initialisation helpers (SQLAlchemy 2.0)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request
from sqlalchemy import create_engine, event, exc, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

# A pooled PostgreSQL connection is tested with a ping only after it has been idle this long.
PING_AFTER_IDLE_SECONDS = 30.0
# Requests that only read data. Their sessions run in autocommit mode (see ``get_db``).
READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class Base(DeclarativeBase):
    """Declarative base class for all Curio ORM models."""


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
    """Use the psycopg 3 driver for PostgreSQL URLs (e.g. the ones Neon provides).

    ``postgres://`` and plain ``postgresql://`` would otherwise make SQLAlchemy
    look for the older psycopg2 package.
    """
    for prefix in ("postgres://", "postgresql://"):
        if database_url.startswith(prefix):
            return "postgresql+psycopg://" + database_url[len(prefix):]
    return database_url


def _ping_idle_connections(new_engine: Engine) -> None:
    """Test a pooled connection before reuse, but only when it has been sitting idle.

    Hosted PostgreSQL (e.g. Neon) drops idle connections and suspends idle
    databases, so a connection that has not been used for a while may be dead.
    SQLAlchemy's ``pool_pre_ping`` would test *every* checkout, which costs one
    network round trip per request: about a quarter of a second when the
    database is in a distant region. A connection returned to the pool moments
    ago is still alive, so the test is skipped for it.
    """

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

    # Every round trip to a hosted database counts, so the pool keeps reusing the most
    # recently used connection (LIFO) and only re-tests connections that sat idle.
    # Opening a new connection costs several round trips (TCP, TLS, authentication),
    # so connections are recycled every 30 minutes rather than every 5.
    new_engine = create_engine(database_url, pool_use_lifo=True, pool_recycle=1800)
    _ping_idle_connections(new_engine)
    return new_engine


engine = build_engine(get_settings().database_url)
# Read-only requests use autocommit: PostgreSQL then needs no BEGIN before the first
# query and no ROLLBACK afterwards, saving two network round trips per page view.
read_engine = engine.execution_options(isolation_level="AUTOCOMMIT")

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
ReadSessionLocal = sessionmaker(bind=read_engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency that yields a database session per request.

    GET requests only read, so they get an autocommit session. Requests that
    change data (POST) get an ordinary transaction, committed by the services.
    """
    factory = ReadSessionLocal if request.method in READ_ONLY_METHODS else SessionLocal
    db = factory()
    try:
        yield db
    finally:
        db.close()


def init_db(bind: Engine | None = None) -> list[str]:
    """Create missing tables, then upgrade existing ones (see ``app/migrations.py``).

    Returns a description of each upgrade step that changed something.
    """
    from app import models  # noqa: F401  (import registers the models on Base.metadata)
    from app.migrations import upgrade_schema

    target = bind or engine
    # create_all() checks every table separately; one listing is enough when they all exist.
    with target.connect() as conn:
        existing = set(inspect(conn).get_table_names())
    if not set(Base.metadata.tables) <= existing:
        Base.metadata.create_all(bind=target)
    return upgrade_schema(target)
