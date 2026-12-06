"""Upgrading databases created by earlier versions (``app/migrations.py``).

``create_all()`` never alters existing tables, so these tests build a database the
way an earlier Curio created it, fill it with data that the old rules allowed, and
check that the upgrade fixes it without losing anything.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.database import Base
from app.migrations import upgrade_schema
from app.models.collection import collection_name_key


def _old_database(path, *, membership_primary_key: bool = True):
    """A SQLite database with the schema of the previous release."""
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for index in ("uq_collections_user_name_key", "ix_collection_items_item_id", "ix_item_tags_tag_id",
                      "ix_items_user_created"):
            conn.exec_driver_sql(f"DROP INDEX {index}")
        conn.exec_driver_sql("ALTER TABLE collections DROP COLUMN name_key")
        if not membership_primary_key:
            conn.exec_driver_sql("DROP TABLE collection_items")
            conn.exec_driver_sql(
                "CREATE TABLE collection_items (collection_id INTEGER NOT NULL, item_id INTEGER NOT NULL, "
                "added_at DATETIME NOT NULL)"
            )
        conn.exec_driver_sql(
            "INSERT INTO users (id, username, email, password_hash, created_at, updated_at) VALUES "
            "(1, 'alice', 'alice@example.com', 'x', '2026-01-01', '2026-01-01'), "
            "(2, 'bob', 'bob@example.com', 'x', '2026-01-01', '2026-01-01')"
        )
    return engine


def _add_collection(engine, collection_id, user_id, name, created):
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO collections (id, user_id, name, created_at, updated_at) VALUES (:i, :u, :n, :c, :c)"),
            {"i": collection_id, "u": user_id, "n": name, "c": created.isoformat(" ")},
        )


def _collections(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT id, user_id, name, name_key FROM collections ORDER BY id")).all()


def test_upgrade_adds_name_keys_and_renames_case_duplicates(tmp_path):
    engine = _old_database(tmp_path / "old.db")
    start = datetime(2026, 1, 1)
    # Allowed by the old rule (names had to differ only in exact spelling).
    for collection_id, user_id, name in [
        (1, 1, "Movies"), (2, 1, "movies"), (3, 1, "MOVIES "), (4, 1, "Movies (2)"),
        (5, 1, "Books"), (6, 2, "movies"),
    ]:
        _add_collection(engine, collection_id, user_id, name, start + timedelta(days=collection_id))

    changes = upgrade_schema(engine)

    rows = _collections(engine)
    assert [r.name for r in rows] == ["Movies", "movies (3)", "MOVIES (4)", "Movies (2)", "Books", "movies"]
    assert all(r.name_key == collection_name_key(r.name) for r in rows)
    alice_keys = [r.name_key for r in rows if r.user_id == 1]
    assert len(alice_keys) == len(set(alice_keys))  # unique per user...
    assert rows[-1].name == "movies"  # ...while another user keeps the same name
    assert "added column collections.name_key" in changes
    assert any("renamed duplicate collection #2" in change for change in changes)
    assert "created unique index uq_collections_user_name_key" in changes

    # From now on the database itself refuses a case-variant duplicate.
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO collections (user_id, name, name_key, created_at, updated_at) "
            "VALUES (1, 'BOOKS', 'books', '2026-02-01', '2026-02-01')"
        ))


def test_upgrade_is_idempotent_and_creates_lookup_indexes(tmp_path):
    engine = _old_database(tmp_path / "old.db")
    _add_collection(engine, 1, 1, "Movies", datetime(2026, 1, 1))
    first = upgrade_schema(engine)
    assert {"created index ix_collection_items_item_id", "created index ix_item_tags_tag_id",
            "created index ix_items_user_created"} <= set(first)
    assert upgrade_schema(engine) == []  # nothing left to do
    indexes = {ix["name"] for ix in inspect(engine).get_indexes("collections")}
    assert "uq_collections_user_name_key" in indexes


def test_new_databases_need_no_upgrade(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'new.db').as_posix()}")
    Base.metadata.create_all(engine)
    assert upgrade_schema(engine) == []


def test_upgrade_removes_duplicate_memberships_when_the_table_allowed_them(tmp_path):
    engine = _old_database(tmp_path / "old.db", membership_primary_key=False)
    _add_collection(engine, 1, 1, "Movies", datetime(2026, 1, 1))
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO items (id, user_id, media_type, title, genres, keywords, external_source, is_favourite, "
            "status, created_at, updated_at) VALUES "
            "(1, 1, 'movie', 'Interstellar', '', '', 'manual', 0, 'completed', '2026-01-01', '2026-01-01'), "
            "(2, 1, 'movie', 'Inception', '', '', 'manual', 0, 'completed', '2026-01-01', '2026-01-01')"
        )
        conn.exec_driver_sql(
            "INSERT INTO collection_items (collection_id, item_id, added_at) VALUES "
            "(1, 1, '2026-01-01'), (1, 1, '2026-01-02'), (1, 1, '2026-01-03'), (1, 2, '2026-01-01')"
        )

    changes = upgrade_schema(engine)

    assert "removed 2 duplicate collection membership(s)" in changes
    with engine.connect() as conn:
        pairs = conn.execute(text("SELECT collection_id, item_id FROM collection_items ORDER BY item_id")).all()
    assert [tuple(p) for p in pairs] == [(1, 1), (1, 2)]
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO collection_items (collection_id, item_id, added_at) VALUES (1, 2, '2026-02-01')")
