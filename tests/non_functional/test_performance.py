from __future__ import annotations

import logging
import re
import threading
import time
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy import event

from app.core.middleware import ProfilingMiddleware
from app.database import engine
from app.main import app
from app.recommendations import candidates, service as recommendations
from app.recommendations.features import ContentItem
from app.services import metadata_service
from tests.helpers import add_members, create_rated_item, create_shelf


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


def _library(client, size=12):
    ids = [create_rated_item(client, f"Film {n}") for n in range(size)]
    collection_id = create_shelf(client, "Favourites")
    add_members(client, collection_id, *ids)
    return ids, collection_id


def _queries_for(client, url) -> int:
    client.get(url)  # warm caches (and template compilation)
    with count_queries() as statements:
        assert client.get(url).status_code == 200
    return len(statements)


def test_page_query_counts_stay_small_and_do_not_grow_with_the_library(logged_in):
    ids, collection_id = _library(logged_in, size=12)
    budgets = {
        "/dashboard": 5,
        "/items": 3,
        "/items?q=film": 3,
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

    # The query count must stay constant as the library grows.
    more = [create_rated_item(logged_in, f"Film {n}") for n in range(12, 24)]
    add_members(logged_in, collection_id, *more)
    for url in ("/dashboard", "/items", f"/collections/{collection_id}", f"/collections/{collection_id}/export.pdf"):
        assert _queries_for(logged_in, url) == used[url], url


def test_discover_ranks_from_the_cache_until_the_library_changes(logged_in):
    create_rated_item(logged_in, "Arrival")
    create_rated_item(logged_in, "Contact")
    recommendations.reset_caches()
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
    create_rated_item(logged_in, title.replace("&#39;", "'").replace("&amp;", "&"), media_type=media_type)
    assert f'name="title" value="{title}"' not in logged_in.get("/recommendations").text


def test_online_providers_are_queried_in_parallel(monkeypatch):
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
    candidates.online_content(library)
    assert running["most"] > 1
    assert time.perf_counter() - started < 0.2 * 6


def test_static_files_are_fingerprinted_cached_and_compressed(client):
    page = client.get("/login").text
    assets = re.findall(r'(?:href|src)="(/static/(?:css|js)/[\w-]+\.(?:css|js)\?v=[0-9a-f]{12})"', page)
    assert any("/js/main.js?" in url for url in assets)
    css_url = next(url for url in assets if "/css/base.css?" in url)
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
