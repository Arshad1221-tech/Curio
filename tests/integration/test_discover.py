from __future__ import annotations

from app.database import SessionLocal
from app.recommendations import service as recommendations
from app.schemas.metadata import MetadataResult
from app.services import cover_service, metadata_service, user_service
from tests.helpers import extract_csrf, post_book


def test_metadata_search_requires_tmdb_key(logged_in):
    response = logged_in.get("/api/metadata/search?type=movie&q=inception")
    assert response.status_code == 503
    assert "TMDB" in response.json()["detail"]


def test_metadata_search_uses_service(logged_in, monkeypatch):
    fake = MetadataResult(source="google_books", external_id="abc123", media_type="book", title="Dune", genres=["Fiction"])
    monkeypatch.setattr(metadata_service.google_books_client(), "search", lambda query, limit=10: [fake])
    data = logged_in.get("/api/metadata/search?type=book&q=dune").json()
    assert data["results"][0]["title"] == "Dune"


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
    monkeypatch.setattr(cover_service, "find_cover", lambda *args, **kwargs: "https://img.example/dune.jpg")
    saved = logged_in.post(f"/api/items/{item_id}/cover", headers={"X-CSRF-Token": extract_csrf(page)}).json()
    assert saved == {"image_url": "https://img.example/dune.jpg"}
    assert logged_in.get(f"/api/items/{item_id}").json()["image_url"] == "https://img.example/dune.jpg"
    assert "data-cover-auto" not in logged_in.get(item_url).text.split('class="detail-cover"')[1][:400]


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
        user = user_service.get_user_by_username(db, "alice")
        before = [rec.item.title for rec in recommendations.popular_picks(db, user, media_type="book")]
    assert "Dune" in before

    assert post_book(logged_in, title="Dune", creator="Frank Herbert").status_code == 303
    with SessionLocal() as db:
        user = user_service.get_user_by_username(db, "alice")
        after = [rec.item.title for rec in recommendations.popular_picks(db, user, media_type="book")]
    assert "Dune" not in after


def test_discover_genre_filter_matches_case_insensitively(logged_in):
    page = logged_in.get("/discover?genre=science+fiction").text
    # Shown with the catalogue's spelling, with matching suggestions underneath.
    assert "in Science Fiction" in page
    assert 'aria-current="true">Science Fiction</a>' in page

    unknown = logged_in.get("/discover?genre=Polka+Noir").text
    assert "No suggestions in “Polka Noir” right now." in unknown
