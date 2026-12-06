"""Bring an existing database up to date with the current models.

``Base.metadata.create_all()`` only creates *missing tables*; it never changes a
table that already exists. Databases created by earlier versions of Curio
therefore need these steps, which run automatically at start-up (see
``app.database.init_db``) and can also be run by hand::

    python -m scripts.init_db

Every step checks the current schema first, so running the upgrade again, or
on a brand-new database, changes nothing. Works on SQLite and PostgreSQL.

Steps
-----
1. ``collections.name_key``: adds the column, fills it in, and renames any
   collections whose names differ only by case or spacing ("Movies" and
   "movies " for the same user). The oldest one keeps its name; later ones
   become "movies (2)", "movies (3)" and so on, so no collection or item is
   lost. Then the unique index ``uq_collections_user_name_key`` is created.
2. ``collection_items``: makes sure an item can appear only once in a
   collection. Databases made by Curio already enforce this with a composite
   primary key; for any database that does not, duplicate rows are removed
   (keeping one) and a unique index is added.
3. Indexes that speed up common lookups.
"""

from __future__ import annotations

import logging
from collections import defaultdict

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from app.models.collection import collection_name_key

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
