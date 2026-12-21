from __future__ import annotations

import httpx
import logging
import pytest
from dataclasses import replace

from reportlab import rl_config

from app.clients import google_books
from app.clients.base import MetadataClientError
from app.clients.tmdb import TMDBClient
from app.core.config import get_settings
from app.database import SessionLocal
from app.recommendations import service as recommendations
from app.recommendations.engine import recommend
from app.services import pdf_export, sharing_service, user_service
from tests.helpers import add_members, content_item, create_rated_item, create_shelf, pdf_item, register_user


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
        google_books.GoogleBooksClient(settings, transport).discover("Fantasy")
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
    own = pdf_export.build_items_pdf(title="Mine", owner_name="Owner", items=items)
    shared = pdf_export.build_items_pdf(title="Mine", owner_name="Owner", items=items, include_private=False)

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
        owner = user_service.get_user_by_username(db, "alice")
        viewer = user_service.get_user_by_username(db, "bob")
        sharing_service.enable_sharing(db, owner, collection_id)
        [personal] = recommendations.library_content(db, owner)
        [shared] = recommendations.community_content(db, viewer)
        assert personal.tags == ["private-label"] and personal.is_favourite and personal.rating == 5
        assert shared.tags == [] and not shared.is_favourite and shared.rating is None
        assert not recommend([content_item("Other", tags=["private-label"])], [shared])
        assert recommend([content_item("Other", genres=["Drama"])], [shared])
