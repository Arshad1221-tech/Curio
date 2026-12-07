"""The PDF export: privacy of shared copies, awkward content, the bundled heading font and cover thumbnails."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO

import httpx
import pytest
from PIL import Image
from reportlab import rl_config

from app.config import get_settings
from app.models import Item, Tag
from app.services import pdf_covers, pdf_export


def _item(index: int, **fields) -> Item:
    values = {
        "id": index, "user_id": 1, "title": f"Item {index}", "media_type": "book", "creator": "Someone",
        "release_year": 2001, "rating": 4, "is_favourite": False, "status": "wishlist",
        "genres": "Genrewhale", "notes": None,
    }
    tags = fields.pop("tags", [])
    values.update(fields)
    item = Item(**values)
    item.tags = [Tag(name=name, user_id=1) for name in tags]
    return item


@pytest.fixture
def readable_pdfs(monkeypatch):
    """Uncompressed output, so text drawn in the built-in fonts can be searched in the bytes."""
    monkeypatch.setattr(rl_config, "pageCompression", 0)


def test_shared_pdf_leaves_out_notes_tags_and_statuses(readable_pdfs):
    items = [_item(1, notes="Zebranote private thought", tags=["tagzebra"], status="wishlist")]
    own = pdf_export.build_items_pdf(title="Mine", owner_name="Owner", items=items)
    shared = pdf_export.build_items_pdf(title="Mine", owner_name="Owner", items=items, include_private=False)

    assert b"Zebranote" in own and b"tagzebra" in own and b"(Wishlist)" in own
    assert b"Zebranote" not in shared
    assert b"tagzebra" not in shared
    assert b"(Wishlist)" not in shared
    assert b"Genrewhale" in shared  # genres are public, as on the shared page


@pytest.mark.parametrize("include_private", [True, False])
def test_awkward_content_still_renders(include_private):
    items = [
        _item(1, title="A" * 60 + " title with an unbroken run of letters " * 3, media_type="movie"),
        _item(2, title="Dvořák: “From the New World”", creator="Antonín Dvořák", media_type="album"),
        _item(3, title="Война и мир 千と千尋", creator=None, release_year=None, rating=None, media_type="song"),
        _item(4, title="<b>not markup</b> & <script>", notes="<i>still not markup</i> & more\nline two",
              tags=[f"tag-{n}-with-a-long-name" for n in range(20)], media_type="tv", is_favourite=True),
        _item(5, notes="Long note. " * 500, media_type="other", status="completed"),
    ]
    pdf = pdf_export.build_items_pdf(
        title="A collection name long enough to wrap over several lines of the opening band, " * 2,
        description="A long description. " * 50,
        owner_name="A very long owner name that will not fit on the eyebrow line of the band at all",
        items=items,
        include_private=include_private,
    )
    assert pdf.startswith(b"%PDF")


def test_empty_export_and_library_accent():
    empty = pdf_export.build_items_pdf(title="Nothing", owner_name="Owner", items=[], empty_message="Empty here.")
    library = pdf_export.build_items_pdf(title="Owner's library", owner_name="Owner", items=[_item(1)],
                                         kind="Library", accent="library")
    assert empty.startswith(b"%PDF") and library.startswith(b"%PDF")


def test_headings_use_the_bundled_fraunces_font():
    assert pdf_export.DISPLAY == "Fraunces-SemiBold"
    assert pdf_export.DISPLAY_ITALIC == "Fraunces-SemiBoldItalic"
    assert (pdf_export.FONT_DIR / "OFL.txt").exists()  # the licence travels with the font files


# --- Cover thumbnails (downloads are faked: tests never touch the network) ----------------------------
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
    """Turn cover downloads on, with a fake HTTP transport; returns a function that installs a handler."""
    settings = replace(get_settings(), pdf_covers=True)
    monkeypatch.setattr(pdf_covers, "get_settings", lambda: settings)
    pdf_covers.clear_cache()
    calls: list[str] = []

    def install(handler):
        def recording(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return handler(request)

        monkeypatch.setattr(pdf_covers, "_client", httpx.Client(transport=httpx.MockTransport(recording)))
        return calls

    yield install
    pdf_covers.clear_cache()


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
    assert pdf_covers.is_allowed(url) is allowed


def test_pdf_includes_cover_thumbnails_and_caches_them(covers_on):
    calls = covers_on(_image_response)
    items = [
        _item(1, image_url=TMDB, media_type="movie"),
        _item(2, image_url=TMDB, media_type="movie"),  # same cover: downloaded once
        _item(3, image_url=ITUNES, media_type="song"),
        _item(4, image_url="https://example.com/cover.jpg"),  # not a provider host: drawn tile
    ]
    with_covers = pdf_export.build_items_pdf(title="Covers", owner_name="Owner", items=items)
    assert sorted(calls) == sorted([TMDB, ITUNES])
    without = pdf_export.build_items_pdf(title="Covers", owner_name="Owner", items=[_item(9)])
    assert with_covers.count(b"/Subtype /Image") > without.count(b"/Subtype /Image")

    pdf_export.build_items_pdf(title="Again", owner_name="Owner", items=items)
    assert len(calls) == 2  # the second export uses the cache

    thumbs = pdf_covers.fetch_covers([(TMDB, False), (ITUNES, True)])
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
    found = pdf_covers.fetch_covers([(TMDB, False), (library, False)])
    assert (TMDB, False) not in found
    assert (library, False) in found  # Open Library's own redirects are followed
    assert not any("169.254" in url for url in calls)


@pytest.mark.parametrize("response", [
    httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html></html>"),
    httpx.Response(404, headers={"content-type": "image/png"}),
    httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"not really an image"),
    httpx.Response(200, headers={"content-type": "image/png", "content-length": str(pdf_covers.MAX_BYTES + 1)},
                   content=b"x"),
])
def test_unusable_covers_fall_back_to_drawn_tiles(covers_on, response):
    covers_on(lambda request: response)
    assert pdf_covers.fetch_covers([(TMDB, False)]) == {}
    pdf = pdf_export.build_items_pdf(title="Fallback", owner_name="Owner", items=[_item(1, image_url=TMDB)])
    assert pdf.startswith(b"%PDF")


def test_cover_downloads_can_be_switched_off(monkeypatch):
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no cover should be downloaded")

    monkeypatch.setattr(pdf_covers, "_client", httpx.Client(transport=httpx.MockTransport(fail)))
    assert get_settings().pdf_covers is False  # CURIO_PDF_COVERS=false in the test environment
    pdf = pdf_export.build_items_pdf(title="Offline", owner_name="Owner", items=[_item(1, image_url=TMDB)])
    assert pdf.startswith(b"%PDF")
