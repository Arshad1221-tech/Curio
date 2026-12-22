"""Integration tests: database, migrations, API routes and simulated external services."""

from __future__ import annotations

import re
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from io import BytesIO

import httpx
import pytest
from PIL import Image
from sqlalchemy import create_engine, event, func, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from app import auth, collections, metadata, pdf, recommendations
from app.config import get_settings
from app.database import engine, SessionLocal, upgrade_schema
from app.models import Base, Collection, collection_items, collection_name_key, Item
from app.recommendations import recommend
from app.schemas import CollectionIn, MetadataResult
from app.utils import ExternalServiceError
from conftest import (
    add_members,
    collection_id_from,
    collection_names,
    content_item,
    create_item,
    create_rated_item,
    extract_csrf,
    membership_count,
    pdf_item,
    post_book,
    post_collection,
    register_user,
)


# Database
def test_database_index_rejects_duplicates_even_without_the_service(logged_in):
    with SessionLocal() as db:
        user = auth.get_user_by_username(db, "alice")
        db.add(Collection(user_id=user.id, name="Movies"))
        db.commit()
        db.add(Collection(user_id=user.id, name="MOVIES"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_database_rejects_a_duplicate_membership_row(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    add_members(logged_in, collection_id, item_id)
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(insert(collection_items).values(collection_id=collection_id, item_id=item_id))
        db.commit()


def test_read_pages_use_autocommit_and_writes_use_transactions(logged_in):
    isolation: list[str | None] = []

    def record(conn, *_args):
        isolation.append(conn.get_execution_options().get("isolation_level"))

    event.listen(engine, "before_cursor_execute", record)
    try:
        logged_in.get("/items")
        reads = list(isolation)
        isolation.clear()
        create_rated_item(logged_in, "Arrival")
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert reads and set(reads) == {"AUTOCOMMIT"}
    assert None in isolation  # the POST ran in an ordinary transaction


# Migrations
def _old_database(path, *, membership_primary_key: bool = True):
    """A SQLite database with the schema of the previous release."""
    engine = create_engine(f"sqlite:///{path.as_posix()}", poolclass=NullPool)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for index in ("uq_collections_user_name_key", "ix_collection_items_item_id", "ix_item_tags_tag_id",
                      "ix_items_user_created"):
            conn.exec_driver_sql(f"DROP INDEX {index}")
        conn.exec_driver_sql("ALTER TABLE collections DROP COLUMN name_key")
        if not membership_primary_key:
            conn.exec_driver_sql("DROP TABLE collection_items")
            conn.exec_driver_sql(
                "CREATE TABLE collection_items (collection_id INTEGER NOT NULL, item_id INTEGER NOT NULL, "
                "added_at DATETIME NOT NULL)"
            )
        conn.exec_driver_sql(
            "INSERT INTO users (id, username, email, password_hash, created_at, updated_at) VALUES "
            "(1, 'alice', 'alice@example.com', 'x', '2026-01-01', '2026-01-01'), "
            "(2, 'bob', 'bob@example.com', 'x', '2026-01-01', '2026-01-01')"
        )
    return engine


def _add_collection(engine, collection_id, user_id, name, created):
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO collections (id, user_id, name, created_at, updated_at) VALUES (:i, :u, :n, :c, :c)"),
            {"i": collection_id, "u": user_id, "n": name, "c": created.isoformat(" ")},
        )


def _collections(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT id, user_id, name, name_key FROM collections ORDER BY id")).all()


def test_upgrade_adds_name_keys_and_renames_case_duplicates(tmp_path):
    engine = _old_database(tmp_path / "old.db")
    start = datetime(2026, 1, 1)
    # Allowed by the old rule (names had to differ only in exact spelling).
    for collection_id, user_id, name in [
        (1, 1, "Movies"), (2, 1, "movies"), (3, 1, "MOVIES "), (4, 1, "Movies (2)"),
        (5, 1, "Books"), (6, 2, "movies"),
    ]:
        _add_collection(engine, collection_id, user_id, name, start + timedelta(days=collection_id))

    changes = upgrade_schema(engine)

    rows = _collections(engine)
    assert [r.name for r in rows] == ["Movies", "movies (3)", "MOVIES (4)", "Movies (2)", "Books", "movies"]
    assert all(r.name_key == collection_name_key(r.name) for r in rows)
    alice_keys = [r.name_key for r in rows if r.user_id == 1]
    assert len(alice_keys) == len(set(alice_keys))  # unique per user...
    assert rows[-1].name == "movies"  # ...while another user keeps the same name
    assert "added column collections.name_key" in changes
    assert any("renamed duplicate collection #2" in change for change in changes)
    assert "created unique index uq_collections_user_name_key" in changes

    # From now on the database itself refuses a case-variant duplicate.
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO collections (user_id, name, name_key, created_at, updated_at) "
            "VALUES (1, 'BOOKS', 'books', '2026-02-01', '2026-02-01')"
        ))


def test_upgrade_is_idempotent_and_creates_lookup_indexes(tmp_path):
    engine = _old_database(tmp_path / "old.db")
    _add_collection(engine, 1, 1, "Movies", datetime(2026, 1, 1))
    first = upgrade_schema(engine)
    assert {"created index ix_collection_items_item_id", "created index ix_item_tags_tag_id",
            "created index ix_items_user_created"} <= set(first)
    assert upgrade_schema(engine) == []  # nothing left to do
    indexes = {ix["name"] for ix in inspect(engine).get_indexes("collections")}
    assert "uq_collections_user_name_key" in indexes


def test_new_databases_need_no_upgrade(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'new.db').as_posix()}", poolclass=NullPool)
    Base.metadata.create_all(engine)
    assert upgrade_schema(engine) == []


