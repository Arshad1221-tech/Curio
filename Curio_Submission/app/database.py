"""Database engine, sessions and idempotent schema upgrades."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request
from sqlalchemy import create_engine, event, exc, inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.core import get_settings
from app.models.models import Base, collection_name_key


# --- Database ---------------------------------------------------------------------------

# A pooled PostgreSQL connection is tested with a ping only after it has been idle this long.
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
    """Create missing tables, then upgrade existing ones.

    Returns a description of each upgrade step that changed something.
    """
    target = bind or engine
    # create_all() checks every table separately; one listing is enough when they all exist.
    with target.connect() as conn:
        existing = set(inspect(conn).get_table_names())
    if not set(Base.metadata.tables) <= existing:
        Base.metadata.create_all(bind=target)
    return upgrade_schema(target)


# --- Migrations -------------------------------------------------------------------------
# Bring an existing database up to date with the current models.
#
# ``Base.metadata.create_all()`` only creates *missing tables*; it never changes a
# table that already exists. Databases created by earlier versions of Curio
# therefore need these steps, which run automatically at start-up (see
# ``app.database.init_db``) and can also be run by hand::
#
#     python -m scripts.init_db
#
# Every step checks the current schema first, so running the upgrade again, or
# on a brand-new database, changes nothing. Works on SQLite and PostgreSQL.
#
# Steps
# -----
# 1. ``collections.name_key``: adds the column, fills it in, and renames any
#    collections whose names differ only by case or spacing ("Movies" and
#    "movies " for the same user). The oldest one keeps its name; later ones
#    become "movies (2)", "movies (3)" and so on, so no collection or item is
#    lost. Then the unique index ``uq_collections_user_name_key`` is created.
# 2. ``collection_items``: makes sure an item can appear only once in a
#    collection. Databases made by Curio already enforce this with a composite
#    primary key; for any database that does not, duplicate rows are removed
#    (keeping one) and a unique index is added.
# 3. Indexes that speed up common lookups.

logger = logging.getLogger("curio.migrations")

NAME_KEY_INDEX = "uq_collections_user_name_key"
MEMBERSHIP_INDEX = "uq_collection_items_collection_item"
# (index name, table, columns) for plain lookup indexes.
LOOKUP_INDEXES = (
    ("ix_collection_items_item_id", "collection_items", ("item_id",)),
    ("ix_item_tags_tag_id", "item_tags", ("tag_id",)),
    ("ix_items_user_created", "items", ("user_id", "created_at")),
)
MAX_NAME_LENGTH = 100


def _is_current(conn: Connection) -> bool:
    """One quick query: do all the indexes the upgrade creates exist already?

    The unique name index is created only after ``name_key`` has been filled in
    and duplicates renamed, so its presence means steps 1-3 have all run. This
    keeps start-up fast against a distant database (inspecting every table
    costs a dozen round trips).
    """
    expected = {NAME_KEY_INDEX, *(name for name, _, _ in LOOKUP_INDEXES)}
    if conn.dialect.name == "postgresql":
        found = conn.execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND indexname = ANY(:names)"),
            {"names": sorted(expected)},
        ).scalars()
    elif conn.dialect.name == "sqlite":
        found = conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'")).scalars()
    else:
        return False
    return expected <= set(found)


def upgrade_schema(engine: Engine) -> list[str]:
    """Apply every pending upgrade step. Returns a description of each change made."""
    changes: list[str] = []
    with engine.begin() as conn:
        if _is_current(conn):
            return changes
        tables = set(inspect(conn).get_table_names())
        if "collections" in tables:
            changes += _collection_name_keys(conn)
        if "collection_items" in tables:
            changes += _unique_memberships(conn)
        changes += _lookup_indexes(conn, tables)
    for change in changes:
        logger.info("Database upgrade: %s", change)
    return changes


# --- Helpers --------------------------------------------------------------------
def _columns(conn: Connection, table: str) -> set[str]:
    return {column["name"] for column in inspect(conn).get_columns(table)}


def _has_unique(conn: Connection, table: str, columns: set[str]) -> bool:
    """True when a primary key, unique constraint or unique index covers exactly ``columns``."""
    inspector = inspect(conn)
    if set(inspector.get_pk_constraint(table).get("constrained_columns") or []) == columns:
        return True
    if any(set(uc["column_names"]) == columns for uc in inspector.get_unique_constraints(table)):
        return True
    return any(ix.get("unique") and set(ix["column_names"]) == columns for ix in inspector.get_indexes(table))


def _has_index(conn: Connection, table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in inspect(conn).get_indexes(table))


def _dedupe_name(base: str, number: int) -> str:
    suffix = f" ({number})"
    return base[: MAX_NAME_LENGTH - len(suffix)].rstrip() + suffix


# --- Step 1: case- and space-insensitive collection names -------------------------
def _collection_name_keys(conn: Connection) -> list[str]:
    changes: list[str] = []
    if "name_key" not in _columns(conn, "collections"):
        conn.execute(text("ALTER TABLE collections ADD COLUMN name_key VARCHAR(300)"))
        changes.append("added column collections.name_key")

    rows = conn.execute(
        text("SELECT id, user_id, name, name_key FROM collections ORDER BY user_id, created_at, id")
    ).all()
    by_user: dict[int, list] = defaultdict(list)
    for row in rows:
        by_user[row.user_id].append(row)

    filled = 0
    for user_id, user_rows in by_user.items():
        reserved = {collection_name_key(row.name) for row in user_rows}  # never rename *into* another name
        kept: set[str] = set()
        for row in user_rows:  # oldest first, so the oldest collection keeps its name
            key = collection_name_key(row.name)
            name = row.name
            if key in kept:
                number = 2
                while collection_name_key(_dedupe_name(row.name, number)) in reserved | kept:
                    number += 1
                name = _dedupe_name(row.name, number)
                key = collection_name_key(name)
                changes.append(
                    f"renamed duplicate collection #{row.id} of user #{user_id} from {row.name!r} to {name!r}"
                )
            kept.add(key)
            if name != row.name or row.name_key != key:
                conn.execute(
                    text("UPDATE collections SET name = :name, name_key = :key WHERE id = :id"),
                    {"name": name, "key": key, "id": row.id},
                )
                filled += name == row.name
    if filled:
        changes.append(f"filled in name_key for {filled} collection(s)")

    if conn.dialect.name == "postgresql":
        nullable = next(c["nullable"] for c in inspect(conn).get_columns("collections") if c["name"] == "name_key")
        if nullable:
            conn.execute(text("ALTER TABLE collections ALTER COLUMN name_key SET NOT NULL"))
            changes.append("made collections.name_key NOT NULL")

    if not _has_unique(conn, "collections", {"user_id", "name_key"}):
        conn.execute(text(f"CREATE UNIQUE INDEX {NAME_KEY_INDEX} ON collections (user_id, name_key)"))
        changes.append(f"created unique index {NAME_KEY_INDEX}")
    return changes


# --- Step 2: an item appears at most once per collection ---------------------------
def _unique_memberships(conn: Connection) -> list[str]:
    if _has_unique(conn, "collection_items", {"collection_id", "item_id"}):
        return []  # the composite primary key already guarantees it
    changes: list[str] = []
    if conn.dialect.name == "postgresql":
        removed = conn.execute(text(
            "DELETE FROM collection_items a USING collection_items b "
            "WHERE a.ctid > b.ctid AND a.collection_id = b.collection_id AND a.item_id = b.item_id"
        )).rowcount
    else:
        removed = conn.execute(text(
            "DELETE FROM collection_items WHERE rowid NOT IN "
            "(SELECT min(rowid) FROM collection_items GROUP BY collection_id, item_id)"
        )).rowcount
    if removed:
        changes.append(f"removed {removed} duplicate collection membership(s)")
    conn.execute(text(f"CREATE UNIQUE INDEX {MEMBERSHIP_INDEX} ON collection_items (collection_id, item_id)"))
    changes.append(f"created unique index {MEMBERSHIP_INDEX}")
    return changes


# --- Step 3: lookup indexes -----------------------------------------------------------
def _lookup_indexes(conn: Connection, tables: set[str]) -> list[str]:
    changes: list[str] = []
    for name, table, columns in LOOKUP_INDEXES:
        if table in tables and not _has_index(conn, table, name):
            conn.execute(text(f"CREATE INDEX {name} ON {table} ({', '.join(columns)})"))
            changes.append(f"created index {name}")
    return changes
