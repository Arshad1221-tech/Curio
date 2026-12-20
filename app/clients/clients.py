"""Metadata providers, search and safe retrieval of PDF thumbnails."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache
from io import BytesIO
from threading import Lock
from typing import Any, ClassVar, Literal, TypeVar
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageOps

from app.core.core import (
    canonical_genres,
    CurioError,
    ExternalServiceError,
    get_settings,
    ServiceNotConfiguredError,
    Settings,
    strip_html,
)
from app.schemas.schemas import MetadataResult, MetadataSourceStatus


# --- Base -------------------------------------------------------------------------------

logger = logging.getLogger("curio.clients")

USER_AGENT = "Curio/1.0 (personal collections web app)"
_YEAR_RE = re.compile(r"(\d{4})")


class MetadataClientError(Exception):
    """An external API could not be reached or returned an error."""


class MetadataNotConfiguredError(MetadataClientError):
    """The API needs credentials that are not configured."""


def parse_year(value: object) -> int | None:
    """First 4-digit year in a provider date ("2014-11-05", 1999, "c. 1937")."""
    if value is None or value == "":
        return None
    match = _YEAR_RE.search(str(value))
    if not match:
        return None
    year = int(match.group(1))
    return year if 1000 <= year <= 2100 else None


def https(url: str | None) -> str | None:
    if not url:
        return None
    return "https://" + url[7:] if url.startswith("http://") else url


class TTLCache:
    """Tiny thread-safe in-memory cache with per-entry expiry."""

    def __init__(self, ttl_seconds: int = 1800, max_entries: int = 512) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at < time.monotonic():
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            if len(self._data) >= self.max_entries:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.monotonic() + self.ttl_seconds, value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class BaseClient:
    """Base class providing a JSON GET helper with consistent error handling."""

    source: ClassVar[str] = ""
    display_name: ClassVar[str] = ""

    # Attempts for one request when the connection itself fails (reset, refused, dropped).
    # Some networks intermittently reset new TLS connections to certain hosts (seen with
    # api.themoviedb.org); a quick retry and connection reuse make lookups dependable.
    MAX_ATTEMPTS: ClassVar[int] = 3
    RETRY_DELAYS: ClassVar[tuple[float, ...]] = (0.25, 0.6)

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport  # injectable for tests
        self._cache = TTLCache()
        self._http: httpx.Client | None = None
        self._http_lock = threading.Lock()

    def _client(self) -> httpx.Client:
        """One pooled client per provider, so requests reuse open (already-secured) connections."""
        with self._http_lock:
            if self._http is None:
                transport = self._transport or httpx.HTTPTransport(retries=2)  # retries failed connects
                self._http = httpx.Client(timeout=self.settings.http_timeout, transport=transport)
            return self._http

    @property
    def enabled(self) -> bool:
        return True

    def _get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cache_key: str | None = None,
    ) -> Any:
        if cache_key:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        request_headers.update(headers or {})
        response = None
        for attempt in range(self.MAX_ATTEMPTS):
            try:
                response = self._client().get(url, params=params, headers=request_headers)
                break
            except httpx.TimeoutException as exc:
                raise MetadataClientError(f"{self.display_name} took too long to respond. Please try again.") from exc
            except httpx.TransportError as exc:
                # Connection reset/refused/dropped: safe to retry, these are GET requests.
                if attempt + 1 < self.MAX_ATTEMPTS:
                    logger.info("%s connection failed (%s), retrying", self.display_name, type(exc).__name__)
                    time.sleep(self.RETRY_DELAYS[min(attempt, len(self.RETRY_DELAYS) - 1)])
                    continue
                logger.warning("%s request failed: %s", self.display_name, type(exc).__name__)
                raise MetadataClientError(
                    f"Couldn't reach {self.display_name}. Check your internet connection and try again."
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning("%s request failed: %s", self.display_name, type(exc).__name__)
                raise MetadataClientError(f"Couldn't reach {self.display_name}. Check your internet connection.") from exc
        assert response is not None

        if response.status_code in (401, 403):
            raise MetadataNotConfiguredError(
                f"{self.display_name} rejected the API credentials. Check the keys in your .env file."
            )
        if response.status_code == 404:
            raise MetadataClientError(f"{self.display_name} couldn't find that title.")
        if response.status_code == 429:
            raise MetadataClientError(f"{self.display_name} rate limit reached. Please wait a moment and try again.")
        if response.status_code >= 400:
            logger.warning("%s returned HTTP %s", self.display_name, response.status_code)
            raise MetadataClientError(f"{self.display_name} returned an error (HTTP {response.status_code}).")

        try:
            data = response.json()
        except ValueError as exc:
            raise MetadataClientError(f"{self.display_name} returned an unexpected response.") from exc

        if cache_key:
            self._cache.set(cache_key, data)
        return data


# --- Google books -----------------------------------------------------------------------
# Google Books API client for book information and covers.
#
# Docs: https://developers.google.com/books/docs/v1/using
# An API key (GOOGLE_BOOKS_API_KEY) is optional; without one a small shared
# quota applies.

_VOLUME_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")


class GoogleBooksClient(BaseClient):
    source = "google_books"
    display_name = "Google Books"

    BASE_URL = "https://www.googleapis.com/books/v1/volumes"

    def _headers(self) -> dict[str, str]:
        key = self.settings.google_books_api_key
        return {"X-Goog-Api-Key": key} if key else {}

    def search(self, query: str, limit: int = 10) -> list[MetadataResult]:
        params = {"q": query, "maxResults": max(1, min(limit, 20)), "printType": "books"}
        data = self._get_json(self.BASE_URL, params, self._headers(), f"gb:search:{query.lower()}:{limit}")
        results = [self._to_result(raw) for raw in data.get("items", []) or []]
        return [r for r in results if r is not None]

    def details(self, volume_id: str) -> MetadataResult:
        if not _VOLUME_ID_RE.fullmatch(volume_id):
            raise ValueError("Invalid Google Books volume id")
        data = self._get_json(f"{self.BASE_URL}/{volume_id}", headers=self._headers(), cache_key=f"gb:vol:{volume_id}")
        result = self._to_result(data)
        if result is None:
            raise ValueError("Google Books returned a volume without a title")
        return result

    def discover(self, subject: str, limit: int = 10) -> list[MetadataResult]:
        """Relevant books for a subject/genre (used for online recommendations)."""
        params = {"q": f'subject:"{subject}"', "maxResults": max(1, min(limit, 20)), "printType": "books", "orderBy": "relevance"}
        data = self._get_json(self.BASE_URL, params, self._headers(), f"gb:subject:{subject.lower()}:{limit}")
        results = [self._to_result(raw) for raw in data.get("items", []) or []]
        return [r for r in results if r is not None]

    def _to_result(self, raw: dict[str, Any]) -> MetadataResult | None:
        info = raw.get("volumeInfo") or {}
        title = info.get("title")
        if not title or not raw.get("id"):
            return None
        images = info.get("imageLinks") or {}
        image = images.get("thumbnail") or images.get("smallThumbnail")
        if image:
            image = https(image.replace("&edge=curl", ""))
        description = strip_html(info.get("description"))[:2000] or None
        return MetadataResult(
            source="google_books",
            external_id=str(raw["id"]),
            media_type="book",
            title=str(title),
            creator=", ".join((info.get("authors") or [])[:3]) or None,
            release_year=parse_year(info.get("publishedDate")),
            description=description,
            genres=[str(c) for c in (info.get("categories") or [])],
            image_url=image,
            external_url=https(info.get("infoLink") or info.get("canonicalVolumeLink")),
        )


# --- Itunes -----------------------------------------------------------------------------
# iTunes Search API client for songs, albums and artwork.
#
# Docs: https://performance-partners.apple.com/search-api
# No API key is required. Apple asks clients to stay at roughly 20 calls/minute.

Entity = Literal["song", "album"]


class ITunesClient(BaseClient):
    source = "itunes"
    display_name = "iTunes"

    SEARCH_URL = "https://itunes.apple.com/search"
    LOOKUP_URL = "https://itunes.apple.com/lookup"

    def search(self, query: str, entity: Entity = "song", limit: int = 10) -> list[MetadataResult]:
        params = {
            "term": query,
            "media": "music",
            "entity": entity,
            "limit": max(1, min(limit, 100)),
            "country": self.settings.itunes_country,
        }
        data = self._get_json(self.SEARCH_URL, params=params, cache_key=f"it:{entity}:{query.lower()}:{limit}")
        results = [self._to_result(raw, entity) for raw in data.get("results", [])]
        return [r for r in results if r is not None]

    def details(self, external_id: str, entity: Entity = "song") -> MetadataResult:
        if not external_id.isdigit():
            raise ValueError("iTunes ids are numeric")
        params = {"id": external_id, "country": self.settings.itunes_country}
        data = self._get_json(self.LOOKUP_URL, params=params, cache_key=f"it:lookup:{external_id}")
        for raw in data.get("results", []):
            result = self._to_result(raw, entity)
            if result is not None:
                return result
        raise ValueError("iTunes did not return that item")

    def discover(self, genre: str, entity: Entity = "song", limit: int = 10) -> list[MetadataResult]:
        """iTunes searches by text, so verify each result against its actual genre."""
        wanted = set(canonical_genres(genre))
        results = self.search(f"{genre} music", entity=entity, limit=100)
        artists: Counter[str] = Counter()
        picks = []
        for item in results:
            if item.media_type != entity or not wanted.intersection(canonical_genres(item.genres)):
                continue
            if entity == "album" and item.title.casefold().endswith(" - single"):
                continue
            if item.creator:
                artist = item.creator.casefold()
                artists[artist] += 1
                if artists[artist] > 2:
                    continue
            picks.append(item)
        return picks[:limit]

    def _to_result(self, raw: dict[str, Any], entity: Entity) -> MetadataResult | None:
        artwork = raw.get("artworkUrl100") or raw.get("artworkUrl60")
        if artwork:
            artwork = https(artwork.replace("100x100bb", "600x600bb").replace("60x60bb", "600x600bb"))
        genre = raw.get("primaryGenreName")

        if entity == "album" or raw.get("wrapperType") == "collection":
            title = raw.get("collectionName")
            identifier = raw.get("collectionId")
            if not title or identifier is None:
                return None
            tracks = raw.get("trackCount")
            description = f"Album with {tracks} tracks." if tracks else None
            return MetadataResult(
                source="itunes",
                external_id=str(identifier),
                media_type="album",
                title=str(title),
                creator=raw.get("artistName"),
                release_year=parse_year(raw.get("releaseDate")),
                description=description,
                genres=[genre] if genre else [],
                image_url=artwork,
                external_url=https(raw.get("collectionViewUrl")),
            )

        title = raw.get("trackName")
        identifier = raw.get("trackId")
        if not title or identifier is None:
            return None
        album = raw.get("collectionName")
        return MetadataResult(
            source="itunes",
            external_id=str(identifier),
            media_type="song",
            title=str(title),
            creator=raw.get("artistName"),
            release_year=parse_year(raw.get("releaseDate")),
            description=f"From the album “{album}”." if album else None,
            genres=[genre] if genre else [],
            image_url=artwork,
            external_url=https(raw.get("trackViewUrl")),
        )


# --- Open library -----------------------------------------------------------------------
# Open Library client, used only as a fallback source of book covers.
#
# Docs: https://openlibrary.org/dev/docs/api/search and https://openlibrary.org/dev/docs/api/covers
# No API key is required. It is used when Google Books has no match or its
# keyless shared quota is exhausted.

COVER_URL = "https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"


class OpenLibraryClient(BaseClient):
    source = "open_library"
    display_name = "Open Library"

    SEARCH_URL = "https://openlibrary.org/search.json"

    def search_covers(self, title: str, author: str | None = None, limit: int = 8) -> list[MetadataResult]:
        params = {"title": title, "limit": limit, "fields": "key,title,author_name,first_publish_year,cover_i"}
        if author:
            params["author"] = author
        key = f"ol:{title.lower()}|{(author or '').lower()}|{limit}"
        data = self._get_json(self.SEARCH_URL, params=params, cache_key=key)
        results = []
        for doc in data.get("docs", []):
            if not doc.get("title") or not doc.get("cover_i"):
                continue
            results.append(
                MetadataResult(
                    source="google_books",  # results feed the same book matching logic
                    external_id=str(doc.get("key", ""))[:64] or str(doc["cover_i"]),
                    media_type="book",
                    title=str(doc["title"]),
                    creator=", ".join((doc.get("author_name") or [])[:3]) or None,
                    release_year=doc.get("first_publish_year"),
                    image_url=COVER_URL.format(cover_id=int(doc["cover_i"])),
                )
            )
        return results


# --- Tmdb -------------------------------------------------------------------------------
# TMDB (The Movie Database) client for movie and TV metadata and posters.
#
# Docs: https://developer.themoviedb.org/reference/intro/getting-started
# Requires TMDB_READ_ACCESS_TOKEN (preferred) or TMDB_API_KEY.

Kind = Literal["movie", "tv"]


class TMDBClient(BaseClient):
    source = "tmdb"
    display_name = "TMDB"

    BASE_URL = "https://api.themoviedb.org/3"
    IMAGE_BASE = "https://image.tmdb.org/t/p/w500"
    WEB_BASE = "https://www.themoviedb.org"

    @property
    def enabled(self) -> bool:
        return self.settings.tmdb_enabled

    # --- Low-level request -------------------------------------------------------
    def _request(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise MetadataNotConfiguredError(
                "Movie and TV lookup needs a TMDB API key. Add TMDB_READ_ACCESS_TOKEN or TMDB_API_KEY to your .env file."
            )
        query: dict[str, Any] = {"language": "en-US", **(params or {})}
        headers: dict[str, str] = {}
        if self.settings.tmdb_read_access_token:
            headers["Authorization"] = f"Bearer {self.settings.tmdb_read_access_token}"
        else:
            query["api_key"] = self.settings.tmdb_api_key
        # The cache key never contains credentials.
        cache_key = "tmdb:" + path + "?" + "&".join(f"{k}={v}" for k, v in sorted(query.items()) if k != "api_key")
        return self._get_json(f"{self.BASE_URL}{path}", params=query, headers=headers, cache_key=cache_key)

    # --- Public API -------------------------------------------------------------
    def genre_map(self, kind: Kind) -> dict[int, str]:
        data = self._request(f"/genre/{kind}/list")
        return {int(g["id"]): str(g["name"]) for g in data.get("genres", []) if "id" in g and "name" in g}

    def search(self, query: str, kind: Kind, limit: int = 10) -> list[MetadataResult]:
        data = self._request(f"/search/{kind}", {"query": query, "include_adult": "false", "page": 1})
        genres = self._safe_genre_map(kind)
        results = [self._to_result(raw, kind, genres) for raw in data.get("results", [])]
        return [r for r in results if r is not None][:limit]

    def details(self, kind: Kind, external_id: str) -> MetadataResult:
        if not external_id.isdigit():
            raise ValueError("TMDB ids are numeric")
        data = self._request(f"/{kind}/{external_id}", {"append_to_response": "credits,keywords"})
        result = self._to_result(data, kind, {})
        if result is None:
            raise ValueError("TMDB returned an item without a title")

        result.genres = [g["name"] for g in data.get("genres", []) if g.get("name")]
        if kind == "movie":
            crew = (data.get("credits") or {}).get("crew", [])
            directors = [p["name"] for p in crew if p.get("job") == "Director" and p.get("name")]
            result.creator = ", ".join(dict.fromkeys(directors)) or None
            keyword_items = (data.get("keywords") or {}).get("keywords", [])
        else:
            creators = [p["name"] for p in data.get("created_by", []) if p.get("name")]
            networks = [n["name"] for n in data.get("networks", []) if n.get("name")]
            result.creator = ", ".join(creators) or (networks[0] if networks else None)
            keyword_items = (data.get("keywords") or {}).get("results", [])
        result.keywords = [k["name"].lower() for k in keyword_items if k.get("name")][:15]
        return result

    def discover(self, kind: Kind, genre: str, limit: int = 10) -> list[MetadataResult]:
        """Popular titles for a genre name (used for online recommendations)."""
        genres = self.genre_map(kind)
        target = canonical_genres(genre)
        if not target:
            return []
        genre_id = next((gid for gid, name in genres.items() if target[0] in canonical_genres(name)), None)
        if genre_id is None:
            return []
        data = self._request(
            f"/discover/{kind}",
            {"with_genres": genre_id, "sort_by": "popularity.desc", "vote_count.gte": 200, "include_adult": "false"},
        )
        results = [self._to_result(raw, kind, genres) for raw in data.get("results", [])]
        return [r for r in results if r is not None][:limit]

    # --- Helpers ----------------------------------------------------------------
    def _safe_genre_map(self, kind: Kind) -> dict[int, str]:
        try:
            return self.genre_map(kind)
        except Exception:  # genre names are a nice-to-have for search results
            return {}

    def _to_result(self, raw: dict[str, Any], kind: Kind, genre_names: dict[int, str]) -> MetadataResult | None:
        title = raw.get("title") or raw.get("name")
        if not title or raw.get("id") is None:
            return None
        poster = raw.get("poster_path")
        return MetadataResult(
            source="tmdb",
            external_id=str(raw["id"]),
            media_type="movie" if kind == "movie" else "tv",
            title=str(title),
            release_year=parse_year(raw.get("release_date") or raw.get("first_air_date")),
            description=(raw.get("overview") or None),
            genres=[genre_names[g] for g in raw.get("genre_ids", []) if g in genre_names],
            image_url=f"{self.IMAGE_BASE}{poster}" if poster else None,
            external_url=f"{self.WEB_BASE}/{kind}/{raw['id']}",
        )


# --- Metadata service -------------------------------------------------------------------
# Facade over the external metadata clients.
#
# Chooses the right provider for each media type and converts client errors
# into user-facing domain errors.

metadata_logger = logging.getLogger("curio.metadata")

SOURCE_FOR_TYPE: dict[str, str] = {
    "book": "google_books",
    "movie": "tmdb",
    "tv": "tmdb",
    "song": "itunes",
    "album": "itunes",
}
# Identifier formats accepted per provider (checked before an id is placed in a URL).
_ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "tmdb": re.compile(r"^\d{1,12}$"),
    "itunes": re.compile(r"^\d{1,15}$"),
    "google_books": re.compile(r"^[A-Za-z0-9_-]{4,40}$"),
}
# Raised when a provider answers with data in an unexpected shape.
_PROVIDER_DATA_ERRORS = (KeyError, IndexError, TypeError, AttributeError, ValueError)

T = TypeVar("T")


@lru_cache(maxsize=1)
def tmdb_client() -> TMDBClient:
    return TMDBClient(get_settings())


@lru_cache(maxsize=1)
def google_books_client() -> GoogleBooksClient:
    return GoogleBooksClient(get_settings())


@lru_cache(maxsize=1)
def itunes_client() -> ITunesClient:
    return ITunesClient(get_settings())


def source_statuses() -> list[MetadataSourceStatus]:
    settings = get_settings()
    return [
        MetadataSourceStatus(
            key="tmdb", name="TMDB", media_types=["movie", "tv"], enabled=settings.tmdb_enabled, requires_key=True,
            note="Configured" if settings.tmdb_enabled else "Add TMDB_READ_ACCESS_TOKEN or TMDB_API_KEY to .env",
        ),
        MetadataSourceStatus(
            key="google_books", name="Google Books", media_types=["book"], enabled=True, requires_key=False,
            note="Using your API key" if settings.google_books_api_key else "Works without a key (shared quota)",
        ),
        MetadataSourceStatus(
            key="itunes", name="iTunes Search", media_types=["song", "album"], enabled=True, requires_key=False,
            note="No key required",
        ),
    ]


def lookup_availability() -> dict[str, bool]:
    """Which media types can currently be looked up online."""
    enabled = {status.key: status.enabled for status in source_statuses()}
    return {media_type: enabled[source] for media_type, source in SOURCE_FOR_TYPE.items()}


def _call(source: str, func: Callable[[], T]) -> T:
    """Run a client call and convert every failure into a user-facing domain error."""
    try:
        return func()
    except MetadataNotConfiguredError as exc:
        raise ServiceNotConfiguredError(str(exc)) from exc
    except MetadataClientError as exc:
        raise ExternalServiceError(str(exc)) from exc
    except _PROVIDER_DATA_ERRORS as exc:
        metadata_logger.warning("Unexpected data from %s: %s", source, type(exc).__name__)
        raise ExternalServiceError("The service returned data Curio couldn't read. Please try again later.") from exc


def search(media_type: str, query: str, limit: int = 10) -> list[MetadataResult]:
    query = " ".join(query.split())[:120]
    if len(query) < 2:
        raise CurioError("Type at least two characters to search.")
    if media_type == "book":
        return _call("google_books", lambda: google_books_client().search(query, limit=limit))
    if media_type in ("movie", "tv"):
        return _call("tmdb", lambda: tmdb_client().search(query, kind=media_type, limit=limit))  # type: ignore[arg-type]
    if media_type in ("song", "album"):
        return _call("itunes", lambda: itunes_client().search(query, entity=media_type, limit=limit))  # type: ignore[arg-type]
    raise CurioError("Online lookup isn't available for this type — please enter the details yourself.")


def details(media_type: str, source: str, external_id: str) -> MetadataResult:
    if SOURCE_FOR_TYPE.get(media_type) != source:
        raise CurioError("That source doesn't provide this type of item.")
    if not _ID_PATTERNS[source].fullmatch(external_id or ""):
        raise CurioError("Invalid item identifier.")
    if source == "google_books":
        return _call(source, lambda: google_books_client().details(external_id))
    if source == "tmdb":
        return _call(source, lambda: tmdb_client().details(media_type, external_id))  # type: ignore[arg-type]
    return _call(source, lambda: itunes_client().details(external_id, entity=media_type))  # type: ignore[arg-type]


def discover(media_type: str, genre: str, limit: int = 10) -> list[MetadataResult]:
    """Genre-based candidates from the online catalogue (raises ``CurioError`` on failure)."""
    if media_type == "book":
        return _call("google_books", lambda: google_books_client().discover(genre, limit=limit))
    if media_type in ("movie", "tv"):
        client = tmdb_client()
        if not client.enabled:
            return []
        return _call("tmdb", lambda: client.discover(media_type, genre, limit=limit))  # type: ignore[arg-type]
    if media_type in ("song", "album"):
        return _call("itunes", lambda: itunes_client().discover(genre, entity=media_type, limit=limit))  # type: ignore[arg-type]
    return []


# --- Pdf covers -------------------------------------------------------------------------
# Cover thumbnails for PDF exports.
#
# The web page shows covers straight from the providers' image servers; a PDF has to carry them, so
# the server downloads them while building the export. Downloads are limited on purpose:
#
# * only from the image hosts the metadata providers use (TMDB, iTunes, Google Books, Open Library and
#   the Internet Archive it redirects to). A cover address typed into the item form could point
#   anywhere, including the server's own network, and the public share link lets anyone start an
#   export, so other addresses keep the drawn artwork tile instead;
# * https only, redirects followed only to those same hosts, at most 6 MB per image, a few seconds per
#   request and a deadline for the whole export, with several downloads at once;
# * each cover is cropped to the tile's shape (2:3, or square for music, like the web's object-fit:
#   cover) and shrunk to a small JPEG, then kept in memory so the next export is instant.
#
# Set ``CURIO_PDF_COVERS=false`` to turn downloads off (exports then use drawn tiles only).

pdf_logger = logging.getLogger(__name__)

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
        pdf_logger.info("PDF cover not available (%s): %s", type(exc).__name__, urlsplit(url).hostname)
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