def test_upgrade_removes_duplicate_memberships_when_the_table_allowed_them(tmp_path):
    engine = _old_database(tmp_path / "old.db", membership_primary_key=False)
    _add_collection(engine, 1, 1, "Movies", datetime(2026, 1, 1))
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO items (id, user_id, media_type, title, genres, keywords, external_source, is_favourite, "
            "status, created_at, updated_at) VALUES "
            "(1, 1, 'movie', 'Interstellar', '', '', 'manual', 0, 'completed', '2026-01-01', '2026-01-01'), "
            "(2, 1, 'movie', 'Inception', '', '', 'manual', 0, 'completed', '2026-01-01', '2026-01-01')"
        )
        conn.exec_driver_sql(
            "INSERT INTO collection_items (collection_id, item_id, added_at) VALUES "
            "(1, 1, '2026-01-01'), (1, 1, '2026-01-02'), (1, 1, '2026-01-03'), (1, 2, '2026-01-01')"
        )

    changes = upgrade_schema(engine)

    assert "removed 2 duplicate collection membership(s)" in changes
    with engine.connect() as conn:
        pairs = conn.execute(text("SELECT collection_id, item_id FROM collection_items ORDER BY item_id")).all()
    assert [tuple(p) for p in pairs] == [(1, 1), (1, 2)]
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO collection_items (collection_id, item_id, added_at) VALUES (1, 2, '2026-02-01')")


# Request validation
@pytest.mark.parametrize(
    "path",
    [
        "/items/99999999999999999999",
        "/collections/99999999999999999999",
        "/items/abc",
        "/items?rating=%C2%B2",
        "/items?page=%C2%B2",
        "/items/new?collection=%C2%B2",
        "/items/new?collection=99999999999999999999",
    ],
)
def test_malformed_numbers_never_cause_server_errors(logged_in, path):
    response = logged_in.get(path)
    assert response.status_code in (200, 404), (path, response.status_code)


def test_malformed_form_ids_are_ignored(logged_in):
    response = post_book(logged_in, collection_ids=["²", "99999999999999999999"])
    assert response.status_code == 303
    token = extract_csrf(logged_in.get("/collections").text)
    created = logged_in.post("/collections", data={"csrf_token": token, "name": "Shelf"}, follow_redirects=False)
    collection_url = created.headers["location"]
    response = logged_in.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": ["²", "99999999999999999999"]})
    assert response.status_code == 200  # redirected back with an "info" flash, no crash


def test_api_rejects_out_of_range_ids_without_crashing(logged_in):
    assert logged_in.get("/api/items/99999999999999999999").status_code == 422


def test_genres_are_length_limited(logged_in):
    item_url = post_book(logged_in, genres="G" * 5000 + ", Fantasy").headers["location"]
    genres = logged_in.get("/api" + item_url).json()["genres"]
    assert all(len(g) <= 40 for g in genres)
    assert "Fantasy" in genres


