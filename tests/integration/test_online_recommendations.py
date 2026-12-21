from __future__ import annotations

import pytest

from app.core.exceptions import ExternalServiceError
from app.recommendations import candidates
from app.recommendations.engine import recommend
from app.schemas.metadata import MetadataResult
from app.services import metadata_service
from tests.helpers import content_item, create_rated_item


def test_google_books_subject_helps_broad_labels_without_changing_genres(monkeypatch):
    def discover(media_type, genre, limit):
        assert (media_type, genre, limit) == ("book", "Fantasy", 20)
        return [
            MetadataResult(source="google_books", media_type="book", title=title, external_id=title, genres=genres)
            for title, genres in [("Exact", ["Fantasy"]), ("Broad", ["Juvenile Fiction"]),
                                  ("Missing", []), ("Unrelated", ["Cooking"])]
        ]

    monkeypatch.setattr(metadata_service, "discover", discover)
    library = [content_item("The Hobbit", media_type="book", genres=["Fantasy"])]
    pool, errors = candidates.online_content(library)
    assert not errors
    matches = {r.item.title: r for r in recommend(library, pool)}
    assert set(matches) == {"Exact", "Broad", "Missing"}
    assert matches["Exact"].score > matches["Broad"].score
    assert matches["Broad"].item.genres == ["Young Adult"]
    assert matches["Missing"].item.genres == []
    assert "Google Books" in matches["Broad"].reasons[0]
    assert "Fantasy" in matches["Exact"].reasons[0]


def _fake_discover(calls):
    def discover(media_type, genre, limit=10):
        calls.append((media_type, genre))
        return [MetadataResult(source="tmdb", external_id=f"9{len(calls)}", media_type=media_type,
                               title=f"Online {genre} pick", genres=[genre], creator="Someone")]
    return discover


def test_online_suggestions_do_not_block_the_page(logged_in, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(metadata_service, "discover", _fake_discover(calls))
    create_rated_item(logged_in, "Arrival")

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
    monkeypatch.setattr(metadata_service, "discover", _fake_discover(calls))
    create_rated_item(logged_in, "Arrival")
    page = logged_in.get("/recommendations?wait=1").text
    assert calls
    assert "Online Science Fiction pick" in page
    assert "data-fragment-src" not in page


def test_online_matches_take_priority_and_are_shared_across_pages(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(metadata_service, "discover", _fake_discover(calls))
    create_rated_item(logged_in, "Arrival", genres="Science Fiction", tags="private-label")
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

    monkeypatch.setattr(metadata_service, "discover", discover)
    create_rated_item(logged_in, "Arrival", genres="Science Fiction")
    data = logged_in.get("/api/recommendations?type=movie").json()
    assert not data["online_used"]
    assert bool(data["online_errors"]) == (outcome == "unreachable")
    assert {row["origin"] for row in data["recommendations"]} == {"catalogue"}
    assert all(row["title"] != "Arrival" for row in data["recommendations"])


def test_local_only_and_empty_library_skip_online_search(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(metadata_service, "discover", _fake_discover(calls))
    assert logged_in.get("/api/recommendations").json()["cold_start"]
    create_rated_item(logged_in, "Arrival")
    assert "data-fragment-src" not in logged_in.get("/recommendations?online=0").text
    assert not logged_in.get("/api/recommendations?online=0").json()["online_used"]
    assert calls == []
