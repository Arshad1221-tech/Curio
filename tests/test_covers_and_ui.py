"""Cover-art lookup and login-page UI tests (no real API calls)."""

from app.schemas.metadata import MetadataResult
from app.services import cover_service
from tests.conftest import extract_csrf


def _result(title, image="https://img.example/x.jpg", year=None, creator=None):
    return MetadataResult(source="google_books", external_id="x", media_type="book", title=title,
                          image_url=image, release_year=year, creator=creator)


def test_best_match_requires_a_matching_title():
    results = [_result("Something Else"), _result("Dune Messiah", image="https://img.example/messiah.jpg"),
               _result("Dune", image="https://img.example/dune.jpg", creator="Frank Herbert")]
    assert cover_service._best_match(results, "Dune", "Frank Herbert", 1965).image_url == "https://img.example/dune.jpg"
    assert cover_service._best_match([_result("Something Else")], "Dune", None, None) is None
    assert cover_service._best_match([_result("Dune", image=None)], "Dune", None, None) is None


def test_best_match_prefers_the_right_year_and_ignores_punctuation():
    results = [_result("Dune", image="https://img.example/1984.jpg", year=1984),
               _result("Dune", image="https://img.example/2021.jpg", year=2021)]
    assert cover_service._best_match(results, "Dune", None, 2021).image_url == "https://img.example/2021.jpg"
    assert cover_service._best_match([_result("Humble")], "HUMBLE.", None, None) is not None


def test_find_cover_uses_search_and_caches(monkeypatch):
    calls = []

    def fake_search(media_type, query, limit=10):
        calls.append(query)
        return [_result("Project Hail Mary", image="https://img.example/phm.jpg")]

    monkeypatch.setattr(cover_service.metadata_service, "search", fake_search)
    monkeypatch.setattr(cover_service, "get_settings", lambda: type("S", (), {"auto_covers": True})())
    first = cover_service.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
    second = cover_service.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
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
    monkeypatch.setattr(cover_service, "find_cover", lambda *args, **kwargs: "https://img.example/dune.jpg")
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
