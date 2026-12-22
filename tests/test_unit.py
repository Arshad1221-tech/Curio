"""Unit tests: isolated functions, validation, security and recommendation scoring."""

from __future__ import annotations

import dataclasses

import httpx
import pytest

from app import metadata, recommendations
from app.auth import hash_password, needs_rehash, verify_password
from app.config import get_settings
from app.dashboard import axis_ticks, percentages, share_of
from app.metadata import MetadataClientError, TMDBClient
from app.models import collection_name_key
from app.recommendations import build_profile, preference_weight, recommend, starter_picks
from app.schemas import MetadataResult
from app.utils import canonical_genres, clean_list, display_genre, extract_keywords, MAX_ID, parse_id_list, parse_int
from conftest import content_item


# Text and chart helpers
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


def test_canonical_genres_normalises_synonyms_and_compounds():
    assert canonical_genres(["Sci-Fi & Fantasy"]) == ["science fiction", "fantasy"]
    assert canonical_genres("Fiction / Science Fiction / General") == ["fiction", "science fiction"]
    assert canonical_genres(["Hip-Hop/Rap", "R&B/Soul"]) == ["hip-hop", "rap", "r&b", "soul"]


def test_display_genre():
    assert display_genre("science fiction") == "Science Fiction"
    assert display_genre("r&b") == "R&B"
    assert display_genre("hip-hop") == "Hip-Hop"


def test_extract_keywords_skips_stopwords():
    keywords = extract_keywords("The Martian", "An astronaut is stranded on Mars and must survive on Mars.")
    assert keywords[0] == "mars"
    assert "the" not in keywords and "and" not in keywords


# Input parsing
def test_name_key_ignores_case_and_spacing():
    assert collection_name_key("Movies") == collection_name_key("movies") == collection_name_key("MOVIES")
    assert collection_name_key("Movies   ") == collection_name_key("  movies") == "movies"
    assert collection_name_key("My   Movies") == collection_name_key("my movies")
    assert collection_name_key("STRASSE") == collection_name_key("straße")
    assert collection_name_key("Movies") != collection_name_key("Movies 2")


def test_parse_int_rejects_unicode_digits_and_out_of_range_values():
    assert parse_int("42") == 42
    assert parse_int(" 7 ") == 7
    assert parse_int("²") is None  # superscript two: isdigit() is True but int() fails
    assert parse_int("٣") is None  # Arabic-Indic digit
    assert parse_int(str(MAX_ID + 1)) is None
    assert parse_int("0") is None
    assert parse_int("6", maximum=5) is None
    assert parse_id_list(["3", "x", "3", "²", "99999999999999999999", "5"]) == [3, 5]


def test_clean_list_dedupes_and_limits():
    assert clean_list("Space, space , #Reread,,", max_items=5, lower=True) == ["space", "reread"]
    assert len(clean_list([f"t{i}" for i in range(30)], max_items=3)) == 3


# Passwords and settings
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


# Metadata clients (simulated responses)
def _result(title, image="https://img.example/x.jpg", year=None, creator=None):
    return MetadataResult(source="google_books", external_id="x", media_type="book", title=title,
                          image_url=image, release_year=year, creator=creator)


def test_best_match_requires_a_matching_title():
    results = [_result("Something Else"), _result("Dune Messiah", image="https://img.example/messiah.jpg"),
               _result("Dune", image="https://img.example/dune.jpg", creator="Frank Herbert")]
    assert metadata._best_match(results, "Dune", "Frank Herbert", 1965).image_url == "https://img.example/dune.jpg"
    assert metadata._best_match([_result("Something Else")], "Dune", None, None) is None
    assert metadata._best_match([_result("Dune", image=None)], "Dune", None, None) is None


def test_best_match_prefers_the_right_year_and_ignores_punctuation():
    results = [_result("Dune", image="https://img.example/1984.jpg", year=1984),
               _result("Dune", image="https://img.example/2021.jpg", year=2021)]
    assert metadata._best_match(results, "Dune", None, 2021).image_url == "https://img.example/2021.jpg"
    assert metadata._best_match([_result("Humble")], "HUMBLE.", None, None) is not None


def test_find_cover_uses_search_and_caches(monkeypatch):
    calls = []

    def fake_search(media_type, query, limit=10):
        calls.append(query)
        return [_result("Project Hail Mary", image="https://img.example/phm.jpg")]

    monkeypatch.setattr(metadata, "search", fake_search)
    monkeypatch.setattr(metadata, "get_settings", lambda: type("S", (), {"auto_covers": True})())
    first = metadata.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
    second = metadata.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
    assert first == second == "https://img.example/phm.jpg"
    assert calls == ["Project Hail Mary Andy Weir"]  # second call served from the cache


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

    client = metadata.ITunesClient(get_settings(), httpx.MockTransport(respond))
    [item] = client.discover("Jazz", entity=entity, limit=1)
    assert item.title == ("Take Five" if entity == "song" else "Time Out")


