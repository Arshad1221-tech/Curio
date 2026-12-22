"""Shared fixtures and helpers. Tests use a temporary SQLite database and never go online."""

from __future__ import annotations

import atexit
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

# Configure the temporary database before importing the application.
_TMP_DIR = Path(tempfile.mkdtemp(prefix="curio-tests-"))
atexit.register(shutil.rmtree, _TMP_DIR, ignore_errors=True)
os.environ.update(
    CURIO_ENV="development",
    CURIO_DATABASE_URL=f"sqlite:///{(_TMP_DIR / 'test.db').as_posix()}",
    CURIO_SECRET_KEY="test-secret-key-not-for-production",
    GOOGLE_BOOKS_API_KEY="",
    TMDB_API_KEY="",
    TMDB_READ_ACCESS_TOKEN="",
    CURIO_AUTO_COVERS="false",  # tests never call the real metadata APIs
    CURIO_PDF_COVERS="false",  # ...or download cover images for PDFs
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth, recommendations
from app.database import engine, SessionLocal
from app.main import app
from app.models import Base, Collection, collection_items, Item, Tag
from app.recommendations import ContentItem
from app.schemas import UserCreate

atexit.register(engine.dispose)
if engine.url.database != (_TMP_DIR / "test.db").as_posix():  # the fixtures below drop every table
    raise RuntimeError("Tests must run against the temporary SQLite database.")


# Fixtures
@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    recommendations.reset_caches()  # ids restart with every fresh database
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


# Helpers
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')


def extract_csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "CSRF token not found in page"
    return match.group(1)


def post_film(client, **overrides):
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


def post_collection(client, name, description=""):
    token = extract_csrf(client.get("/collections").text)
    return client.post(
        "/collections", data={"csrf_token": token, "name": name, "description": description}, follow_redirects=False
    )


def create_item(client, title, media_type="movie", **fields):
    token = extract_csrf(client.get("/items/new").text)
    response = client.post(
        "/items/new",
        data={"csrf_token": token, "media_type": media_type, "title": title, "status": "completed", **fields},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def add_members(client, collection_id, *item_ids, follow=True):
    token = extract_csrf(client.get(f"/collections/{collection_id}").text)
    return client.post(
        f"/collections/{collection_id}/items",
        data={"csrf_token": token, "item_ids": [str(i) for i in item_ids]},
        follow_redirects=follow,
    )


def collection_id_from(response) -> int:
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def collection_names(username="alice"):
    with SessionLocal() as db:
        user = auth.get_user_by_username(db, username)
        return sorted(db.scalars(select(Collection.name).where(Collection.user_id == user.id)))


def membership_count(collection_id, item_id):
    with SessionLocal() as db:
        return db.scalar(
            select(func.count()).select_from(collection_items).where(
                collection_items.c.collection_id == collection_id, collection_items.c.item_id == item_id
            )
        )


def register_user(username):
    with SessionLocal() as db:
        return auth.register_user(
            db,
            UserCreate(username=username, email=f"{username}@example.com", password="Password123",
                       confirm_password="Password123"),
        ).id


def post_book(client, **fields):
    data = {"csrf_token": extract_csrf(client.get("/items/new").text), "media_type": "book", "title": "Dune"}
    data.update(fields)
    return client.post("/items/new", data=data, follow_redirects=False)


def pdf_item(index: int, **fields) -> Item:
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


def create_rated_item(client, title, media_type="movie", **fields):
    data = {"genres": "Science Fiction, Drama", "tags": "space, rewatch", "rating": "5"}
    data.update(fields)
    return create_item(client, title, media_type, **data)


def create_shelf(client, name):
    return collection_id_from(post_collection(client, name))


def content_item(title, media_type="movie", genres=(), creator=None, tags=(), keywords=(), rating=None, fav=False, **kw):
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
