"""Non-functional tests: performance, concurrency, privacy and caching."""

from __future__ import annotations

import logging
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient
from reportlab import rl_config
from sqlalchemy import event

from app import auth, collections, metadata, pdf, recommendations
from app.config import get_settings
from app.database import engine, SessionLocal
from app.main import app, ProfilingMiddleware
from app.metadata import MetadataClientError, TMDBClient
from app.recommendations import ContentItem, recommend
from app.schemas import CollectionIn
from app.utils import ConflictError
from conftest import (
    add_members,
    collection_id_from,
    collection_names,
    content_item,
    create_item,
    create_rated_item,
    create_shelf,
    extract_csrf,
    membership_count,
    pdf_item,
    post_collection,
    register_user,
)


# Performance and caching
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

    monkeypatch.setattr(metadata, "discover", slow_discover)
    library = [
        ContentItem(media_type=t, title=f"{t} {g}", genres=[g], rating=5)
        for t in ("book", "song", "album") for g in ("Rock", "Jazz")
    ]
    started = time.perf_counter()
    recommendations.online_content(library)
    assert running["most"] > 1
    assert time.perf_counter() - started < 0.2 * 6


def test_static_files_are_fingerprinted_cached_and_compressed(client):
    page = client.get("/login").text
    assets = re.findall(r'(?:href|src)="(/static/[\w-]+\.(?:css|js)\?v=[0-9a-f]{12})"', page)
    assert any("/main.js?" in url for url in assets)
    css_url = next(url for url in assets if "/style.css?" in url)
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


# Concurrency
def test_simultaneous_creates_make_one_collection(logged_in, monkeypatch):
    """Synchronise the inserts to test concurrent duplicate protection."""
    original = collections.find_by_name
    barrier = threading.Barrier(4)

    def check_then_wait(*args, **kwargs):
        found = original(*args, **kwargs)
        barrier.wait(timeout=10)
        return found

    monkeypatch.setattr(collections, "find_by_name", check_then_wait)
    outcomes: list[str] = []

    def create(name):
        with SessionLocal() as db:
            user = auth.get_user_by_username(db, "alice")
            try:
                collections.create_collection(db, user, CollectionIn(name=name))
                outcomes.append("created")
            except ConflictError as exc:
                assert "already have a collection" in exc.message
                outcomes.append("duplicate")

    threads = [threading.Thread(target=create, args=(name,)) for name in ("Movies", "movies", "MOVIES ", " Movies")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["created", "duplicate", "duplicate", "duplicate"]
    assert len(collection_names()) == 1


def test_simultaneous_adds_keep_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    barrier = threading.Barrier(6)
    results = []
    errors = []

    def add():
        try:
            with SessionLocal() as db:
                user = auth.get_user_by_username(db, "alice")
                barrier.wait(timeout=10)
                results.append(collections.add_items(db, user, collection_id, [item_id]))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=add) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors, errors
    assert sorted(len(r.added) for r in results) == [0, 0, 0, 0, 0, 1]
    assert sum(len(r.already) for r in results) == 5
    assert membership_count(collection_id, item_id) == 1


def test_simultaneous_http_submissions_keep_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    barrier = threading.Barrier(5)
    statuses = []

    def submit():
        barrier.wait(timeout=10)
        response = logged_in.post(f"/collections/{collection_id}/items",
                                  data={"csrf_token": token, "item_ids": [str(item_id)]}, follow_redirects=False)
        statuses.append(response.status_code)

    threads = [threading.Thread(target=submit) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert statuses == [303] * 5  # no server errors
    assert membership_count(collection_id, item_id) == 1


# Privacy
def test_provider_credentials_stay_out_of_logs(caplog):
    settings = replace(get_settings(), google_books_api_key="books-test-key",
                       tmdb_api_key="movie-test-key", tmdb_read_access_token="")

    def respond(request):
        if request.url.host == "www.googleapis.com":
            assert request.headers["X-Goog-Api-Key"] == "books-test-key"
            assert "key" not in request.url.params
            return httpx.Response(200, json={"items": []})
        raise httpx.HTTPError(f"Rejected {request.url}")

    transport = httpx.MockTransport(respond)
    with caplog.at_level(logging.INFO):
        metadata.GoogleBooksClient(settings, transport).discover("Fantasy")
        with pytest.raises(MetadataClientError):
            TMDBClient(settings, transport).genre_map("movie")
    assert "books-test-key" not in caplog.text
    assert "movie-test-key" not in caplog.text


@pytest.fixture
def readable_pdfs(monkeypatch):
    """Disable PDF compression for text assertions."""
    monkeypatch.setattr(rl_config, "pageCompression", 0)


def test_shared_pdf_leaves_out_notes_tags_and_statuses(readable_pdfs):
    items = [pdf_item(1, notes="Zebranote private thought", tags=["tagzebra"], status="wishlist")]
    own = pdf.build_items_pdf(title="Mine", owner_name="Owner", items=items)
    shared = pdf.build_items_pdf(title="Mine", owner_name="Owner", items=items, include_private=False)

    assert b"Zebranote" in own and b"tagzebra" in own and b"(Wishlist)" in own
    assert b"Zebranote" not in shared
    assert b"tagzebra" not in shared
    assert b"(Wishlist)" not in shared
    assert b"Genrewhale" in shared  # genres are public, as on the shared page


def test_shared_items_do_not_expose_private_preferences_to_recommendations(logged_in):
    item_id = create_rated_item(logged_in, "Arrival", tags="private-label", is_favourite="1")
    collection_id = create_shelf(logged_in, "Films")
    add_members(logged_in, collection_id, item_id)
    register_user("bob")
    with SessionLocal() as db:
        owner = auth.get_user_by_username(db, "alice")
        viewer = auth.get_user_by_username(db, "bob")
        collections.enable_sharing(db, owner, collection_id)
        [personal] = recommendations.query_library(db, owner)
        [shared] = recommendations.community_content(db, viewer)
        assert personal.tags == ["private-label"] and personal.is_favourite and personal.rating == 5
        assert shared.tags == [] and not shared.is_favourite and shared.rating is None
        assert not recommend([content_item("Other", tags=["private-label"])], [shared])
        assert recommend([content_item("Other", genres=["Drama"])], [shared])
