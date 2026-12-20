"""Curio regression and integration tests. Run python -m pytest from the submission root."""

from __future__ import annotations

import atexit
import dataclasses
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from reportlab import rl_config
from sqlalchemy import create_engine, event, func, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError

# Configure the temporary database before importing the application.
_TMP_DIR = Path(tempfile.mkdtemp(prefix="curio-tests-"))
atexit.register(shutil.rmtree, _TMP_DIR, ignore_errors=True)
os.environ["CURIO_DATABASE_URL"] = f"sqlite:///{(_TMP_DIR / 'test.db').as_posix()}"
os.environ["CURIO_SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["TMDB_API_KEY"] = ""
os.environ["TMDB_READ_ACCESS_TOKEN"] = ""
os.environ["CURIO_AUTO_COVERS"] = "false"  # tests never call the real metadata APIs
os.environ["CURIO_PDF_COVERS"] = "false"  # ...or download cover images for PDFs

from app.clients import clients
from app.clients.clients import MetadataClientError, TMDBClient
from app.core.core import (
    canonical_genres,
    clean_list,
    ConflictError,
    display_genre,
    extract_keywords,
    ExternalServiceError,
    get_settings,
    hash_password,
    MAX_ID,
    needs_rehash,
    parse_id_list,
    parse_int,
    ProfilingMiddleware,
    verify_password,
)
from app.database import engine, SessionLocal, upgrade_schema
from app.main import app
from app.models.models import Base, Collection, collection_items, collection_name_key, Item, Tag
from app.schemas.schemas import CollectionIn, MetadataResult, UserCreate
from app.services import recommendation, services
from app.services.recommendation import (
    build_profile,
    ContentItem,
    preference_weight,
    recommend,
    starter_picks,
)
from app.services.services import axis_ticks, percentages, share_of


# --- Shared fixtures --------------------------------------------------------------------

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')


def extract_csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "CSRF token not found in page"
    return match.group(1)


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    recommendation.reset_caches()  # ids restart with every fresh database
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def csrf(client):
    """Return a function that fetches a fresh CSRF token for the client's session."""

    def _get(path: str = "/login") -> str:
        response = client.get(path)
        return extract_csrf(response.text)

    return _get


@pytest.fixture()
def logged_in(client, csrf):
    """Register and sign in a user; returns the client."""
    token = csrf("/register")
    response = client.post(
        "/register",
        data={
            "csrf_token": token,
            "username": "alice",
            "email": "alice@example.com",
            "display_name": "Alice",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return client


# --- App flows --------------------------------------------------------------------------

def _create_item(client, **overrides):
    token = extract_csrf(client.get("/items/new").text)
    data = {
        "csrf_token": token,
        "media_type": "movie",
        "title": "Interstellar",
        "creator": "Christopher Nolan",
        "release_year": "2014",
        "genres": "Sci-Fi, Drama",
        "tags": "Space, rewatch",
        "rating": "5",
        "status": "completed",
        "is_favourite": "1",
        "notes": "Docking scene!",
    }
    data.update(overrides)
    return client.post("/items/new", data=data, follow_redirects=False)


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


def test_item_crud_search_and_favourite(logged_in):
    client = logged_in
    response = _create_item(client)
    assert response.status_code == 303
    item_url = response.headers["location"]
    item_id = int(item_url.rsplit("/", 1)[1])

    detail = client.get(item_url)
    assert "Interstellar" in detail.text and "Science Fiction" in detail.text and "#space" in detail.text

    assert "Interstellar" in client.get("/items?q=nolan").text
    assert "No items match" in client.get("/items?q=zzzz").text
    assert "Interstellar" in client.get("/items?genre=Science+Fiction").text
    assert "Interstellar" in client.get("/items?tag=space&favourites=1&rating=5").text

    api_item = client.get(f"/api/items/{item_id}").json()
    assert api_item["genres"] == ["Science Fiction", "Drama"]
    assert api_item["tags"] == ["rewatch", "space"]

    token = extract_csrf(detail.text)
    toggled = client.post(f"/api/items/{item_id}/favourite", headers={"X-CSRF-Token": token}).json()
    assert toggled == {"id": item_id, "is_favourite": False}

    edit_token = extract_csrf(client.get(f"{item_url}/edit").text)
    response = client.post(
        f"{item_url}/edit",
        data={"csrf_token": edit_token, "media_type": "movie", "title": "Interstellar (2014)", "rating": "4", "genres": "Drama"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert client.get(f"/api/items/{item_id}").json()["title"] == "Interstellar (2014)"

    delete_token = extract_csrf(client.get(item_url).text)
    client.post(f"{item_url}/delete", data={"csrf_token": delete_token})
    assert client.get(item_url).status_code == 404


def test_item_validation_rerenders_form(logged_in):
    response = _create_item(logged_in, title="   ", rating="9", image_url="not-a-url")
    assert response.status_code == 400
    assert "Title is required" in response.text


def test_collections_sharing_and_pdf(logged_in):
    client = logged_in
    item_id = int(_create_item(client).headers["location"].rsplit("/", 1)[1])

    token = extract_csrf(client.get("/collections").text)
    response = client.post("/collections", data={"csrf_token": token, "name": "Space night"}, follow_redirects=False)
    assert response.status_code == 303
    collection_url = response.headers["location"]

    duplicate = client.post("/collections", data={"csrf_token": token, "name": "space NIGHT"})
    assert duplicate.status_code == 400

    client.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": str(item_id)})
    page = client.get(collection_url)
    assert "Interstellar" in page.text

    pdf = client.get(f"{collection_url}/export.pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")

    client.post(f"{collection_url}/share", data={"csrf_token": token})
    page = client.get(collection_url).text
    share_url = re.search(r'id="share-url"[^>]*value="([^"]+)"', page).group(1)
    share_path = share_url.split("://", 1)[1].split("/", 1)[1]

    client.cookies.clear()  # anonymous visitor
    public = client.get(f"/{share_path}")
    assert public.status_code == 200
    assert "Interstellar" in public.text
    assert "Docking scene!" not in public.text  # private notes are never shown
    assert client.get(f"/{share_path}/export.pdf").content.startswith(b"%PDF")
    assert client.get("/shared/not-a-real-token-123456").status_code == 404


def test_library_pdf_and_stats(logged_in):
    client = logged_in
    _create_item(client)
    _create_item(client, title="Dune", media_type="book", creator="Frank Herbert", genres="Science Fiction", rating="4", is_favourite="")
    stats = client.get("/api/stats").json()
    assert stats["total_items"] == 2
    assert stats["type_counts"]["book"] == 1
    assert stats["favourites_count"] == 1
    assert stats["average_rating"] == 4.5
    assert "Welcome back" in client.get("/dashboard").text
    assert client.get("/export/library.pdf").content.startswith(b"%PDF")


def test_recommendations_page_and_save(logged_in):
    client = logged_in
    _create_item(client)
    _create_item(client, title="Blade Runner", genres="Science Fiction, Thriller", rating="4", creator="Ridley Scott")
    _create_item(client, title="Alien", genres="Science Fiction, Horror", rating="5", creator="Ridley Scott")

    data = client.get("/api/recommendations").json()
    assert data["cold_start"] is False
    assert data["recommendations"], "expected catalogue recommendations"
    top = data["recommendations"][0]
    assert top["reasons"]

    page = client.get("/recommendations")
    assert "Recommended for you" in page.text
    token = extract_csrf(page.text)
    response = client.post(
        "/recommendations/save",
        data={"csrf_token": token, "media_type": top["media_type"], "title": top["title"],
              "genres": ",".join(top["genres"]), "external_source": "catalogue", "external_id": top["external_id"] or ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    saved = client.get("/api/items?q=" + top["title"]).json()
    assert saved and saved[0]["status"] == "wishlist"


def test_metadata_search_requires_tmdb_key(logged_in):
    response = logged_in.get("/api/metadata/search?type=movie&q=inception")
    assert response.status_code == 503
    assert "TMDB" in response.json()["detail"]


def test_metadata_search_uses_service(logged_in, monkeypatch):
    fake = MetadataResult(source="google_books", external_id="abc123", media_type="book", title="Dune", genres=["Fiction"])
    monkeypatch.setattr(clients.google_books_client(), "search", lambda query, limit=10: [fake])
    data = logged_in.get("/api/metadata/search?type=book&q=dune").json()
    assert data["results"][0]["title"] == "Dune"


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


# --- Collection integrity ---------------------------------------------------------------

# --- Helpers ---------------------------------------------------------------------------
def _membership_create_collection(client, name, description=""):
    token = extract_csrf(client.get("/collections").text)
    return client.post(
        "/collections", data={"csrf_token": token, "name": name, "description": description}, follow_redirects=False
    )


def _membership_create_item(client, title, media_type="movie"):
    token = extract_csrf(client.get("/items/new").text)
    response = client.post(
        "/items/new",
        data={"csrf_token": token, "media_type": media_type, "title": title, "status": "completed"},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def _membership_add(client, collection_id, *item_ids, follow=True):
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
        user = services.get_user_by_username(db, username)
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
        return services.register_user(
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
    assert _membership_create_collection(logged_in, "Movies").status_code == 303
    for duplicate in ("movies", "MOVIES", "Movies   ", "  mOvIeS "):
        response = _membership_create_collection(logged_in, duplicate)
        assert response.status_code == 400, duplicate
        assert "You already have a collection called “Movies”. Choose a different name." in response.text
    assert _names() == ["Movies"]


def test_create_form_knows_existing_names_for_instant_feedback(logged_in):
    _membership_create_collection(logged_in, "Movies")
    page = logged_in.get("/collections").text
    assert "data-unique-name=" in page
    assert re.search(r"data-taken-names='\[\"Movies\"\]'", page)


def test_internal_spaces_are_collapsed_too(logged_in):
    assert _membership_create_collection(logged_in, "My   Movies").status_code == 303
    assert _membership_create_collection(logged_in, "my movies").status_code == 400
    assert _names() == ["My Movies"]


def test_different_users_may_use_the_same_name(logged_in):
    assert _membership_create_collection(logged_in, "Movies").status_code == 303
    _register("bob")
    with SessionLocal() as db:
        bob = services.get_user_by_username(db, "bob")
        services.create_collection(db, bob, CollectionIn(name="movies"))
    assert _names("alice") == ["Movies"]
    assert _names("bob") == ["movies"]


def test_rename_rejects_another_collections_name_but_allows_recasing_its_own(logged_in):
    _membership_create_collection(logged_in, "Movies")
    books_id = _collection_id(_membership_create_collection(logged_in, "Books"))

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
    statuses = [_membership_create_collection(logged_in, "Weekend watchlist").status_code for _ in range(5)]
    assert statuses == [303, 400, 400, 400, 400]
    assert _names() == ["Weekend watchlist"]


def test_simultaneous_creates_make_one_collection(logged_in, monkeypatch):
    """Every request passes the "does it exist?" check before any of them inserts;
    the database's unique index still lets only one through."""
    original = services.find_by_name
    barrier = threading.Barrier(4)

    def check_then_wait(*args, **kwargs):
        found = original(*args, **kwargs)
        barrier.wait(timeout=10)
        return found

    monkeypatch.setattr(services, "find_by_name", check_then_wait)
    outcomes: list[str] = []

    def create(name):
        with SessionLocal() as db:
            user = services.get_user_by_username(db, "alice")
            try:
                services.create_collection(db, user, CollectionIn(name=name))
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
        user = services.get_user_by_username(db, "alice")
        db.add(Collection(user_id=user.id, name="Movies"))
        db.commit()
        db.add(Collection(user_id=user.id, name="MOVIES"))
        with pytest.raises(IntegrityError):
            db.commit()


# --- Collection membership ------------------------------------------------------------------
def test_adding_an_item_twice_keeps_one_membership(logged_in):
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))

    first = _membership_add(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in first.text
    second = _membership_add(logged_in, collection_id, item_id)
    assert "“Interstellar” is already in Favourite Movies." in second.text
    assert _membership_rows(collection_id, item_id) == 1
    assert re.search(r'data-count-up="1">1</strong> item(?!s)', logged_in.get(f"/collections/{collection_id}").text)


def test_mixed_add_reports_new_and_existing_items(logged_in):
    interstellar = _membership_create_item(logged_in, "Interstellar")
    inception = _membership_create_item(logged_in, "Inception")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Nolan"))
    _membership_add(logged_in, collection_id, interstellar)
    page = _membership_add(logged_in, collection_id, interstellar, inception).text
    assert "Added “Inception” to Nolan. 1 was already in it." in page


def test_the_same_item_can_be_in_different_collections(logged_in):
    item_id = _membership_create_item(logged_in, "Interstellar")
    favourites = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
    scifi = _collection_id(_membership_create_collection(logged_in, "Science Fiction"))
    assert "Added" in _membership_add(logged_in, favourites, item_id).text
    assert "Added" in _membership_add(logged_in, scifi, item_id).text
    assert _membership_rows(favourites, item_id) == 1
    assert _membership_rows(scifi, item_id) == 1
    detail = logged_in.get(f"/items/{item_id}").text
    assert "Favourite Movies" in detail and "Science Fiction" in detail


def test_removing_and_adding_again_works(logged_in):
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
    _membership_add(logged_in, collection_id, item_id)

    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    removed = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert "Removed “Interstellar” from this collection." in removed.text
    assert _membership_rows(collection_id, item_id) == 0
    assert "This collection is empty" in logged_in.get(f"/collections/{collection_id}").text

    again = _membership_add(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in again.text
    assert _membership_rows(collection_id, item_id) == 1


def test_removing_an_item_that_is_not_there_is_a_friendly_404(logged_in):
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    response = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert response.status_code == 404
    assert "That item isn't in this collection." in response.text


def test_repeated_add_requests_keep_one_membership(logged_in):
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
    for _ in range(5):
        assert _membership_add(logged_in, collection_id, item_id, follow=False).status_code == 303
    assert _membership_rows(collection_id, item_id) == 1


def test_simultaneous_adds_keep_one_membership(logged_in):
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
    barrier = threading.Barrier(6)
    results = []
    errors = []

    def add():
        try:
            with SessionLocal() as db:
                user = services.get_user_by_username(db, "alice")
                barrier.wait(timeout=10)
                results.append(services.add_items(db, user, collection_id, [item_id]))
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
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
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
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
    _membership_add(logged_in, collection_id, item_id)
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(insert(collection_items).values(collection_id=collection_id, item_id=item_id))
        db.commit()


def test_double_submitted_item_edit_with_collections_does_not_fail(logged_in):
    """Saving the edit form twice at once links the collection once, without an error page."""
    item_id = _membership_create_item(logged_in, "Interstellar")
    collection_id = _collection_id(_membership_create_collection(logged_in, "Favourite Movies"))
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
    ids = [_membership_create_item(logged_in, title) for title in ("Interstellar", "Inception", "Tenet")]
    collection_id = _collection_id(_membership_create_collection(logged_in, "Nolan"))
    _membership_add(logged_in, collection_id, *ids)
    _membership_add(logged_in, collection_id, *ids)  # all three again: nothing changes
    listing = logged_in.get("/collections").text
    assert "3 items" in listing
    api = logged_in.get("/api/collections").json()
    assert [(c["name"], c["item_count"]) for c in api] == [("Nolan", 3)]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Item)) == 3


# --- Covers and ui ----------------------------------------------------------------------

def _result(title, image="https://img.example/x.jpg", year=None, creator=None):
    return MetadataResult(source="google_books", external_id="x", media_type="book", title=title,
                          image_url=image, release_year=year, creator=creator)


def test_best_match_requires_a_matching_title():
    results = [_result("Something Else"), _result("Dune Messiah", image="https://img.example/messiah.jpg"),
               _result("Dune", image="https://img.example/dune.jpg", creator="Frank Herbert")]
    assert services._best_match(results, "Dune", "Frank Herbert", 1965).image_url == "https://img.example/dune.jpg"
    assert services._best_match([_result("Something Else")], "Dune", None, None) is None
    assert services._best_match([_result("Dune", image=None)], "Dune", None, None) is None


def test_best_match_prefers_the_right_year_and_ignores_punctuation():
    results = [_result("Dune", image="https://img.example/1984.jpg", year=1984),
               _result("Dune", image="https://img.example/2021.jpg", year=2021)]
    assert services._best_match(results, "Dune", None, 2021).image_url == "https://img.example/2021.jpg"
    assert services._best_match([_result("Humble")], "HUMBLE.", None, None) is not None


def test_find_cover_uses_search_and_caches(monkeypatch):
    calls = []

    def fake_search(media_type, query, limit=10):
        calls.append(query)
        return [_result("Project Hail Mary", image="https://img.example/phm.jpg")]

    monkeypatch.setattr(clients, "search", fake_search)
    monkeypatch.setattr(services, "get_settings", lambda: type("S", (), {"auto_covers": True})())
    first = services.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
    second = services.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
    assert first == second == "https://img.example/phm.jpg"
    assert calls == ["Project Hail Mary Andy Weir"]  # second call served from the cache


def test_cover_endpoints_and_auto_cover_markup(logged_in, monkeypatch):
    token = extract_csrf(logged_in.get("/items/new").text)
    item_url = logged_in.post(
        "/items/new", data={"csrf_token": token, "media_type": "book", "title": "Dune"}, follow_redirects=False
    ).headers["location"]
    item_id = item_url.rsplit("/", 1)[1]

    page = logged_in.get(item_url).text
    assert f'data-cover-auto="item" data-item-id="{item_id}"' in page

    # Automatic covers are disabled in tests, so nothing is looked up...
    assert logged_in.get("/api/metadata/cover?type=book&title=Dune").json() == {"image_url": None}
    # ...but with a provider answer the cover is found and saved on the item.
    monkeypatch.setattr(services, "find_cover", lambda *args, **kwargs: "https://img.example/dune.jpg")
    saved = logged_in.post(f"/api/items/{item_id}/cover", headers={"X-CSRF-Token": extract_csrf(page)}).json()
    assert saved == {"image_url": "https://img.example/dune.jpg"}
    assert logged_in.get(f"/api/items/{item_id}").json()["image_url"] == "https://img.example/dune.jpg"
    assert "data-cover-auto" not in logged_in.get(item_url).text.split('class="detail-cover"')[1][:400]


def test_password_fields_have_show_hide_toggle(client, logged_in):
    for path, ids in (("/profile", ["current_password", "new_password", "confirm_password", "delete_password"]),):
        html = logged_in.get(path).text
        for field_id in ids:
            assert f'data-password-toggle="#{field_id}"' in html
    logged_in.cookies.clear()
    assert 'data-password-toggle="#password"' in client.get("/login").text
    register = client.get("/register").text
    assert 'data-password-toggle="#password"' in register and 'data-password-toggle="#confirm_password"' in register


# --- Discover ---------------------------------------------------------------------------

def _add_item(client, **fields):
    data = {"csrf_token": extract_csrf(client.get("/items/new").text), "media_type": "book", "title": "Dune"}
    data.update(fields)
    return client.post("/items/new", data=data, follow_redirects=False)


def test_discover_requires_login(client):
    response = client.get("/discover", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_discover_page_shows_search_picks_and_types(logged_in):
    page = logged_in.get("/discover")
    assert page.status_code == 200
    for marker in ("data-discover", "Search everything", "Popular starter picks", "Browse by type", 'href="/recommendations?type=book"'):
        assert marker in page.text, marker


def test_popular_picks_leave_out_titles_already_saved(logged_in):
    with SessionLocal() as db:
        user = services.get_user_by_username(db, "alice")
        before = [rec.item.title for rec in recommendation.popular_picks(db, user, media_type="book")]
    assert "Dune" in before

    assert _add_item(logged_in, title="Dune", creator="Frank Herbert").status_code == 303
    with SessionLocal() as db:
        user = services.get_user_by_username(db, "alice")
        after = [rec.item.title for rec in recommendation.popular_picks(db, user, media_type="book")]
    assert "Dune" not in after


def test_discover_genre_filter_matches_case_insensitively(logged_in):
    page = logged_in.get("/discover?genre=science+fiction").text
    # Shown with the catalogue's spelling, with matching suggestions underneath.
    assert "in Science Fiction" in page
    assert 'aria-current="true">Science Fiction</a>' in page

    unknown = logged_in.get("/discover?genre=Polka+Noir").text
    assert "No suggestions in “Polka Noir” right now." in unknown


# --- Metadata clients -------------------------------------------------------------------

def test_provider_credentials_stay_out_of_logs(caplog):
    settings = replace(get_settings(), google_books_api_key="books-test-key",
                       tmdb_api_key="movie-test-key", tmdb_read_access_token="")

    def respond(request):
        if request.url.host == "www.googleapis.com":
            assert request.headers["X-Goog-Api-Key"] == "books-test-key"
            assert "key" not in request.url.params
            return httpx.Response(200, json={"items": []})
        raise httpx.HTTPError(f"Rejected {request.url}")

    transport = httpx.MockTransport(respond)
    with caplog.at_level(logging.INFO):
        clients.GoogleBooksClient(settings, transport).discover("Fantasy")
        with pytest.raises(MetadataClientError):
            TMDBClient(settings, transport).genre_map("movie")
    assert "books-test-key" not in caplog.text
    assert "movie-test-key" not in caplog.text


def _client(handler, monkeypatch):
    settings = dataclasses.replace(get_settings(), tmdb_read_access_token="test-token")
    client = TMDBClient(settings, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(TMDBClient, "RETRY_DELAYS", (0.0, 0.0))
    return client


def test_connection_reset_is_retried(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("[WinError 10054] connection forcibly closed", request=request)
        assert request.headers["Authorization"] == "Bearer test-token"
        return httpx.Response(200, json={"genres": [{"id": 878, "name": "Science Fiction"}]})

    assert _client(handler, monkeypatch).genre_map("movie") == {878: "Science Fiction"}
    assert calls["n"] == 2


def test_unreachable_provider_gives_a_friendly_error(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ConnectError("connection reset", request=request)

    with pytest.raises(MetadataClientError, match="Couldn't reach TMDB"):
        _client(handler, monkeypatch).genre_map("tv")
    assert calls["n"] == TMDBClient.MAX_ATTEMPTS


def test_tmdb_discovery_reports_a_failed_genre_lookup(monkeypatch):
    client = _client(lambda request: httpx.Response(503), monkeypatch)
    with pytest.raises(MetadataClientError, match="503"):
        client.discover("movie", "Drama")


@pytest.mark.parametrize("entity", ["song", "album"])
def test_music_discovery_checks_genres_before_limiting_results(entity):
    def respond(request):
        assert int(request.url.params["limit"]) == 100
        assert request.url.params["entity"] == entity
        rows = [
            {"trackName": "Jazz", "collectionName": "Jazz", "primaryGenreName": "Rock"},
            {"trackName": "Missing", "collectionName": "Missing"},
            {"collectionName": "Solo - Single", "primaryGenreName": "Jazz"},
            {"trackName": "Take Five", "collectionName": "Time Out", "primaryGenreName": "Jazz"},
        ]
        return httpx.Response(200, json={"results": [dict(row, trackId=i, collectionId=i) for i, row in enumerate(rows)]})

    client = clients.ITunesClient(get_settings(), httpx.MockTransport(respond))
    [item] = client.discover("Jazz", entity=entity, limit=1)
    assert item.title == ("Take Five" if entity == "song" else "Time Out")


def test_music_recommendations_exclude_remasters_of_saved_titles():
    library = [make("Abbey Road", media_type="album", genres=["Rock"])]
    pool = [make(title, media_type="album", genres=["Rock"])
            for title in ("Abbey Road (Remastered)", "Abbey Road [2019 Remaster]", "Let It Be")]
    assert [rec.item.title for rec in recommend(library, pool)] == ["Let It Be"]


def test_music_discovery_leaves_room_for_other_artists(monkeypatch):
    client = clients.ITunesClient(get_settings())
    tracks = [MetadataResult(source="itunes", media_type="song", title=str(i), external_id=str(i),
                             creator=artist, genres=["Jazz"]) for i, artist in enumerate(["A", "A", "A", "B"])]
    monkeypatch.setattr(client, "search", lambda *args, **kwargs: tracks)
    assert [track.creator for track in client.discover("Jazz", limit=3)] == ["A", "A", "B"]


def test_mixed_suggestions_balance_types_and_fill_spare_slots():
    pool = [recommendation.Recommendation(make(str(i), kind), 10-i, [])
            for i, kind in enumerate(["song"] * 5 + ["movie", "book"])]
    assert recommendation._select_matches(pool, 4) == [pool[0], pool[1], pool[5], pool[6]]
    assert recommendation._select_matches(pool[:6], 4) == [pool[0], pool[1], pool[2], pool[5]]
    assert recommendation._select_matches(pool[:5], 4) == pool[:4]


def test_google_books_subject_helps_broad_labels_without_changing_genres(monkeypatch):
    def discover(media_type, genre, limit):
        assert (media_type, genre, limit) == ("book", "Fantasy", 20)
        return [
            MetadataResult(source="google_books", media_type="book", title=title, external_id=title, genres=genres)
            for title, genres in [("Exact", ["Fantasy"]), ("Broad", ["Juvenile Fiction"]),
                                  ("Missing", []), ("Unrelated", ["Cooking"])]
        ]

    monkeypatch.setattr(clients, "discover", discover)
    library = [make("The Hobbit", media_type="book", genres=["Fantasy"])]
    pool, errors = recommendation.online_content(library)
    assert not errors
    matches = {r.item.title: r for r in recommend(library, pool)}
    assert set(matches) == {"Exact", "Broad", "Missing"}
    assert matches["Exact"].score > matches["Broad"].score
    assert matches["Broad"].item.genres == ["Young Adult"]
    assert matches["Missing"].item.genres == []
    assert "Google Books" in matches["Broad"].reasons[0]
    assert "Fantasy" in matches["Exact"].reasons[0]


# --- Migrations -------------------------------------------------------------------------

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


# --- Pdf export -------------------------------------------------------------------------

def _item(index: int, **fields) -> Item:
    values = {
        "id": index, "user_id": 1, "title": f"Item {index}", "media_type": "book", "creator": "Someone",
        "release_year": 2001, "rating": 4, "is_favourite": False, "status": "wishlist",
        "genres": "Genrewhale", "notes": None,
    }
    tags = fields.pop("tags", [])
    values.update(fields)
    item = Item(**values)
    item.tags = [Tag(name=name, user_id=1) for name in tags]
    return item


@pytest.fixture
def readable_pdfs(monkeypatch):
    """Uncompressed output, so text drawn in the built-in fonts can be searched in the bytes."""
    monkeypatch.setattr(rl_config, "pageCompression", 0)


def test_shared_pdf_leaves_out_notes_tags_and_statuses(readable_pdfs):
    items = [_item(1, notes="Zebranote private thought", tags=["tagzebra"], status="wishlist")]
    own = services.build_items_pdf(title="Mine", owner_name="Owner", items=items)
    shared = services.build_items_pdf(title="Mine", owner_name="Owner", items=items, include_private=False)

    assert b"Zebranote" in own and b"tagzebra" in own and b"(Wishlist)" in own
    assert b"Zebranote" not in shared
    assert b"tagzebra" not in shared
    assert b"(Wishlist)" not in shared
    assert b"Genrewhale" in shared  # genres are public, as on the shared page


@pytest.mark.parametrize("include_private", [True, False])
def test_awkward_content_still_renders(include_private):
    items = [
        _item(1, title="A" * 60 + " title with an unbroken run of letters " * 3, media_type="movie"),
        _item(2, title="Dvořák: “From the New World”", creator="Antonín Dvořák", media_type="album"),
        _item(3, title="Война и мир 千と千尋", creator=None, release_year=None, rating=None, media_type="song"),
        _item(4, title="<b>not markup</b> & <script>", notes="<i>still not markup</i> & more\nline two",
              tags=[f"tag-{n}-with-a-long-name" for n in range(20)], media_type="tv", is_favourite=True),
        _item(5, notes="Long note. " * 500, media_type="other", status="completed"),
    ]
    pdf = services.build_items_pdf(
        title="A collection name long enough to wrap over several lines of the opening band, " * 2,
        description="A long description. " * 50,
        owner_name="A very long owner name that will not fit on the eyebrow line of the band at all",
        items=items,
        include_private=include_private,
    )
    assert pdf.startswith(b"%PDF")


def test_empty_export_and_library_accent():
    empty = services.build_items_pdf(title="Nothing", owner_name="Owner", items=[], empty_message="Empty here.")
    library = services.build_items_pdf(title="Owner's library", owner_name="Owner", items=[_item(1)],
                                         kind="Library", accent="library")
    assert empty.startswith(b"%PDF") and library.startswith(b"%PDF")


def test_headings_use_the_bundled_fraunces_font():
    assert services.DISPLAY == "Fraunces-SemiBold"
    assert services.DISPLAY_ITALIC == "Fraunces-SemiBoldItalic"
    licence = json.loads(services.FONT_FILE.read_text(encoding="utf-8"))["OFL.txt"]
    assert "SIL Open Font License, Version 1.1" in licence


# --- Cover thumbnails (downloads are faked: tests never touch the network) ----------------------------
TMDB = "https://image.tmdb.org/t/p/w500/poster.jpg"
ITUNES = "https://is3-ssl.mzstatic.com/image/thumb/Music/v4/cover.jpg/600x600bb.jpg"


def _png(width: int = 60, height: int = 90) -> bytes:
    out = BytesIO()
    Image.new("RGB", (width, height), (200, 40, 30)).save(out, "PNG")
    return out.getvalue()


def _image_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "image/png"}, content=_png())


@pytest.fixture
def covers_on(monkeypatch):
    """Turn cover downloads on, with a fake HTTP transport; returns a function that installs a handler."""
    settings = replace(get_settings(), pdf_covers=True)
    monkeypatch.setattr(clients, "get_settings", lambda: settings)
    clients.clear_cache()
    calls: list[str] = []

    def install(handler):
        def recording(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return handler(request)

        monkeypatch.setattr(clients, "_client", httpx.Client(transport=httpx.MockTransport(recording)))
        return calls

    yield install
    clients.clear_cache()


@pytest.mark.parametrize(("url", "allowed"), [
    (TMDB, True),
    (ITUNES, True),
    ("https://books.google.com/books/content?id=x&printsec=frontcover&img=1", True),
    ("https://covers.openlibrary.org/b/id/1-L.jpg", True),
    ("https://ia800505.us.archive.org/view_archive.php?file=1-L.jpg", True),
    ("http://image.tmdb.org/t/p/w500/poster.jpg", False),  # not https
    ("https://example.com/cover.jpg", False),
    ("https://169.254.169.254/latest/meta-data/", False),
    ("https://localhost/cover.jpg", False),
    ("https://image.tmdb.org.attacker.example/x.jpg", False),
    ("https://evilmzstatic.com/x.jpg", False),
    ("https://user:pass@image.tmdb.org/x.jpg", False),
    ("https://image.tmdb.org:8443/x.jpg", False),
    ("not a url", False),
    (None, False),
])
def test_covers_are_only_downloaded_from_provider_image_hosts(url, allowed):
    assert clients.is_allowed(url) is allowed


def test_pdf_includes_cover_thumbnails_and_caches_them(covers_on):
    calls = covers_on(_image_response)
    items = [
        _item(1, image_url=TMDB, media_type="movie"),
        _item(2, image_url=TMDB, media_type="movie"),  # same cover: downloaded once
        _item(3, image_url=ITUNES, media_type="song"),
        _item(4, image_url="https://example.com/cover.jpg"),  # not a provider host: drawn tile
    ]
    with_covers = services.build_items_pdf(title="Covers", owner_name="Owner", items=items)
    assert sorted(calls) == sorted([TMDB, ITUNES])
    without = services.build_items_pdf(title="Covers", owner_name="Owner", items=[_item(9)])
    assert with_covers.count(b"/Subtype /Image") > without.count(b"/Subtype /Image")

    services.build_items_pdf(title="Again", owner_name="Owner", items=items)
    assert len(calls) == 2  # the second export uses the cache

    thumbs = clients.fetch_covers([(TMDB, False), (ITUNES, True)])
    assert Image.open(BytesIO(thumbs[(TMDB, False)])).size == (240, 360)  # 2:3, like the web's covers
    assert Image.open(BytesIO(thumbs[(ITUNES, True)])).size == (240, 240)  # square for music


def test_redirects_are_only_followed_to_provider_hosts(covers_on):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "image.tmdb.org":
            return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data/"})
        if request.url.host == "covers.openlibrary.org":
            return httpx.Response(302, headers={"location": "https://archive.org/download/covers/1-L.jpg"})
        if request.url.host == "archive.org":
            return httpx.Response(302, headers={"location": "https://ia800505.us.archive.org/view?file=1-L.jpg"})
        return _image_response(request)

    calls = covers_on(handler)
    library = "https://covers.openlibrary.org/b/id/1-L.jpg"
    found = clients.fetch_covers([(TMDB, False), (library, False)])
    assert (TMDB, False) not in found
    assert (library, False) in found  # Open Library's own redirects are followed
    assert not any("169.254" in url for url in calls)


@pytest.mark.parametrize("response", [
    httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html></html>"),
    httpx.Response(404, headers={"content-type": "image/png"}),
    httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"not really an image"),
    httpx.Response(200, headers={"content-type": "image/png", "content-length": str(clients.MAX_BYTES + 1)},
                   content=b"x"),
])
def test_unusable_covers_fall_back_to_drawn_tiles(covers_on, response):
    covers_on(lambda request: response)
    assert clients.fetch_covers([(TMDB, False)]) == {}
    pdf = services.build_items_pdf(title="Fallback", owner_name="Owner", items=[_item(1, image_url=TMDB)])
    assert pdf.startswith(b"%PDF")


def test_cover_downloads_can_be_switched_off(monkeypatch):
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no cover should be downloaded")

    monkeypatch.setattr(clients, "_client", httpx.Client(transport=httpx.MockTransport(fail)))
    assert get_settings().pdf_covers is False  # CURIO_PDF_COVERS=false in the test environment
    pdf = services.build_items_pdf(title="Offline", owner_name="Owner", items=[_item(1, image_url=TMDB)])
    assert pdf.startswith(b"%PDF")


# --- Performance ------------------------------------------------------------------------

@contextmanager
def count_queries():
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _perf_create_item(client, title, media_type="movie", **fields):
    token = extract_csrf(client.get("/items/new").text)
    data = {"csrf_token": token, "media_type": media_type, "title": title, "status": "completed",
            "genres": "Science Fiction, Drama", "tags": "space, rewatch", "rating": "5"}
    data.update(fields)
    response = client.post("/items/new", data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def _perf_create_collection(client, name):
    token = extract_csrf(client.get("/collections").text)
    response = client.post("/collections", data={"csrf_token": token, "name": name}, follow_redirects=False)
    return int(response.headers["location"].rsplit("/", 1)[1])


def _perf_add(client, collection_id, item_ids):
    token = extract_csrf(client.get(f"/collections/{collection_id}").text)
    client.post(f"/collections/{collection_id}/items",
                data={"csrf_token": token, "item_ids": [str(i) for i in item_ids]})


def _library(client, size=12):
    ids = [_perf_create_item(client, f"Film {n}") for n in range(size)]
    collection_id = _perf_create_collection(client, "Favourites")
    _perf_add(client, collection_id, ids)
    return ids, collection_id


def _queries_for(client, url) -> int:
    client.get(url)  # warm caches (and template compilation)
    with count_queries() as statements:
        assert client.get(url).status_code == 200
    return len(statements)


# --- Statement counts -------------------------------------------------------------------
def test_page_query_counts_stay_small_and_do_not_grow_with_the_library(logged_in):
    ids, collection_id = _library(logged_in, size=12)
    budgets = {
        "/dashboard": 5,
        "/items": 4,
        "/items?q=film": 4,
        f"/items/{ids[0]}": 3,
        f"/items/{ids[0]}/edit": 4,
        "/items/new": 3,
        "/collections": 2,
        f"/collections/{collection_id}": 4,
        "/discover": 1,
        "/recommendations": 1,
        "/profile": 2,
        f"/collections/{collection_id}/export.pdf": 4,
    }
    used = {url: _queries_for(logged_in, url) for url in budgets}
    over = {url: (used[url], budget) for url, budget in budgets.items() if used[url] > budget}
    assert not over, f"pages over their query budget (used, budget): {over}; all pages: {used}"

    # Twelve more items (with tags, in the collection) must not add queries: no N+1 patterns.
    more = [_perf_create_item(logged_in, f"Film {n}") for n in range(12, 24)]
    _perf_add(logged_in, collection_id, more)
    for url in ("/dashboard", "/items", f"/collections/{collection_id}", f"/collections/{collection_id}/export.pdf"):
        assert _queries_for(logged_in, url) == used[url], url


def test_discover_ranks_from_the_cache_until_the_library_changes(logged_in):
    _perf_create_item(logged_in, "Arrival")
    _perf_create_item(logged_in, "Contact")
    recommendation.reset_caches()
    with count_queries() as cold:
        logged_in.get("/discover")
    with count_queries() as warm:
        logged_in.get("/discover")
    assert len(cold) <= 3  # user, library (with tags), shared community items
    assert len(warm) == 1  # only the signed-in user

    # Saving a suggested title must take it out of the suggestions straight away.
    page = logged_in.get("/recommendations").text
    media_type, title = re.search(
        r'name="media_type" value="(\w+)">\s*<input type="hidden" name="title" value="([^"]+)"', page
    ).groups()
    _perf_create_item(logged_in, title.replace("&#39;", "'").replace("&amp;", "&"), media_type=media_type)
    assert f'name="title" value="{title}"' not in logged_in.get("/recommendations").text


def test_read_pages_use_autocommit_and_writes_use_transactions(logged_in):
    isolation: list[str | None] = []

    def record(conn, *_args):
        isolation.append(conn.get_execution_options().get("isolation_level"))

    event.listen(engine, "before_cursor_execute", record)
    try:
        logged_in.get("/items")
        reads = list(isolation)
        isolation.clear()
        _perf_create_item(logged_in, "Arrival")
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert reads and set(reads) == {"AUTOCOMMIT"}
    assert None in isolation  # the POST ran in an ordinary transaction


# --- Online suggestions load in the background ----------------------------------------------
def _fake_discover(calls):
    def discover(media_type, genre, limit=10):
        calls.append((media_type, genre))
        return [MetadataResult(source="tmdb", external_id=f"9{len(calls)}", media_type=media_type,
                               title=f"Online {genre} pick", genres=[genre], creator="Someone")]
    return discover


def test_online_suggestions_do_not_block_the_page(logged_in, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(clients, "discover", _fake_discover(calls))
    _perf_create_item(logged_in, "Arrival")

    page = logged_in.get("/recommendations")
    assert page.status_code == 200
    assert calls == []  # the page itself never waits for the providers
    assert 'data-fragment-src="/recommendations/results?online=1"' in page.text
    assert "for more matches" in page.text

    fragment = logged_in.get("/recommendations/results?online=1")
    assert calls  # the background request does the online search
    assert "Online Science Fiction pick" in fragment.text
    assert "<html" not in fragment.text  # just the results, not a whole page
    assert 'name="next" value="/recommendations?online=1"' in fragment.text
    assert "data-fragment-message=" in fragment.text


def test_online_suggestions_without_javascript_render_in_one_go(logged_in, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(clients, "discover", _fake_discover(calls))
    _perf_create_item(logged_in, "Arrival")
    page = logged_in.get("/recommendations?wait=1").text
    assert calls
    assert "Online Science Fiction pick" in page
    assert "data-fragment-src" not in page


def test_online_matches_take_priority_and_are_shared_across_pages(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(clients, "discover", _fake_discover(calls))
    _perf_create_item(logged_in, "Arrival", genres="Science Fiction", tags="private-label")
    for path in ("/dashboard", "/discover"):
        assert f'data-fragment-src="{path}?suggestions_only=1"' in logged_in.get(path).text
    assert calls == []
    data = logged_in.get("/api/recommendations").json()
    assert data["online_used"] and not data["online_errors"]
    assert [row["origin"] for row in data["recommendations"]] == ["online"]
    for path in ("/dashboard?suggestions_only=1", "/discover?suggestions_only=1", "/recommendations/results"):
        html = logged_in.get(path).text
        assert "Online Science Fiction pick" in html and "<html" not in html
    assert calls == [("movie", "Science Fiction")]


@pytest.mark.parametrize("outcome", ["unreachable", "empty", "already saved", "unrelated"])
def test_no_usable_online_match_falls_back_to_catalogue(logged_in, monkeypatch, outcome):
    def discover(media_type, genre, limit):
        if outcome == "unreachable":
            raise ExternalServiceError("Provider unavailable")
        if outcome == "empty":
            return []
        title = "Arrival" if outcome == "already saved" else "Different title"
        genres = [genre] if outcome == "already saved" else ["Comedy"]
        return [MetadataResult(source="tmdb", external_id="77", media_type=media_type, title=title, genres=genres)]

    monkeypatch.setattr(clients, "discover", discover)
    _perf_create_item(logged_in, "Arrival", genres="Science Fiction")
    data = logged_in.get("/api/recommendations?type=movie").json()
    assert not data["online_used"]
    assert bool(data["online_errors"]) == (outcome == "unreachable")
    assert {row["origin"] for row in data["recommendations"]} == {"catalogue"}
    assert all(row["title"] != "Arrival" for row in data["recommendations"])


def test_local_only_and_empty_library_skip_online_search(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(clients, "discover", _fake_discover(calls))
    assert logged_in.get("/api/recommendations").json()["cold_start"]
    _perf_create_item(logged_in, "Arrival")
    assert "data-fragment-src" not in logged_in.get("/recommendations?online=0").text
    assert not logged_in.get("/api/recommendations?online=0").json()["online_used"]
    assert calls == []


def test_shared_items_do_not_expose_private_preferences_to_recommendations(logged_in):
    item_id = _perf_create_item(logged_in, "Arrival", tags="private-label", is_favourite="1")
    collection_id = _perf_create_collection(logged_in, "Films")
    _perf_add(logged_in, collection_id, [item_id])
    _register("bob")
    with SessionLocal() as db:
        owner = services.get_user_by_username(db, "alice")
        viewer = services.get_user_by_username(db, "bob")
        services.enable_sharing(db, owner, collection_id)
        [personal] = recommendation.library_content(db, owner)
        [shared] = recommendation.community_content(db, viewer)
        assert personal.tags == ["private-label"] and personal.is_favourite and personal.rating == 5
        assert shared.tags == [] and not shared.is_favourite and shared.rating is None
        assert not recommend([make("Other", tags=["private-label"])], [shared])
        assert recommend([make("Other", genres=["Drama"])], [shared])


def test_online_providers_are_queried_in_parallel(monkeypatch):
    running = {"now": 0, "most": 0}
    lock = threading.Lock()

    def slow_discover(media_type, genre, limit=10):
        with lock:
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
        time.sleep(0.2)
        with lock:
            running["now"] -= 1
        return []

    monkeypatch.setattr(clients, "discover", slow_discover)
    library = [
        ContentItem(media_type=t, title=f"{t} {g}", genres=[g], rating=5)
        for t in ("book", "song", "album") for g in ("Rock", "Jazz")
    ]
    started = time.perf_counter()
    recommendation.online_content(library)
    assert running["most"] > 1
    assert time.perf_counter() - started < 0.2 * 6


# --- Static files and profiling ----------------------------------------------------------------
def test_static_files_are_fingerprinted_cached_and_compressed(client):
    page = client.get("/login").text
    css_url = re.search(r'href="(/static/css/curio\.css\?v=[0-9a-f]{12})"', page).group(1)
    response = client.get(css_url, headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["content-encoding"] == "gzip"
    # Pages themselves are never compressed (they contain the CSRF token).
    assert "content-encoding" not in client.get("/login", headers={"Accept-Encoding": "gzip"}).headers


def test_profiler_adds_server_timing_and_logs_slow_requests(caplog):
    profiled = ProfilingMiddleware(app, enabled=True, slow_request_ms=0)
    with TestClient(profiled) as client, caplog.at_level(logging.INFO, logger="curio.perf"):
        response = client.get("/health")
    assert re.fullmatch(r'app;dur=\d+\.\d, db;dur=\d+\.\d;desc="\d+ queries"', response.headers["server-timing"])
    assert any("GET /health -> 200" in record.message and "[slow request]" in record.message
               for record in caplog.records)


# --- Recommendation engine --------------------------------------------------------------

def make(title, media_type="movie", genres=(), creator=None, tags=(), keywords=(), rating=None, fav=False, **kw):
    return ContentItem(
        media_type=media_type,
        title=title,
        creator=creator,
        genres=list(genres),
        tags=list(tags),
        keywords=list(keywords),
        rating=rating,
        is_favourite=fav,
        **kw,
    )


CANDIDATES = [
    make("Arrival", genres=["Science Fiction", "Drama"], creator="Denis Villeneuve", keywords=["aliens", "language"]),
    make("Notting Hill", genres=["Romance", "Comedy"], creator="Roger Michell"),
    make("The Dark Knight", genres=["Action", "Crime"], creator="Christopher Nolan"),
    make("Dune", media_type="book", genres=["Science Fiction"], creator="Frank Herbert", keywords=["desert"]),
]


def test_preference_weight_orders_ratings():
    assert preference_weight(1, False) < 0 < preference_weight(3, False) < preference_weight(5, False)
    assert preference_weight(5, True) > preference_weight(5, False)
    assert preference_weight(None, False) == 1.0


def test_recommends_items_matching_liked_genres_first():
    library = [
        make("Interstellar", genres=["Sci-Fi", "Drama"], creator="Christopher Nolan", rating=5, fav=True),
        make("Blade Runner 2049", genres=["Science Fiction"], creator="Denis Villeneuve", rating=4),
    ]
    results = recommend(library, CANDIDATES, limit=10)
    titles = [r.item.title for r in results]
    assert titles[0] == "Arrival"  # shares genre AND director
    assert "Notting Hill" not in titles  # no shared meaningful features
    assert results[0].match_percent == 95
    assert any("Science Fiction" in reason for reason in results[0].reasons)


def test_owned_items_are_excluded():
    library = [make("Arrival", genres=["Science Fiction"], rating=5)]
    titles = [r.item.title for r in recommend(library, CANDIDATES)]
    assert "Arrival" not in titles


def test_low_ratings_push_matching_candidates_down():
    library = [
        make("Love Actually", genres=["Romance", "Comedy"], rating=1),
        make("Alien", genres=["Science Fiction", "Horror"], rating=5),
    ]
    titles = [r.item.title for r in recommend(library, CANDIDATES)]
    assert "Notting Hill" not in titles
    assert "Arrival" in titles


def test_media_type_filter():
    library = [make("Foundation", media_type="book", genres=["Science Fiction"], rating=5)]
    results = recommend(library, CANDIDATES, media_type="book")
    assert [r.item.title for r in results] == ["Dune"]


def test_profile_requires_positive_preferences():
    library = [make("Bad Movie", genres=["Horror"], rating=1)]
    assert recommend(library, CANDIDATES) == []
    assert build_profile(library)["genre:horror"] < 0


def test_starter_picks_for_cold_start():
    pool = [make("A", starter=True), make("B"), make("C", media_type="book", starter=True)]
    assert [r.item.title for r in starter_picks(pool)] == ["A", "C"]
    assert [r.item.title for r in starter_picks(pool, media_type="book")] == ["C"]


# --- Regressions ------------------------------------------------------------------------

def _regression_add_item(client, **fields):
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
    response = _regression_add_item(logged_in, collection_ids=["²", "99999999999999999999"])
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
    item_url = _regression_add_item(logged_in, genres="G" * 5000 + ", Fantasy").headers["location"]
    genres = logged_in.get("/api" + item_url).json()["genres"]
    assert all(len(g) <= 40 for g in genres)
    assert "Fantasy" in genres


# --- Collections stay up to date -----------------------------------------------------
def test_collection_updated_at_changes_when_membership_changes(logged_in):
    item_id = int(_regression_add_item(logged_in).headers["location"].rsplit("/", 1)[1])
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
    _regression_add_item(logged_in, tags="space, classic")
    logged_in.post("/profile/delete", data={"csrf_token": csrf("/profile"), "delete_password": "Password123"})
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Item.id))) == 0
        assert db.scalar(select(func.count(Tag.id))) == 0


# --- Configuration -----------------------------------------------------------------
def test_production_requires_a_secret_key(monkeypatch):
    monkeypatch.setenv("CURIO_ENV", "production")
    monkeypatch.setenv("CURIO_SECRET_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError):
            get_settings()
        monkeypatch.setenv("CURIO_SECRET_KEY", "a-long-random-production-secret")
        settings = get_settings()
        assert settings.secure_cookies is True
        assert settings.debug is False
    finally:
        get_settings.cache_clear()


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
    _regression_add_item(logged_in, rating="5", genres="Science Fiction", status="completed")
    _regression_add_item(logged_in, title="Inception", media_type="movie", rating="4", status="wishlist", is_favourite="1")
    html = logged_in.get("/dashboard").text
    for marker in ('class="donut"', 'class="thinbar"', 'class="colchart"', 'class="hbars"', 'data-view="table"',
                   'data-tip-value="1 item · 50%"', "Library mix", "Average rating"):
        assert marker in html, marker
    assert "&lt;span" not in html  # macro bodies are rendered as markup, not escaped text
    stats = logged_in.get("/api/stats").json()
    assert sum(entry["count"] for entry in stats["monthly_additions"]) == 2


# --- Security and text ------------------------------------------------------------------

def test_password_hash_round_trip():
    stored = hash_password("Secret123")
    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("Secret123", stored)
    assert not verify_password("secret123", stored)
    assert not needs_rehash(stored)


def test_password_hashes_are_salted():
    assert hash_password("Same123") != hash_password("Same123")


def test_verify_rejects_malformed_hash():
    assert not verify_password("anything", "not-a-hash")


def test_canonical_genres_normalises_synonyms_and_compounds():
    assert canonical_genres(["Sci-Fi & Fantasy"]) == ["science fiction", "fantasy"]
    assert canonical_genres("Fiction / Science Fiction / General") == ["fiction", "science fiction"]
    assert canonical_genres(["Hip-Hop/Rap", "R&B/Soul"]) == ["hip-hop", "rap", "r&b", "soul"]


def test_display_genre():
    assert display_genre("science fiction") == "Science Fiction"
    assert display_genre("r&b") == "R&B"
    assert display_genre("hip-hop") == "Hip-Hop"


def test_clean_list_dedupes_and_limits():
    assert clean_list("Space, space , #Reread,,", max_items=5, lower=True) == ["space", "reread"]
    assert len(clean_list([f"t{i}" for i in range(30)], max_items=3)) == 3


def test_extract_keywords_skips_stopwords():
    keywords = extract_keywords("The Martian", "An astronaut is stranded on Mars and must survive on Mars.")
    assert keywords[0] == "mars"
    assert "the" not in keywords and "and" not in keywords
