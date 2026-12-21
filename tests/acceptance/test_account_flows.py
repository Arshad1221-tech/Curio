from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database import SessionLocal
from app.main import app
from app.models import Item, Tag
from tests.helpers import extract_csrf, post_book


def test_landing_page_shows_brand_and_tagline(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Curio" in response.text
    assert "Collect what you love. Discover what’s next." in response.text


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_protected_pages_redirect_to_login(client):
    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?next=/dashboard")
    assert client.get("/api/items").status_code == 401


def test_register_validation_errors(client, csrf):
    response = client.post(
        "/register",
        data={"csrf_token": csrf("/register"), "username": "x", "email": "bad", "password": "short", "confirm_password": "nope"},
    )
    assert response.status_code == 400
    assert "Enter a valid email address" in response.text


def test_post_without_csrf_is_rejected(client):
    response = client.post("/login", data={"identifier": "a", "password": "b"})
    assert response.status_code == 403


def test_login_logout_cycle(logged_in, csrf):
    client = logged_in
    assert client.get("/dashboard").status_code == 200
    client.post("/logout", data={"csrf_token": csrf("/dashboard")})
    assert client.get("/dashboard", follow_redirects=False).status_code == 303

    bad = client.post("/login", data={"csrf_token": csrf(), "identifier": "alice", "password": "wrong-pass1"})
    assert bad.status_code == 400
    good = client.post(
        "/login", data={"csrf_token": csrf(), "identifier": "alice@example.com", "password": "Password123"},
        follow_redirects=False,
    )
    assert good.status_code == 303


def test_profile_update_and_account_deletion(logged_in, csrf):
    client = logged_in
    token = csrf("/profile")
    response = client.post(
        "/profile", data={"csrf_token": token, "display_name": "Alice B", "email": "alice@example.com", "bio": "Hi"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert client.get("/api/me").json()["display_name"] == "Alice B"

    wrong = client.post("/profile/delete", data={"csrf_token": token, "delete_password": "nope"})
    assert wrong.status_code == 400
    client.post("/profile/delete", data={"csrf_token": token, "delete_password": "Password123"})
    assert client.get("/dashboard", follow_redirects=False).status_code == 303


def test_password_fields_have_show_hide_toggle(client, logged_in):
    for path, ids in (("/profile", ["current_password", "new_password", "confirm_password", "delete_password"]),):
        html = logged_in.get(path).text
        for field_id in ids:
            assert f'data-password-toggle="#{field_id}"' in html
    logged_in.cookies.clear()
    assert 'data-password-toggle="#password"' in client.get("/login").text
    register = client.get("/register").text
    assert 'data-password-toggle="#password"' in register and 'data-password-toggle="#confirm_password"' in register


def test_password_change_signs_out_other_sessions(logged_in, csrf):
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
    post_book(logged_in, tags="space, classic")
    logged_in.post("/profile/delete", data={"csrf_token": csrf("/profile"), "delete_password": "Password123"})
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Item.id))) == 0
        assert db.scalar(select(func.count(Tag.id))) == 0