# Collections
def test_create_rejects_duplicates_whatever_the_case_or_spacing(logged_in):
    assert post_collection(logged_in, "Movies").status_code == 303
    for duplicate in ("movies", "MOVIES", "Movies   ", "  mOvIeS "):
        response = post_collection(logged_in, duplicate)
        assert response.status_code == 400, duplicate
        assert "You already have a collection called “Movies”. Choose a different name." in response.text
    assert collection_names() == ["Movies"]


def test_create_form_knows_existing_names_for_instant_feedback(logged_in):
    post_collection(logged_in, "Movies")
    page = logged_in.get("/collections").text
    assert "data-unique-name=" in page
    assert re.search(r"data-taken-names='\[\"Movies\"\]'", page)


def test_internal_spaces_are_collapsed_too(logged_in):
    assert post_collection(logged_in, "My   Movies").status_code == 303
    assert post_collection(logged_in, "my movies").status_code == 400
    assert collection_names() == ["My Movies"]


def test_different_users_may_use_the_same_name(logged_in):
    assert post_collection(logged_in, "Movies").status_code == 303
    register_user("bob")
    with SessionLocal() as db:
        bob = auth.get_user_by_username(db, "bob")
        collections.create_collection(db, bob, CollectionIn(name="movies"))
    assert collection_names("alice") == ["Movies"]
    assert collection_names("bob") == ["movies"]


def test_rename_rejects_another_collections_name_but_allows_recasing_its_own(logged_in):
    post_collection(logged_in, "Movies")
    books_id = collection_id_from(post_collection(logged_in, "Books"))

    def rename(name):
        token = extract_csrf(logged_in.get(f"/collections/{books_id}").text)
        return logged_in.post(f"/collections/{books_id}/edit", data={"csrf_token": token, "name": name},
                              follow_redirects=False)

    response = rename(" movies ")
    assert response.status_code == 400
    assert "You already have a collection called “Movies”" in response.text
    assert rename("BOOKS").status_code == 303  # its own name in different case is fine
    assert collection_names() == ["BOOKS", "Movies"]


def test_repeated_create_requests_make_one_collection(logged_in):
    statuses = [post_collection(logged_in, "Weekend watchlist").status_code for _ in range(5)]
    assert statuses == [303, 400, 400, 400, 400]
    assert collection_names() == ["Weekend watchlist"]


