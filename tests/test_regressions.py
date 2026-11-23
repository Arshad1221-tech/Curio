"""Regression tests for bugs found during the code review."""

import pytest

from app.core.params import MAX_ID, parse_id_list, parse_int
from app.services.chart_utils import axis_ticks, percentages, share_of
from tests.conftest import extract_csrf


def _add_item(client, **fields):
    data = {"csrf_token": extract_csrf(client.get("/items/new").text), "media_type": "book", "title": "Dune"}
    data.update(fields)
    return client.post("/items/new", data=data, follow_redirects=False)


# --- Safe number parsing ----------------------------------------------------------
def test_parse_int_rejects_unicode_digits_and_out_of_range_values():
    assert parse_int("42") == 42
    assert parse_int(" 7 ") == 7
    assert parse_int("²") is None  # superscript two: isdigit() is True but int() fails
    assert parse_int("٣") is None  # Arabic-Indic digit
    assert parse_int(str(MAX_ID + 1)) is None
    assert parse_int("0") is None
    assert parse_int("6", maximum=5) is None
    assert parse_id_list(["3", "x", "3", "²", "99999999999999999999", "5"]) == [3, 5]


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
    response = _add_item(logged_in, collection_ids=["²", "99999999999999999999"])
    assert response.status_code == 303
    token = extract_csrf(logged_in.get("/collections").text)
    created = logged_in.post("/collections", data={"csrf_token": token, "name": "Shelf"}, follow_redirects=False)
    collection_url = created.headers["location"]
    response = logged_in.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": ["²", "99999999999999999999"]})
    assert response.status_code == 200  # redirected back with an "info" flash, no crash


def test_api_rejects_out_of_range_ids_without_crashing(logged_in):
    assert logged_in.get("/api/items/99999999999999999999").status_code == 422


# --- Validation limits -------------------------------------------------------------
def test_genres_are_length_limited(logged_in):
    item_url = _add_item(logged_in, genres="G" * 5000 + ", Fantasy").headers["location"]
    genres = logged_in.get("/api" + item_url).json()["genres"]
    assert all(len(g) <= 40 for g in genres)
    assert "Fantasy" in genres


# --- Collections stay up to date -----------------------------------------------------
def test_collection_updated_at_changes_when_membership_changes(logged_in):
    from app.database import SessionLocal
    from app.models import Collection

    item_id = int(_add_item(logged_in).headers["location"].rsplit("/", 1)[1])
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


# --- Sessions ----------------------------------------------------------------------
def test_password_change_signs_out_other_sessions(logged_in, csrf):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as other_device:
        token = extract_csrf(other_device.get("/login").text)
        other_device.post("/login", data={"csrf_token": token, "identifier": "alice", "password": "Password123"})
        assert other_device.get("/dashboard", follow_redirects=False).status_code == 200

        response = logged_in.post(
            "/profile/password",
            data={"csrf_token": csrf("/profile"), "current_password": "Password123",
                  "new_password": "NewPassword456", "confirm_password": "NewPassword456"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert logged_in.get("/dashboard", follow_redirects=False).status_code == 200  # this session stays in
        assert other_device.get("/dashboard", follow_redirects=False).status_code == 303  # the other is signed out


def test_account_deletion_removes_all_user_data(logged_in, csrf):
    from sqlalchemy import func, select

    from app.database import SessionLocal
    from app.models import Item, Tag

    _add_item(logged_in, tags="space, classic")
    logged_in.post("/profile/delete", data={"csrf_token": csrf("/profile"), "delete_password": "Password123"})
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Item.id))) == 0
        assert db.scalar(select(func.count(Tag.id))) == 0


# --- Configuration -----------------------------------------------------------------
def test_production_requires_a_secret_key(monkeypatch):
    from app import config

    monkeypatch.setenv("CURIO_ENV", "production")
    monkeypatch.setenv("CURIO_SECRET_KEY", "")
    config.get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError):
            config.get_settings()
        monkeypatch.setenv("CURIO_SECRET_KEY", "a-long-random-production-secret")
        settings = config.get_settings()
        assert settings.secure_cookies is True
        assert settings.debug is False
    finally:
        config.get_settings.cache_clear()


# --- Dashboard ---------------------------------------------------------------------
def test_chart_helpers():
    assert axis_ticks(0) == [0, 1]
    assert axis_ticks(3) == [0, 1, 2, 3]
    assert axis_ticks(7) == [0, 2, 4, 6, 8]
    assert axis_ticks(12) == [0, 5, 10, 15]
    assert axis_ticks(100) == [0, 25, 50, 75, 100]
    assert sum(percentages([1, 1, 1])) == 100
    assert percentages([2, 0, 1]) == [67, 0, 33]
    assert percentages([0, 0]) == [0, 0]
    assert share_of(1, 3) == 33 and share_of(1, 0) == 0


def test_dashboard_renders_charts_with_table_views(logged_in):
    _add_item(logged_in, rating="5", genres="Science Fiction", status="completed")
    _add_item(logged_in, title="Inception", media_type="movie", rating="4", status="wishlist", is_favourite="1")
    html = logged_in.get("/dashboard").text
    for marker in ('class="segbar"', 'class="thinbar"', 'class="colchart"', 'class="hbars"', 'data-view="table"',
                   'data-tip-value="1 item · 50%"', "Library mix", "Average rating"):
        assert marker in html, marker
    assert "&lt;span" not in html  # macro bodies are rendered as markup, not escaped text
    stats = logged_in.get("/api/stats").json()
    assert sum(entry["count"] for entry in stats["monthly_additions"]) == 2
