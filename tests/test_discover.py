"""Discover page: popular picks, browsing by type and genre (no real API calls)."""

from app.database import SessionLocal
from app.services import recommendation_service, user_service
from tests.conftest import extract_csrf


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
        user = user_service.get_user_by_username(db, "alice")
        before = [rec.item.title for rec in recommendation_service.popular_picks(db, user, media_type="book")]
    assert "Dune" in before

    assert _add_item(logged_in, title="Dune", creator="Frank Herbert").status_code == 303
    with SessionLocal() as db:
        user = user_service.get_user_by_username(db, "alice")
        after = [rec.item.title for rec in recommendation_service.popular_picks(db, user, media_type="book")]
    assert "Dune" not in after


def test_discover_genre_filter_matches_case_insensitively(logged_in):
    page = logged_in.get("/discover?genre=science+fiction").text
    # Shown with the catalogue's spelling, with matching suggestions underneath.
    assert "in Science Fiction" in page
    assert 'aria-current="true">Science Fiction</a>' in page

    unknown = logged_in.get("/discover?genre=Polka+Noir").text
    assert "No suggestions in “Polka Noir” right now." in unknown
