"""Performance guards: how many SQL statements each page needs, caching, background
loading of online suggestions, static file caching and the request profiler.

Against a hosted database every statement is a network round trip (about a quarter
of a second to a distant region), so the statement counts below are what keeps
pages fast. A failure here usually means a new N+1 query pattern.
"""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy import event

from app.core.profiling import ProfilingMiddleware
from app.database import engine
from app.main import app
from app.schemas.metadata import MetadataResult
from app.services import metadata_service, recommendation_service
from tests.conftest import extract_csrf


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


def _create_item(client, title, media_type="movie", **fields):
    token = extract_csrf(client.get("/items/new").text)
    data = {"csrf_token": token, "media_type": media_type, "title": title, "status": "completed",
            "genres": "Science Fiction, Drama", "tags": "space, rewatch", "rating": "5"}
    data.update(fields)
    response = client.post("/items/new", data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def _create_collection(client, name):
    token = extract_csrf(client.get("/collections").text)
    response = client.post("/collections", data={"csrf_token": token, "name": name}, follow_redirects=False)
    return int(response.headers["location"].rsplit("/", 1)[1])


def _add(client, collection_id, item_ids):
    token = extract_csrf(client.get(f"/collections/{collection_id}").text)
    client.post(f"/collections/{collection_id}/items",
                data={"csrf_token": token, "item_ids": [str(i) for i in item_ids]})


def _library(client, size=12):
    ids = [_create_item(client, f"Film {n}") for n in range(size)]
    collection_id = _create_collection(client, "Favourites")
    _add(client, collection_id, ids)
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
    more = [_create_item(logged_in, f"Film {n}") for n in range(12, 24)]
    _add(logged_in, collection_id, more)
    for url in ("/dashboard", "/items", f"/collections/{collection_id}", f"/collections/{collection_id}/export.pdf"):
        assert _queries_for(logged_in, url) == used[url], url


def test_discover_ranks_from_the_cache_until_the_library_changes(logged_in):
    _create_item(logged_in, "Arrival")
    _create_item(logged_in, "Contact")
    recommendation_service.reset_caches()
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
    _create_item(logged_in, title.replace("&#39;", "'").replace("&amp;", "&"), media_type=media_type)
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
        _create_item(logged_in, "Arrival")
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
    monkeypatch.setattr(metadata_service, "discover", _fake_discover(calls))
    _create_item(logged_in, "Arrival")

    page = logged_in.get("/recommendations?online=1")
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
    _create_item(logged_in, "Arrival")
    page = logged_in.get("/recommendations?online=1&wait=1").text
    assert calls
    assert "Online Science Fiction pick" in page
    assert "data-fragment-src" not in page


def test_online_providers_are_queried_in_parallel(monkeypatch):
    import threading
    import time

    from app.services.recommendation_engine import ContentItem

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

    monkeypatch.setattr(metadata_service, "discover", slow_discover)
    library = [
        ContentItem(media_type=t, title=f"{t} {g}", genres=[g], rating=5)
        for t in ("book", "song", "album") for g in ("Rock", "Jazz")
    ]
    started = time.perf_counter()
    recommendation_service.online_content(library)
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
