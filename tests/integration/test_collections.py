from __future__ import annotations

import re
import threading

from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Collection, Item
from app.schemas.collection import CollectionIn
from app.services import collection_service, user_service
from tests.helpers import (
    add_members,
    collection_id_from,
    collection_names,
    create_item,
    extract_csrf,
    membership_count,
    post_book,
    post_collection,
    register_user,
)


def test_create_rejects_duplicates_whatever_the_case_or_spacing(logged_in):
    assert post_collection(logged_in, "Movies").status_code == 303
    for duplicate in ("movies", "MOVIES", "Movies   ", "  mOvIeS "):
        response = post_collection(logged_in, duplicate)
        assert response.status_code == 400, duplicate
        assert "You already have a collection called “Movies”. Choose a different name." in response.text
    assert collection_names() == ["Movies"]


def test_create_form_knows_existing_names_for_instant_feedback(logged_in):
    post_collection(logged_in, "Movies")
    page = logged_in.get("/collections").text
    assert "data-unique-name=" in page
    assert re.search(r"data-taken-names='\[\"Movies\"\]'", page)


def test_internal_spaces_are_collapsed_too(logged_in):
    assert post_collection(logged_in, "My   Movies").status_code == 303
    assert post_collection(logged_in, "my movies").status_code == 400
    assert collection_names() == ["My Movies"]


def test_different_users_may_use_the_same_name(logged_in):
    assert post_collection(logged_in, "Movies").status_code == 303
    register_user("bob")
    with SessionLocal() as db:
        bob = user_service.get_user_by_username(db, "bob")
        collection_service.create_collection(db, bob, CollectionIn(name="movies"))
    assert collection_names("alice") == ["Movies"]
    assert collection_names("bob") == ["movies"]


def test_rename_rejects_another_collections_name_but_allows_recasing_its_own(logged_in):
    post_collection(logged_in, "Movies")
    books_id = collection_id_from(post_collection(logged_in, "Books"))

    def rename(name):
        token = extract_csrf(logged_in.get(f"/collections/{books_id}").text)
        return logged_in.post(f"/collections/{books_id}/edit", data={"csrf_token": token, "name": name},
                              follow_redirects=False)

    response = rename(" movies ")
    assert response.status_code == 400
    assert "You already have a collection called “Movies”" in response.text
    assert rename("BOOKS").status_code == 303  # its own name in different case is fine
    assert collection_names() == ["BOOKS", "Movies"]


def test_repeated_create_requests_make_one_collection(logged_in):
    statuses = [post_collection(logged_in, "Weekend watchlist").status_code for _ in range(5)]
    assert statuses == [303, 400, 400, 400, 400]
    assert collection_names() == ["Weekend watchlist"]


def test_adding_an_item_twice_keeps_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))

    first = add_members(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in first.text
    second = add_members(logged_in, collection_id, item_id)
    assert "“Interstellar” is already in Favourite Movies." in second.text
    assert membership_count(collection_id, item_id) == 1
    assert re.search(r'data-count-up="1">1</strong> item(?!s)', logged_in.get(f"/collections/{collection_id}").text)


def test_mixed_add_reports_new_and_existing_items(logged_in):
    interstellar = create_item(logged_in, "Interstellar")
    inception = create_item(logged_in, "Inception")
    collection_id = collection_id_from(post_collection(logged_in, "Nolan"))
    add_members(logged_in, collection_id, interstellar)
    page = add_members(logged_in, collection_id, interstellar, inception).text
    assert "Added “Inception” to Nolan. 1 was already in it." in page


def test_the_same_item_can_be_in_different_collections(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    favourites = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    scifi = collection_id_from(post_collection(logged_in, "Science Fiction"))
    assert "Added" in add_members(logged_in, favourites, item_id).text
    assert "Added" in add_members(logged_in, scifi, item_id).text
    assert membership_count(favourites, item_id) == 1
    assert membership_count(scifi, item_id) == 1
    detail = logged_in.get(f"/items/{item_id}").text
    assert "Favourite Movies" in detail and "Science Fiction" in detail


def test_removing_and_adding_again_works(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    add_members(logged_in, collection_id, item_id)

    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    removed = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert "Removed “Interstellar” from this collection." in removed.text
    assert membership_count(collection_id, item_id) == 0
    assert "This collection is empty" in logged_in.get(f"/collections/{collection_id}").text

    again = add_members(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in again.text
    assert membership_count(collection_id, item_id) == 1


def test_removing_an_item_that_is_not_there_is_a_friendly_404(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    response = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert response.status_code == 404
    assert "That item isn't in this collection." in response.text


def test_repeated_add_requests_keep_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    for _ in range(5):
        assert add_members(logged_in, collection_id, item_id, follow=False).status_code == 303
    assert membership_count(collection_id, item_id) == 1


def test_double_submitted_item_edit_with_collections_does_not_fail(logged_in):
    """Repeated edits must preserve unique memberships."""
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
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
    assert membership_count(collection_id, item_id) == 1


def test_collection_counts_stay_correct(logged_in):
    ids = [create_item(logged_in, title) for title in ("Interstellar", "Inception", "Tenet")]
    collection_id = collection_id_from(post_collection(logged_in, "Nolan"))
    add_members(logged_in, collection_id, *ids)
    add_members(logged_in, collection_id, *ids)  # all three again: nothing changes
    listing = logged_in.get("/collections").text
    assert "3 items" in listing
    api = logged_in.get("/api/collections").json()
    assert [(c["name"], c["item_count"]) for c in api] == [("Nolan", 3)]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Item)) == 3


def test_collection_updated_at_changes_when_membership_changes(logged_in):
    item_id = int(post_book(logged_in).headers["location"].rsplit("/", 1)[1])
    token = extract_csrf(logged_in.get("/collections").text)
    collection_url = logged_in.post(
        "/collections", data={"csrf_token": token, "name": "Classics"}, follow_redirects=False
    ).headers["location"]
    collection_id = int(collection_url.rsplit("/", 1)[1])

    with SessionLocal() as db:
        db.get(Collection, collection_id).updated_at = db.get(Collection, collection_id).updated_at.replace(year=2000)
        db.commit()
    logged_in.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": str(item_id)})
    with SessionLocal() as db:
        assert db.get(Collection, collection_id).updated_at.year != 2000
