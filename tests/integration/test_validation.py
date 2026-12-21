from __future__ import annotations

import pytest

from tests.helpers import extract_csrf, post_book


@pytest.mark.parametrize(
    "path",
    [
        "/items/99999999999999999999",
        "/collections/99999999999999999999",
        "/items/abc",
        "/items?rating=%C2%B2",
        "/items?page=%C2%B2",
        "/items/new?collection=%C2%B2",
        "/items/new?collection=99999999999999999999",
    ],
)
def test_malformed_numbers_never_cause_server_errors(logged_in, path):
    response = logged_in.get(path)
    assert response.status_code in (200, 404), (path, response.status_code)


def test_malformed_form_ids_are_ignored(logged_in):
    response = post_book(logged_in, collection_ids=["²", "99999999999999999999"])
    assert response.status_code == 303
    token = extract_csrf(logged_in.get("/collections").text)
    created = logged_in.post("/collections", data={"csrf_token": token, "name": "Shelf"}, follow_redirects=False)
    collection_url = created.headers["location"]
    response = logged_in.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": ["²", "99999999999999999999"]})
    assert response.status_code == 200  # redirected back with an "info" flash, no crash


def test_api_rejects_out_of_range_ids_without_crashing(logged_in):
    assert logged_in.get("/api/items/99999999999999999999").status_code == 422


def test_genres_are_length_limited(logged_in):
    item_url = post_book(logged_in, genres="G" * 5000 + ", Fantasy").headers["location"]
    genres = logged_in.get("/api" + item_url).json()["genres"]
    assert all(len(g) <= 40 for g in genres)
    assert "Fantasy" in genres