def test_adding_an_item_twice_keeps_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))

    first = add_members(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in first.text
    second = add_members(logged_in, collection_id, item_id)
    assert "“Interstellar” is already in Favourite Movies." in second.text
    assert membership_count(collection_id, item_id) == 1
    assert re.search(r'data-count-up="1">1</strong> item(?!s)', logged_in.get(f"/collections/{collection_id}").text)


def test_mixed_add_reports_new_and_existing_items(logged_in):
    interstellar = create_item(logged_in, "Interstellar")
    inception = create_item(logged_in, "Inception")
    collection_id = collection_id_from(post_collection(logged_in, "Nolan"))
    add_members(logged_in, collection_id, interstellar)
    page = add_members(logged_in, collection_id, interstellar, inception).text
    assert "Added “Inception” to Nolan. 1 was already in it." in page


def test_the_same_item_can_be_in_different_collections(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    favourites = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    scifi = collection_id_from(post_collection(logged_in, "Science Fiction"))
    assert "Added" in add_members(logged_in, favourites, item_id).text
    assert "Added" in add_members(logged_in, scifi, item_id).text
    assert membership_count(favourites, item_id) == 1
    assert membership_count(scifi, item_id) == 1
    detail = logged_in.get(f"/items/{item_id}").text
    assert "Favourite Movies" in detail and "Science Fiction" in detail


def test_removing_and_adding_again_works(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    add_members(logged_in, collection_id, item_id)

    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    removed = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert "Removed “Interstellar” from this collection." in removed.text
    assert membership_count(collection_id, item_id) == 0
    assert "This collection is empty" in logged_in.get(f"/collections/{collection_id}").text

    again = add_members(logged_in, collection_id, item_id)
    assert "Added “Interstellar” to Favourite Movies." in again.text
    assert membership_count(collection_id, item_id) == 1


def test_removing_an_item_that_is_not_there_is_a_friendly_404(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/collections/{collection_id}").text)
    response = logged_in.post(f"/collections/{collection_id}/items/{item_id}/remove", data={"csrf_token": token})
    assert response.status_code == 404
    assert "That item isn't in this collection." in response.text


def test_repeated_add_requests_keep_one_membership(logged_in):
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    for _ in range(5):
        assert add_members(logged_in, collection_id, item_id, follow=False).status_code == 303
    assert membership_count(collection_id, item_id) == 1


def test_double_submitted_item_edit_with_collections_does_not_fail(logged_in):
    """Repeated edits must preserve unique memberships."""
    item_id = create_item(logged_in, "Interstellar")
    collection_id = collection_id_from(post_collection(logged_in, "Favourite Movies"))
    token = extract_csrf(logged_in.get(f"/items/{item_id}/edit").text)
    data = {"csrf_token": token, "media_type": "movie", "title": "Interstellar", "status": "completed",
            "collection_ids": [str(collection_id)]}
    barrier = threading.Barrier(3)
    statuses = []

    def save():
        barrier.wait(timeout=10)
        statuses.append(logged_in.post(f"/items/{item_id}/edit", data=data, follow_redirects=False).status_code)

    threads = [threading.Thread(target=save) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert statuses == [303, 303, 303]
    assert membership_count(collection_id, item_id) == 1


def test_collection_counts_stay_correct(logged_in):
    ids = [create_item(logged_in, title) for title in ("Interstellar", "Inception", "Tenet")]
    collection_id = collection_id_from(post_collection(logged_in, "Nolan"))
    add_members(logged_in, collection_id, *ids)
    add_members(logged_in, collection_id, *ids)  # all three again: nothing changes
    listing = logged_in.get("/collections").text
    assert "3 items" in listing
    api = logged_in.get("/api/collections").json()
    assert [(c["name"], c["item_count"]) for c in api] == [("Nolan", 3)]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Item)) == 3


def test_collection_updated_at_changes_when_membership_changes(logged_in):
    item_id = int(post_book(logged_in).headers["location"].rsplit("/", 1)[1])
    token = extract_csrf(logged_in.get("/collections").text)
    collection_url = logged_in.post(
        "/collections", data={"csrf_token": token, "name": "Classics"}, follow_redirects=False
    ).headers["location"]
    collection_id = int(collection_url.rsplit("/", 1)[1])

    with SessionLocal() as db:
        db.get(Collection, collection_id).updated_at = db.get(Collection, collection_id).updated_at.replace(year=2000)
        db.commit()
    logged_in.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": str(item_id)})
    with SessionLocal() as db:
        assert db.get(Collection, collection_id).updated_at.year != 2000


# Metadata API and Discover
def test_metadata_search_requires_tmdb_key(logged_in):
    response = logged_in.get("/api/metadata/search?type=movie&q=inception")
    assert response.status_code == 503
    assert "TMDB" in response.json()["detail"]


def test_metadata_search_uses_service(logged_in, monkeypatch):
    fake = MetadataResult(source="google_books", external_id="abc123", media_type="book", title="Dune", genres=["Fiction"])
    monkeypatch.setattr(metadata.google_books_client(), "search", lambda query, limit=10: [fake])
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
    monkeypatch.setattr(metadata, "find_cover", lambda *args, **kwargs: "https://img.example/dune.jpg")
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
        user = auth.get_user_by_username(db, "alice")
        before = [rec.item.title for rec in recommendations.popular_picks(db, user, media_type="book")]
    assert "Dune" in before

    assert post_book(logged_in, title="Dune", creator="Frank Herbert").status_code == 303
    with SessionLocal() as db:
        user = auth.get_user_by_username(db, "alice")
        after = [rec.item.title for rec in recommendations.popular_picks(db, user, media_type="book")]
    assert "Dune" not in after


def test_discover_genre_filter_matches_case_insensitively(logged_in):
    page = logged_in.get("/discover?genre=science+fiction").text
    # Shown with the catalogue's spelling, with matching suggestions underneath.
    assert "in Science Fiction" in page
    assert 'aria-current="true">Science Fiction</a>' in page

    unknown = logged_in.get("/discover?genre=Polka+Noir").text
    assert "No suggestions in “Polka Noir” right now." in unknown


# Online recommendations
def test_google_books_subject_helps_broad_labels_without_changing_genres(monkeypatch):
    def discover(media_type, genre, limit):
        assert (media_type, genre, limit) == ("book", "Fantasy", 20)
        return [
            MetadataResult(source="google_books", media_type="book", title=title, external_id=title, genres=genres)
            for title, genres in [("Exact", ["Fantasy"]), ("Broad", ["Juvenile Fiction"]),
                                  ("Missing", []), ("Unrelated", ["Cooking"])]
        ]

    monkeypatch.setattr(metadata, "discover", discover)
    library = [content_item("The Hobbit", media_type="book", genres=["Fantasy"])]
    pool, errors = recommendations.online_content(library)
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
    monkeypatch.setattr(metadata, "discover", _fake_discover(calls))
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
    monkeypatch.setattr(metadata, "discover", _fake_discover(calls))
    create_rated_item(logged_in, "Arrival")
    page = logged_in.get("/recommendations?wait=1").text
    assert calls
    assert "Online Science Fiction pick" in page
    assert "data-fragment-src" not in page


def test_online_matches_take_priority_and_are_shared_across_pages(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(metadata, "discover", _fake_discover(calls))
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

    monkeypatch.setattr(metadata, "discover", discover)
    create_rated_item(logged_in, "Arrival", genres="Science Fiction")
    data = logged_in.get("/api/recommendations?type=movie").json()
    assert not data["online_used"]
    assert bool(data["online_errors"]) == (outcome == "unreachable")
    assert {row["origin"] for row in data["recommendations"]} == {"catalogue"}
    assert all(row["title"] != "Arrival" for row in data["recommendations"])


def test_local_only_and_empty_library_skip_online_search(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(metadata, "discover", _fake_discover(calls))
    assert logged_in.get("/api/recommendations").json()["cold_start"]
    create_rated_item(logged_in, "Arrival")
    assert "data-fragment-src" not in logged_in.get("/recommendations?online=0").text
    assert not logged_in.get("/api/recommendations?online=0").json()["online_used"]
    assert calls == []


# PDF exports
@pytest.mark.parametrize("include_private", [True, False])
def test_awkward_content_still_renders(include_private):
    items = [
        pdf_item(1, title="A" * 60 + " title with an unbroken run of letters " * 3, media_type="movie"),
        pdf_item(2, title="Dvořák: “From the New World”", creator="Antonín Dvořák", media_type="album"),
        pdf_item(3, title="Война и мир 千と千尋", creator=None, release_year=None, rating=None, media_type="song"),
        pdf_item(4, title="<b>not markup</b> & <script>", notes="<i>still not markup</i> & more\nline two",
              tags=[f"tag-{n}-with-a-long-name" for n in range(20)], media_type="tv", is_favourite=True),
        pdf_item(5, notes="Long note. " * 500, media_type="other", status="completed"),
    ]
    document = pdf.build_items_pdf(
        title="A collection name long enough to wrap over several lines of the opening band, " * 2,
        description="A long description. " * 50,
        owner_name="A very long owner name that will not fit on the eyebrow line of the band at all",
        items=items,
        include_private=include_private,
    )
    assert document.startswith(b"%PDF")


def test_empty_export_and_library_accent():
    empty = pdf.build_items_pdf(title="Nothing", owner_name="Owner", items=[], empty_message="Empty here.")
    library = pdf.build_items_pdf(title="Owner's library", owner_name="Owner", items=[pdf_item(1)],
                                         kind="Library", accent="library")
    assert empty.startswith(b"%PDF") and library.startswith(b"%PDF")


def test_headings_use_the_bundled_fraunces_font():
    assert pdf.DISPLAY == "Fraunces-SemiBold"
    assert pdf.DISPLAY_ITALIC == "Fraunces-SemiBoldItalic"
    licence = (pdf.FONT_DIR / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL Open Font License, Version 1.1" in licence


TMDB = "https://image.tmdb.org/t/p/w500/poster.jpg"


ITUNES = "https://is3-ssl.mzstatic.com/image/thumb/Music/v4/cover.jpg/600x600bb.jpg"


def _png(width: int = 60, height: int = 90) -> bytes:
    out = BytesIO()
    Image.new("RGB", (width, height), (200, 40, 30)).save(out, "PNG")
    return out.getvalue()


def _image_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "image/png"}, content=_png())


@pytest.fixture
def covers_on(monkeypatch):
    """Enable cover downloads through a mock transport."""
    settings = replace(get_settings(), pdf_covers=True)
    monkeypatch.setattr(pdf, "get_settings", lambda: settings)
    pdf.clear_cache()
    calls: list[str] = []

    def install(handler):
        def recording(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return handler(request)

        monkeypatch.setattr(pdf, "_client", httpx.Client(transport=httpx.MockTransport(recording)))
        return calls

    yield install
    pdf.clear_cache()


@pytest.mark.parametrize(("url", "allowed"), [
    (TMDB, True),
    (ITUNES, True),
    ("https://books.google.com/books/content?id=x&printsec=frontcover&img=1", True),
    ("https://covers.openlibrary.org/b/id/1-L.jpg", True),
    ("https://ia800505.us.archive.org/view_archive.php?file=1-L.jpg", True),
    ("http://image.tmdb.org/t/p/w500/poster.jpg", False),  # not https
    ("https://example.com/cover.jpg", False),
    ("https://169.254.169.254/latest/meta-data/", False),
    ("https://localhost/cover.jpg", False),
    ("https://image.tmdb.org.attacker.example/x.jpg", False),
    ("https://evilmzstatic.com/x.jpg", False),
    ("https://user:pass@image.tmdb.org/x.jpg", False),
    ("https://image.tmdb.org:8443/x.jpg", False),
    ("not a url", False),
    (None, False),
])
def test_covers_are_only_downloaded_from_provider_image_hosts(url, allowed):
    assert pdf.is_allowed(url) is allowed


def test_pdf_includes_cover_thumbnails_and_caches_them(covers_on):
    calls = covers_on(_image_response)
    items = [
        pdf_item(1, image_url=TMDB, media_type="movie"),
        pdf_item(2, image_url=TMDB, media_type="movie"),  # same cover: downloaded once
        pdf_item(3, image_url=ITUNES, media_type="song"),
        pdf_item(4, image_url="https://example.com/cover.jpg"),  # not a provider host: drawn tile
    ]
    with_covers = pdf.build_items_pdf(title="Covers", owner_name="Owner", items=items)
    assert sorted(calls) == sorted([TMDB, ITUNES])
    without = pdf.build_items_pdf(title="Covers", owner_name="Owner", items=[pdf_item(9)])
    assert with_covers.count(b"/Subtype /Image") > without.count(b"/Subtype /Image")

    pdf.build_items_pdf(title="Again", owner_name="Owner", items=items)
    assert len(calls) == 2  # the second export uses the cache

    thumbs = pdf.fetch_covers([(TMDB, False), (ITUNES, True)])
    assert Image.open(BytesIO(thumbs[(TMDB, False)])).size == (240, 360)  # 2:3, like the web's covers
    assert Image.open(BytesIO(thumbs[(ITUNES, True)])).size == (240, 240)  # square for music


def test_redirects_are_only_followed_to_provider_hosts(covers_on):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "image.tmdb.org":
            return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data/"})
        if request.url.host == "covers.openlibrary.org":
            return httpx.Response(302, headers={"location": "https://archive.org/download/covers/1-L.jpg"})
        if request.url.host == "archive.org":
            return httpx.Response(302, headers={"location": "https://ia800505.us.archive.org/view?file=1-L.jpg"})
        return _image_response(request)

    calls = covers_on(handler)
    library = "https://covers.openlibrary.org/b/id/1-L.jpg"
    found = pdf.fetch_covers([(TMDB, False), (library, False)])
    assert (TMDB, False) not in found
    assert (library, False) in found  # Open Library's own redirects are followed
    assert not any("169.254" in url for url in calls)


@pytest.mark.parametrize("response", [
    httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html></html>"),
    httpx.Response(404, headers={"content-type": "image/png"}),
    httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"not really an image"),
    httpx.Response(200, headers={"content-type": "image/png", "content-length": str(pdf.MAX_BYTES + 1)},
                   content=b"x"),
])
def test_unusable_covers_fall_back_to_drawn_tiles(covers_on, response):
    covers_on(lambda request: response)
    assert pdf.fetch_covers([(TMDB, False)]) == {}
    document = pdf.build_items_pdf(title="Fallback", owner_name="Owner", items=[pdf_item(1, image_url=TMDB)])
    assert document.startswith(b"%PDF")


def test_cover_downloads_can_be_switched_off(monkeypatch):
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no cover should be downloaded")

    monkeypatch.setattr(pdf, "_client", httpx.Client(transport=httpx.MockTransport(fail)))
    assert get_settings().pdf_covers is False  # CURIO_PDF_COVERS=false in the test environment
    document = pdf.build_items_pdf(title="Offline", owner_name="Owner", items=[pdf_item(1, image_url=TMDB)])
    assert document.startswith(b"%PDF")
