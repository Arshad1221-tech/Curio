from __future__ import annotations

import dataclasses

import httpx
import pytest

from app.clients import itunes
from app.clients.base import MetadataClientError
from app.clients.tmdb import TMDBClient
from app.core.config import get_settings
from app.schemas.metadata import MetadataResult
from app.services import cover_service, metadata_service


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

    monkeypatch.setattr(metadata_service, "search", fake_search)
    monkeypatch.setattr(cover_service, "get_settings", lambda: type("S", (), {"auto_covers": True})())
    first = cover_service.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
    second = cover_service.find_cover("book", "Project Hail Mary", "Andy Weir", 2021)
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

    client = itunes.ITunesClient(get_settings(), httpx.MockTransport(respond))
    [item] = client.discover("Jazz", entity=entity, limit=1)
    assert item.title == ("Take Five" if entity == "song" else "Time Out")


def test_music_discovery_leaves_room_for_other_artists(monkeypatch):
    client = itunes.ITunesClient(get_settings())
    tracks = [MetadataResult(source="itunes", media_type="song", title=str(i), external_id=str(i),
                             creator=artist, genres=["Jazz"]) for i, artist in enumerate(["A", "A", "A", "B"])]
    monkeypatch.setattr(client, "search", lambda *args, **kwargs: tracks)
    assert [track.creator for track in client.discover("Jazz", limit=3)] == ["A", "A", "B"]
