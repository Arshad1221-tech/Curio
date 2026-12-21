from __future__ import annotations

import threading

from app.core.exceptions import ConflictError
from app.database import SessionLocal
from app.schemas.collection import CollectionIn
from app.services import collection_service, user_service
from tests.helpers import (
    collection_id_from,
    collection_names,
    create_item,
    extract_csrf,
    membership_count,
    post_collection,
)


def test_simultaneous_creates_make_one_collection(logged_in, monkeypatch):
    """Synchronise the inserts to test concurrent duplicate protection."""
    original = collection_service.find_by_name
    barrier = threading.Barrier(4)

    def check_then_wait(*args, **kwargs):
        found = original(*args, **kwargs)
        barrier.wait(timeout=10)
        return found

    monkeypatch.setattr(collection_service, "find_by_name", check_then_wait)
    outcomes: list[str] = []

    def create(name):
        with SessionLocal() as db:
            user = user_service.get_user_by_username(db, "alice")
            try:
                collection_service.create_collection(db, user, CollectionIn(name=name))
                outcomes.append("created")
            except ConflictError as exc:
                assert "already have a collection" in exc.message
                outcomes.append("duplicate")

    threads = [threading.Thread(target=create, args=(name,)) for name in ("Movies", "movies", "MOVIES ", " Movies")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["created", "duplicate", "duplicate", "duplicate"]
    assert len(collection_names()) == 1


def test_simultaneous_adds_keep_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    barrier = threading.Barrier(6)
    results = []
    errors = []

    def add():
        try:
            with SessionLocal() as db:
                user = user_service.get_user_by_username(db, "alice")
                barrier.wait(timeout=10)
                results.append(collection_service.add_items(db, user, collection_id, [item_id]))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=add) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors, errors
    assert sorted(len(r.added) for r in results) == [0, 0, 0, 0, 0, 1]
    assert sum(len(r.already) for r in results) == 5
    assert membership_count(collection_id, item_id) == 1


def test_simultaneous_http_submissions_keep_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    barrier = threading.Barrier(5)
    statuses = []

    def submit():
        barrier.wait(timeout=10)
        response = logged_in.post(f"/collections/{collection_id}/items",
                                  data={"csrf_token": token, "item_ids": [str(item_id)]}, follow_redirects=False)
        statuses.append(response.status_code)

    threads = [threading.Thread(target=submit) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert statuses == [303] * 5  # no server errors
    assert membership_count(collection_id, item_id) == 1
