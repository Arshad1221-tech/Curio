"""Cover thumbnails for PDF exports.

The web page shows covers straight from the providers' image servers; a PDF has to carry them, so
the server downloads them while building the export. Downloads are limited on purpose:

* only from the image hosts the metadata providers use (TMDB, iTunes, Google Books, Open Library and
  the Internet Archive it redirects to). A cover address typed into the item form could point
  anywhere, including the server's own network, and the public share link lets anyone start an
  export, so other addresses keep the drawn artwork tile instead;
* https only, redirects followed only to those same hosts, at most 6 MB per image, a few seconds per
  request and a deadline for the whole export, with several downloads at once;
* each cover is cropped to the tile's shape (2:3, or square for music, like the web's object-fit:
  cover) and shrunk to a small JPEG, then kept in memory so the next export is instant.

Set ``CURIO_PDF_COVERS=false`` to turn downloads off (exports then use drawn tiles only).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from io import BytesIO
from threading import Lock
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageOps

from app.clients.base import USER_AGENT, TTLCache
from app.config import get_settings

logger = logging.getLogger(__name__)

ALLOWED_HOSTS = frozenset({
    "image.tmdb.org",
    "books.google.com",
    "books.googleusercontent.com",
    "covers.openlibrary.org",
    "archive.org",
})
ALLOWED_HOST_SUFFIXES = (".mzstatic.com", ".us.archive.org")  # iTunes artwork; Open Library's storage

MAX_BYTES = 6 * 1024 * 1024
MAX_PIXELS = 40_000_000  # refuse absurd images before decoding them
MAX_REDIRECTS = 3
DEADLINE_SECONDS = 15.0  # for all of one export's downloads together
WORKERS = 8
THUMB_WIDTH = 240  # pixels: about 380 dpi on a card, 240 dpi on the cover band's larger tiles
PORTRAIT, SQUARE = 1.5, 1.0  # height / width

_thumbnails = TTLCache(ttl_seconds=12 * 3600, max_entries=1000)
_failures = TTLCache(ttl_seconds=10 * 60, max_entries=1000)  # don't retry a broken cover on every export
_client: httpx.Client | None = None
_client_lock = Lock()


def is_allowed(url: str | None) -> bool:
    """True for an https address on one of the providers' image hosts (no other port, no credentials)."""
    if not url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    return host in ALLOWED_HOSTS or any(host.endswith(suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def _http() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            _client = httpx.Client(
                timeout=httpx.Timeout(6.0, connect=3.0),
                headers={"User-Agent": USER_AGENT},
                follow_redirects=False,  # each hop is checked against the allowed hosts first
                limits=httpx.Limits(max_connections=WORKERS * 2, max_keepalive_connections=WORKERS),
            )
        return _client


def _download(url: str) -> bytes | None:
    for _ in range(MAX_REDIRECTS + 1):
        if not is_allowed(url):
            return None
        with _http().stream("GET", url) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            if response.status_code != 200:
                return None
            if not response.headers.get("content-type", "").lower().startswith("image/"):
                return None
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BYTES:
                return None
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    return None
            return bytes(body)
    return None


def _thumbnail(data: bytes, ratio: float) -> bytes | None:
    """Crop to the tile's shape (centred, like object-fit: cover) and save as a small JPEG."""
    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > MAX_PIXELS:
            return None
        image.draft("RGB", (THUMB_WIDTH * 2, int(THUMB_WIDTH * 2 * ratio)))  # faster JPEG decoding
        image = ImageOps.exif_transpose(image)
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            backdrop = Image.new("RGB", image.size, (238, 231, 218))  # --ivory-200 behind transparency
            backdrop.paste(image, mask=image.getchannel("A"))
            image = backdrop
        else:
            image = image.convert("RGB")
        image = ImageOps.fit(image, (THUMB_WIDTH, round(THUMB_WIDTH * ratio)), Image.Resampling.LANCZOS)
        out = BytesIO()
        image.save(out, "JPEG", quality=82, optimize=True)
        return out.getvalue()


def _fetch(key: str, url: str, ratio: float) -> None:
    try:
        data = _download(url)
        thumb = _thumbnail(data, ratio) if data else None
    except Exception as exc:  # noqa: BLE001 - a cover is optional: any failure means a drawn tile
        logger.info("PDF cover not available (%s): %s", type(exc).__name__, urlsplit(url).hostname)
        thumb = None
    if thumb:
        _thumbnails.set(key, thumb)
    else:
        _failures.set(key, True)


def fetch_covers(wanted: Iterable[tuple[str | None, bool]]) -> dict[tuple[str, bool], bytes]:
    """Thumbnails for (image address, is square) pairs, keyed the same way; missing ones are left out."""
    if not get_settings().pdf_covers:
        return {}
    found: dict[tuple[str, bool], bytes] = {}
    todo: dict[str, tuple[str, float, tuple[str, bool]]] = {}
    for url, square in wanted:
        if not is_allowed(url):
            continue
        key = f"{'square' if square else 'portrait'}|{url}"
        cached = _thumbnails.get(key)
        if cached:
            found[(url, square)] = cached
        elif not _failures.get(key):
            todo[key] = (url, SQUARE if square else PORTRAIT, (url, square))
    if todo:
        pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(todo)), thread_name_prefix="pdf-cover")
        futures = [pool.submit(_fetch, key, url, ratio) for key, (url, ratio, _) in todo.items()]
        wait(futures, timeout=DEADLINE_SECONDS)
        pool.shutdown(wait=False, cancel_futures=True)  # stragglers still fill the cache for next time
        for key, (_, _, wanted_key) in todo.items():
            thumb = _thumbnails.get(key)
            if thumb:
                found[wanted_key] = thumb
    return found


def clear_cache() -> None:
    _thumbnails.clear()
    _failures.clear()
