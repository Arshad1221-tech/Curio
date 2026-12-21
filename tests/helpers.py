from __future__ import annotations

import re

from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Collection, collection_items, Item, Tag
from app.recommendations.features import ContentItem
from app.schemas.user import UserCreate
from app.services import user_service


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
        user = user_service.get_user_by_username(db, username)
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
        return user_service.register_user(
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
