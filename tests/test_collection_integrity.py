"""Duplicate protection: collection names (per user, ignoring case and spacing) and
collection membership (an item at most once per collection), including repeated and
simultaneous requests."""

from __future__ import annotations

import re
import threading

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError
from app.database import SessionLocal
from app.models import Collection, Item, collection_items
from app.models.collection import collection_name_key
from app.schemas.collection import CollectionIn
from app.schemas.user import UserCreate
from app.services import collection_service, user_service
from tests.conftest import extract_csrf


# --- Helpers ---------------------------------------------------------------------------
def _create_collection(client, name, description=""):
    token = extract_csrf(client.get("/collections").text)
    return client.post(
        "/collections", data={"csrf_token": token, "name": name, "description": description}, follow_redirects=False
    )


def _create_item(client, title, media_type="movie"):
    token = extract_csrf(client.get("/items/new").text)
    response = client.post(
        "/items/new",
        data={"csrf_token": token, "media_type": media_type, "title": title, "status": "completed"},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def _add(client, collection_id, *item_ids, follow=True):
    token = extract_csrf(client.get(f"/collections/{collection_id}").text)
    return client.post(
        f"/collections/{collection_id}/items",
        data={"csrf_token": token, "item_ids": [str(i) for i in item_ids]},
        follow_redirects=follow,
    )


def _collection_id(response) -> int:
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def _names(username="alice"):
    with SessionLocal() as db:
        user = user_service.get_user_by_username(db, username)
        return sorted(db.scalars(select(Collection.name).where(Collection.user_id == user.id)))


def _membership_rows(collection_id, item_id):
    with SessionLocal() as db:
        return db.scalar(
            select(func.count()).select_from(collection_items).where(
                collection_items.c.collection_id == collection_id, collection_items.c.item_id == item_id
            )
        )


def _register(username):
    with SessionLocal() as db:
        return user_service.register_user(
            db,
            UserCreate(username=username, email=f"{username}@example.com", password="Password123",
                       confirm_password="Password123"),
        ).id


# --- Collection names ---------------------------------------------------------------------
def test_name_key_ignores_case_and_spacing():
    assert collection_name_key("Movies") == collection_name_key("movies") == collection_name_key("MOVIES")
    assert collection_name_key("Movies   ") == collection_name_key("  movies") == "movies"
    assert collection_name_key("My   Movies") == collection_name_key("my movies")
    assert collection_name_key("STRASSE") == collection_name_key("straße")
    assert collection_name_key("Movies") != collection_name_key("Movies 2")


def test_create_rejects_duplicates_whatever_the_case_or_spacing(logged_in):
    assert _create_collection(logged_in, "Movies").status_code == 303
    for duplicate in ("movies", "MOVIES", "Movies   ", "  mOvIeS "):
        response = _create_collection(logged_in, duplicate)
        assert response.status_code == 400, duplicate
        assert "You already have a collection called “Movies”. Choose a different name." in response.text
    assert _names() == ["Movies"]


def test_create_form_knows_existing_names_for_instant_feedback(logged_in):
    _create_collection(logged_in, "Movies")
    page = logged_in.get("/collections").text
    assert "data-unique-name=" in page
    assert re.search(r"data-taken-names='\[\"Movies\"\]'", page)


def test_internal_spaces_are_collapsed_too(logged_in):
    assert _create_collection(logged_in, "My   Movies").status_code == 303
    assert _create_collection(logged_in, "my movies").status_code == 400
    assert _names() == ["My Movies"]


def test_different_users_may_use_the_same_name(logged_in):
    assert _create_collection(logged_in, "Movies").status_code == 303
    _register("bob")
    with SessionLocal() as db:
        bob = user_service.get_user_by_username(db, "bob")
        collection_service.create_collection(db, bob, CollectionIn(name="movies"))
    assert _names("alice") == ["Movies"]
    assert _names("bob") == ["movies"]


def test_rename_rejects_another_collections_name_but_allows_recasing_its_own(logged_in):
    _create_collection(logged_in, "Movies")
    books_id = _collection_id(_create_collection(logged_in, "Books"))

    def rename(name):
        token = extract_csrf(logged_in.get(f"/collections/{books_id}").text)
        return logged_in.post(f"/collections/{books_id}/edit", data={"csrf_token": token, "name": name},
                              follow_redirects=False)

    response = rename(" movies ")
    assert response.status_code == 400
    assert "You already have a collection called “Movies”" in response.text
    assert rename("BOOKS").status_code == 303  # its own name in different case is fine
    assert _names() == ["BOOKS", "Movies"]


def test_repeated_create_requests_make_one_collection(logged_in):
    statuses = [_create_collection(logged_in, "Weekend watchlist").status_code for _ in range(5)]
    assert statuses == [303, 400, 400, 400, 400]
    assert _names() == ["Weekend watchlist"]


def test_simultaneous_creates_make_one_collection(logged_in, monkeypatch):
    """Every request passes the "does it exist?" check before any of them inserts;
    the database's unique index still lets only one through."""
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
    assert len(_names()) == 1


def test_database_index_rejects_duplicates_even_without_the_service(logged_in):
    with SessionLocal() as db:
        user = user_service.get_user_by_username(db, "alice")
        db.add(Collection(user_id=user.id, name="Movies"))
        db.commit()
        db.add(Collection(user_id=user.id, name="MOVIES"))
        with pytest.raises(IntegrityError):
            db.commit()


# --- Collection membership ------------------------------------------------------------------
def test_adding_an_item_twice_keeps_one_membership(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))

    first = _add(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in first.text
    second = _add(logged_in, collection_id, item_id)
    assert "“Interstellar” is already in Favourite Movies." in second.text
    assert _membership_rows(collection_id, item_id) == 1
    assert re.search(r'data-count-up="1">1</strong> item(?!s)', logged_in.get(f"/collections/{collection_id}").text)


def test_mixed_add_reports_new_and_existing_items(logged_in):
    interstellar = _create_item(logged_in, "Interstellar")
    inception = _create_item(logged_in, "Inception")
    collection_id = _collection_id(_create_collection(logged_in, "Nolan"))
    _add(logged_in, collection_id, interstellar)
    page = _add(logged_in, collection_id, interstellar, inception).text
    assert "Added “Inception” to Nolan. 1 was already in it." in page


def test_the_same_item_can_be_in_different_collections(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    favourites = _collection_id(_create_collection(logged_in, "Favourite Movies"))
    scifi = _collection_id(_create_collection(logged_in, "Science Fiction"))
    assert "Added" in _add(logged_in, favourites, item_id).text
    assert "Added" in _add(logged_in, scifi, item_id).text
    assert _membership_rows(favourites, item_id) == 1
    assert _membership_rows(scifi, item_id) == 1
    detail = logged_in.get(f"/items/{item_id}").text
    assert "Favourite Movies" in detail and "Science Fiction" in detail


def test_removing_and_adding_again_works(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
    _add(logged_in, collection_id, item_id)

    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    removed = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert "Removed “Interstellar” from this collection." in removed.text
    assert _membership_rows(collection_id, item_id) == 0
    assert "This collection is empty" in logged_in.get(f"/collections/{collection_id}").text

    again = _add(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in again.text
    assert _membership_rows(collection_id, item_id) == 1


def test_removing_an_item_that_is_not_there_is_a_friendly_404(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    response = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert response.status_code == 404
    assert "That item isn't in this collection." in response.text


def test_repeated_add_requests_keep_one_membership(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
    for _ in range(5):
        assert _add(logged_in, collection_id, item_id, follow=False).status_code == 303
    assert _membership_rows(collection_id, item_id) == 1


def test_simultaneous_adds_keep_one_membership(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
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
    assert _membership_rows(collection_id, item_id) == 1


def test_simultaneous_http_submissions_keep_one_membership(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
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
    assert _membership_rows(collection_id, item_id) == 1


def test_database_rejects_a_duplicate_membership_row(logged_in):
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
    _add(logged_in, collection_id, item_id)
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(insert(collection_items).values(collection_id=collection_id, item_id=item_id))
        db.commit()


def test_double_submitted_item_edit_with_collections_does_not_fail(logged_in):
    """Saving the edit form twice at once links the collection once, without an error page."""
    item_id = _create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_create_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/items/{item_id}/edit").text)
    data = {"csrf_token": token, "media_type": "movie", "title": "Interstellar", "status": "completed",
            "collection_ids": [str(collection_id)]}
    barrier = threading.Barrier(3)
    statuses = []

    def save():
        barrier.wait(timeout=10)
        statuses.append(logged_in.post(f"/items/{item_id}/edit", data=data, follow_redirects=False).status_code)

    threads = [threading.Thread(target=save) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert statuses == [303, 303, 303]
    assert _membership_rows(collection_id, item_id) == 1


def test_collection_counts_stay_correct(logged_in):
    ids = [_create_item(logged_in, title) for title in ("Interstellar", "Inception", "Tenet")]
    collection_id = _collection_id(_create_collection(logged_in, "Nolan"))
    _add(logged_in, collection_id, *ids)
    _add(logged_in, collection_id, *ids)  # all three again: nothing changes
    listing = logged_in.get("/collections").text
    assert "3 items" in listing
    api = logged_in.get("/api/collections").json()
    assert [(c["name"], c["item_count"]) for c in api] == [("Nolan", 3)]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Item)) == 3
