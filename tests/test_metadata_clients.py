"""Metadata HTTP client resilience: dropped connections are retried (no real API calls)."""

import dataclasses

import httpx
import pytest

from app.clients.base import MetadataClientError
from app.clients.tmdb import TMDBClient
from app.config import get_settings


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