def test_music_discovery_leaves_room_for_other_artists(monkeypatch):
    client = metadata.ITunesClient(get_settings())
    tracks = [MetadataResult(source="itunes", media_type="song", title=str(i), external_id=str(i),
                             creator=artist, genres=["Jazz"]) for i, artist in enumerate(["A", "A", "A", "B"])]
    monkeypatch.setattr(client, "search", lambda *args, **kwargs: tracks)
    assert [track.creator for track in client.discover("Jazz", limit=3)] == ["A", "A", "B"]


# Recommendation scoring
def test_music_recommendations_exclude_remasters_of_saved_titles():
    library = [content_item("Abbey Road", media_type="album", genres=["Rock"])]
    pool = [content_item(title, media_type="album", genres=["Rock"])
            for title in ("Abbey Road (Remastered)", "Abbey Road [2019 Remaster]", "Let It Be")]
    assert [rec.item.title for rec in recommend(library, pool)] == ["Let It Be"]


def test_mixed_suggestions_balance_types_and_fill_spare_slots():
    pool = [recommendations.Recommendation(content_item(str(i), kind), 10-i, [])
            for i, kind in enumerate(["song"] * 5 + ["movie", "book"])]
    assert recommendations.select_matches(pool, 4) == [pool[0], pool[1], pool[5], pool[6]]
    assert recommendations.select_matches(pool[:6], 4) == [pool[0], pool[1], pool[2], pool[5]]
    assert recommendations.select_matches(pool[:5], 4) == pool[:4]


CANDIDATES = [
    content_item("Arrival", genres=["Science Fiction", "Drama"], creator="Denis Villeneuve", keywords=["aliens", "language"]),
    content_item("Notting Hill", genres=["Romance", "Comedy"], creator="Roger Michell"),
    content_item("The Dark Knight", genres=["Action", "Crime"], creator="Christopher Nolan"),
    content_item("Dune", media_type="book", genres=["Science Fiction"], creator="Frank Herbert", keywords=["desert"]),
]


def test_preference_weight_orders_ratings():
    assert preference_weight(1, False) < 0 < preference_weight(3, False) < preference_weight(5, False)
    assert preference_weight(5, True) > preference_weight(5, False)
    assert preference_weight(None, False) == 1.0


def test_recommends_items_matching_liked_genres_first():
    library = [
        content_item("Interstellar", genres=["Sci-Fi", "Drama"], creator="Christopher Nolan", rating=5, fav=True),
        content_item("Blade Runner 2049", genres=["Science Fiction"], creator="Denis Villeneuve", rating=4),
    ]
    results = recommend(library, CANDIDATES, limit=10)
    titles = [r.item.title for r in results]
    assert titles[0] == "Arrival"  # shares genre AND director
    assert "Notting Hill" not in titles  # no shared meaningful features
    assert results[0].match_percent == 95
    assert any("Science Fiction" in reason for reason in results[0].reasons)


def test_owned_items_are_excluded():
    library = [content_item("Arrival", genres=["Science Fiction"], rating=5)]
    titles = [r.item.title for r in recommend(library, CANDIDATES)]
    assert "Arrival" not in titles


def test_low_ratings_push_matching_candidates_down():
    library = [
        content_item("Love Actually", genres=["Romance", "Comedy"], rating=1),
        content_item("Alien", genres=["Science Fiction", "Horror"], rating=5),
    ]
    titles = [r.item.title for r in recommend(library, CANDIDATES)]
    assert "Notting Hill" not in titles
    assert "Arrival" in titles


def test_media_type_filter():
    library = [content_item("Foundation", media_type="book", genres=["Science Fiction"], rating=5)]
    results = recommend(library, CANDIDATES, media_type="book")
    assert [r.item.title for r in results] == ["Dune"]


def test_profile_requires_positive_preferences():
    library = [content_item("Bad Movie", genres=["Horror"], rating=1)]
    assert recommend(library, CANDIDATES) == []
    assert build_profile(library)["genre:horror"] < 0


def test_starter_picks_for_cold_start():
    pool = [content_item("A", starter=True), content_item("B"), content_item("C", media_type="book", starter=True)]
    assert [r.item.title for r in starter_picks(pool)] == ["A", "C"]
    assert [r.item.title for r in starter_picks(pool, media_type="book")] == ["C"]
