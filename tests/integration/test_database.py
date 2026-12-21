from __future__ import annotations

import pytest

from sqlalchemy import event, insert
from sqlalchemy.exc import IntegrityError

from app.database import engine, SessionLocal
from app.models import Collection, collection_items
from app.services import user_service
from tests.helpers import add_members, collection_id_from, create_item, create_rated_item, post_collection


def test_database_index_rejects_duplicates_even_without_the_service(logged_in):
    with SessionLocal() as db:
        user = user_service.get_user_by_username(db, "alice")
        db.add(Collection(user_id=user.id, name="Movies"))
        db.commit()
        db.add(Collection(user_id=user.id, name="MOVIES"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_database_rejects_a_duplicate_membership_row(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    add_members(logged_in, collection_id, item_id)
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(insert(collection_items).values(collection_id=collection_id, item_id=item_id))
        db.commit()


def test_read_pages_use_autocommit_and_writes_use_transactions(logged_in):
    isolation: list[str | None] = []

    def record(conn, *_args):
        isolation.append(conn.get_execution_options().get("isolation_level"))

    event.listen(engine, "before_cursor_execute", record)
    try:
        logged_in.get("/items")
        reads = list(isolation)
        isolation.clear()
        create_rated_item(logged_in, "Arrival")
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert reads and set(reads) == {"AUTOCOMMIT"}
    assert None in isolation  # the POST ran in an ordinary transaction
