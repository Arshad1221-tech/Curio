"""Online lookups: TMDB, Google Books, iTunes and Open Library covers."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from typing import Any, ClassVar, Literal, TypeVar

import httpx
from fastapi import APIRouter, Depends, Query

from app.auth import CurrentUser
from app.config import get_settings, metadata_sources, Settings, SOURCE_FOR_TYPE, USER_AGENT
from app.database import DbSession
from app.schemas import CoverOut, MetadataResult, MetadataSearchResponse, MetadataSourceStatus
from app.utils import (
    canonical_genres,
    CurioError,
    ExternalServiceError,
    parse_int,
    ServiceNotConfiguredError,
    split_creators,
    strip_html,
    TTLCache,
)


logger = logging.getLogger("curio.metadata")

# Raised when a provider answers with data in an unexpected shape.
DATA_ERRORS = (KeyError, IndexError, TypeError, AttributeError, ValueError)


class MetadataClientError(Exception):
    """An external API could not be reached or returned an error."""


class MetadataNotConfiguredError(MetadataClientError):
    """The API needs credentials that are not configured."""


def parse_year(value: object) -> int | None:
    """First 4-digit year in a provider date ("2014-11-05", 1999, "c. 1937")."""
    match = re.search(r"\d{4}", str(value or ""))
    year = int(match.group()) if match else 0
    return year if 1000 <= year <= 2100 else None


def https(url: str | None) -> str | None:
    if not url:
        return None
    return "https://" + url[7:] if url.startswith("http://") else url


# Provider clients
class BaseClient:
    """Base class providing a JSON GET helper with consistent error handling."""

    display_name: ClassVar[str] = ""

    # Retry transient connection failures.
    MAX_ATTEMPTS: ClassVar[int] = 3
    RETRY_DELAYS: ClassVar[tuple[float, ...]] = (0.25, 0.6)

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport  # injectable for tests
        self._cache = TTLCache()
        self._http: httpx.Client | None = None
        self._http_lock = threading.Lock()

    def _client(self) -> httpx.Client:
        """Reuse one HTTP client per provider."""
        with self._http_lock:
            if self._http is None:
                timeout = self.settings.http_timeout
                self._http = httpx.Client(
                    timeout=httpx.Timeout(timeout, connect=min(timeout, 3.0)),
                    transport=self._transport or httpx.HTTPTransport(),
                )
            return self._http

    def _request_with_retry(self, url: str, params: dict[str, Any] | None, headers: dict[str, str]) -> httpx.Response:
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            try:
                return self._client().get(url, params=params, headers=headers)
            except httpx.TimeoutException as exc:
                raise MetadataClientError(f"{self.display_name} took too long to respond. Please try again.") from exc
            except httpx.HTTPError as exc:
                # Connection reset/refused/dropped: safe to retry, these are GET requests.
                if isinstance(exc, httpx.TransportError) and attempt < self.MAX_ATTEMPTS:
                    logger.info("%s connection failed (%s), retrying", self.display_name, type(exc).__name__)
                    time.sleep(self.RETRY_DELAYS[attempt - 1])
                    continue
                logger.warning("%s request failed: %s", self.display_name, type(exc).__name__)
                raise MetadataClientError(
                    f"Couldn't reach {self.display_name}. Check your internet connection and try again."
                ) from exc
        raise AssertionError("unreachable")

    def _get_json(
        self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None, *, cache_key: str
    ) -> Any:
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
        response = self._request_with_retry(url, params, request_headers)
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
        self._cache.set(cache_key, data)
        return data


class TMDBClient(BaseClient):
    display_name = "TMDB"

    BASE_URL = "https://api.themoviedb.org/3"
    IMAGE_BASE = "https://image.tmdb.org/t/p/w500"
    WEB_BASE = "https://www.themoviedb.org"

    def _request(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.settings.tmdb_enabled:
            raise MetadataNotConfiguredError(
                "Movie and TV lookup needs a TMDB API key. "
                "Add TMDB_READ_ACCESS_TOKEN or TMDB_API_KEY to your .env file."
            )
        query: dict[str, Any] = {"language": "en-US", **(params or {})}
        # The cache key never contains credentials.
        cache_key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(query.items()))
        headers: dict[str, str] = {}
        if self.settings.tmdb_read_access_token:
            headers["Authorization"] = f"Bearer {self.settings.tmdb_read_access_token}"
        else:
            query["api_key"] = self.settings.tmdb_api_key
        return self._get_json(f"{self.BASE_URL}{path}", query, headers, cache_key=cache_key)

    def genre_map(self, kind: str) -> dict[int, str]:
        data = self._request(f"/genre/{kind}/list")
        return {int(g["id"]): str(g["name"]) for g in data.get("genres", []) if "id" in g and "name" in g}

    def search(self, query: str, kind: str, limit: int = 10) -> list[MetadataResult]:
        data = self._request(f"/search/{kind}", {"query": query, "include_adult": "false", "page": 1})
        try:
            genres = self.genre_map(kind)
        except (MetadataClientError, *DATA_ERRORS):  # genre names are a nice-to-have for search results
            genres = {}
        return self._to_results(data, kind, genres)[:limit]

    def details(self, kind: str, external_id: str) -> MetadataResult:
        data = self._request(f"/{kind}/{external_id}", {"append_to_response": "credits,keywords"})
        result = self._to_result(data, kind, {})
        if result is None:
            raise ValueError("TMDB returned an item without a title")

        result.genres = [g["name"] for g in data.get("genres", []) if g.get("name")]
        keywords = data.get("keywords") or {}
        if kind == "movie":
            crew = (data.get("credits") or {}).get("crew", [])
            directors = [p["name"] for p in crew if p.get("job") == "Director" and p.get("name")]
            result.creator = ", ".join(dict.fromkeys(directors)) or None
            keyword_items = keywords.get("keywords", [])
        else:
            creators = [p["name"] for p in data.get("created_by", []) if p.get("name")]
            networks = [n["name"] for n in data.get("networks", []) if n.get("name")]
            result.creator = ", ".join(creators) or (networks[0] if networks else None)
            keyword_items = keywords.get("results", [])
        result.keywords = [k["name"].lower() for k in keyword_items if k.get("name")][:15]
        return result

    def discover(self, kind: str, genre: str, limit: int = 10) -> list[MetadataResult]:
        """Popular titles for a genre name (used for online recommendations)."""
        genres = self.genre_map(kind)
        target = canonical_genres(genre)[:1]
        genre_id = next((gid for gid, name in genres.items() if target and target[0] in canonical_genres(name)), None)
        if genre_id is None:
            return []
        data = self._request(
            f"/discover/{kind}",
            {"with_genres": genre_id, "sort_by": "popularity.desc", "vote_count.gte": 200, "include_adult": "false"},
        )
        return self._to_results(data, kind, genres)[:limit]

    def _to_results(self, data: dict[str, Any], kind: str, genre_names: dict[int, str]) -> list[MetadataResult]:
        results = (self._to_result(raw, kind, genre_names) for raw in data.get("results", []))
        return [r for r in results if r is not None]

    def _to_result(self, raw: dict[str, Any], kind: str, genre_names: dict[int, str]) -> MetadataResult | None:
        title = raw.get("title") or raw.get("name")
        if not title or raw.get("id") is None:
            return None
        poster = raw.get("poster_path")
        return MetadataResult(
            source="tmdb",
            external_id=str(raw["id"]),
            media_type=kind,
            title=str(title),
            release_year=parse_year(raw.get("release_date") or raw.get("first_air_date")),
            description=(raw.get("overview") or None),
            genres=[genre_names[g] for g in raw.get("genre_ids", []) if g in genre_names],
            image_url=f"{self.IMAGE_BASE}{poster}" if poster else None,
            external_url=f"{self.WEB_BASE}/{kind}/{raw['id']}",
        )


class GoogleBooksClient(BaseClient):
    display_name = "Google Books"

    BASE_URL = "https://www.googleapis.com/books/v1/volumes"

    def _headers(self) -> dict[str, str]:
        key = self.settings.google_books_api_key
        return {"X-Goog-Api-Key": key} if key else {}

    def search(self, query: str, limit: int = 10, **params: str) -> list[MetadataResult]:
        params = {"q": query, "maxResults": max(1, min(limit, 20)), "printType": "books", **params}
        data = self._get_json(self.BASE_URL, params, self._headers(), cache_key=f"search:{query.lower()}:{limit}")
        results = (self._to_result(raw) for raw in data.get("items") or [])
        return [r for r in results if r is not None]

    def details(self, volume_id: str) -> MetadataResult:
        data = self._get_json(f"{self.BASE_URL}/{volume_id}", headers=self._headers(), cache_key=f"volume:{volume_id}")
        result = self._to_result(data)
        if result is None:
            raise ValueError("Google Books returned a volume without a title")
        return result

    def discover(self, subject: str, limit: int = 10) -> list[MetadataResult]:
        """Relevant books for a subject/genre (used for online recommendations)."""
        return self.search(f'subject:"{subject}"', limit, orderBy="relevance")

    def _to_result(self, raw: dict[str, Any]) -> MetadataResult | None:
        info = raw.get("volumeInfo") or {}
        title = info.get("title")
        if not title or not raw.get("id"):
            return None
        images = info.get("imageLinks") or {}
        image = images.get("thumbnail") or images.get("smallThumbnail") or ""
        return MetadataResult(
            source="google_books",
            external_id=str(raw["id"]),
            media_type="book",
            title=str(title),
            creator=", ".join((info.get("authors") or [])[:3]) or None,
            release_year=parse_year(info.get("publishedDate")),
            description=strip_html(info.get("description"))[:2000] or None,
            genres=[str(c) for c in (info.get("categories") or [])],
            image_url=https(image.replace("&edge=curl", "")),
            external_url=https(info.get("infoLink") or info.get("canonicalVolumeLink")),
        )


Entity = Literal["song", "album"]


class ITunesClient(BaseClient):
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
        data = self._get_json(self.SEARCH_URL, params, cache_key=f"{entity}:{query.lower()}:{limit}")
        results = (self._to_result(raw, entity) for raw in data.get("results", []))
        return [r for r in results if r is not None]

    def details(self, external_id: str, entity: Entity = "song") -> MetadataResult:
        params = {"id": external_id, "country": self.settings.itunes_country}
        data = self._get_json(self.LOOKUP_URL, params, cache_key=f"lookup:{external_id}")
        for raw in data.get("results", []):
            result = self._to_result(raw, entity)
            if result is not None:
                return result
        raise ValueError("iTunes did not return that item")

    def discover(self, genre: str, entity: Entity = "song", limit: int = 10) -> list[MetadataResult]:
        """iTunes searches by text, so verify each result against its actual genre."""
        wanted = set(canonical_genres(genre))
        artists: Counter[str] = Counter()
        picks = []
        for item in self.search(f"{genre} music", entity=entity, limit=100):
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
        """Songs use the track fields and albums use the collection fields."""
        is_album = entity == "album" or raw.get("wrapperType") == "collection"
        prefix = "collection" if is_album else "track"
        title, identifier = raw.get(f"{prefix}Name"), raw.get(f"{prefix}Id")
        if not title or identifier is None:
            return None
        if is_album:
            description = f"Album with {raw['trackCount']} tracks." if raw.get("trackCount") else None
        else:
            description = f"From the album “{raw['collectionName']}”." if raw.get("collectionName") else None
        artwork = raw.get("artworkUrl100") or raw.get("artworkUrl60") or ""
        genre = raw.get("primaryGenreName")
        return MetadataResult(
            source="itunes",
            external_id=str(identifier),
            media_type="album" if is_album else "song",
            title=str(title),
            creator=raw.get("artistName"),
            release_year=parse_year(raw.get("releaseDate")),
            description=description,
            genres=[genre] if genre else [],
            image_url=https(artwork.replace("100x100bb", "600x600bb").replace("60x60bb", "600x600bb")),
            external_url=https(raw.get(f"{prefix}ViewUrl")),
        )


class OpenLibraryClient(BaseClient):
    display_name = "Open Library"

    SEARCH_URL = "https://openlibrary.org/search.json"
    COVER_URL = "https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"

    def search_covers(self, title: str, author: str | None = None, limit: int = 8) -> list[MetadataResult]:
        params = {"title": title, "limit": limit, "fields": "key,title,author_name,first_publish_year,cover_i"}
        if author:
            params["author"] = author
        data = self._get_json(self.SEARCH_URL, params, cache_key=f"{title.lower()}|{(author or '').lower()}|{limit}")
        return [
            MetadataResult(
                source="google_books",  # results feed the same book matching logic
                external_id=str(doc.get("key", ""))[:64] or str(doc["cover_i"]),
                media_type="book",
                title=str(doc["title"]),
                creator=", ".join((doc.get("author_name") or [])[:3]) or None,
                release_year=doc.get("first_publish_year"),
                image_url=self.COVER_URL.format(cover_id=int(doc["cover_i"])),
            )
            for doc in data.get("docs", [])
            if doc.get("title") and doc.get("cover_i")
        ]


@lru_cache(maxsize=1)
def tmdb_client() -> TMDBClient:
    return TMDBClient(get_settings())


@lru_cache(maxsize=1)
def google_books_client() -> GoogleBooksClient:
    return GoogleBooksClient(get_settings())


@lru_cache(maxsize=1)
def itunes_client() -> ITunesClient:
    return ITunesClient(get_settings())


@lru_cache(maxsize=1)
def open_library_client() -> OpenLibraryClient:
    return OpenLibraryClient(get_settings())


# Lookups by media type
# Identifier formats accepted per provider (checked before an id is placed in a URL).
_ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "tmdb": re.compile(r"[0-9]{1,12}"),
    "itunes": re.compile(r"[0-9]{1,15}"),
    "google_books": re.compile(r"[A-Za-z0-9_-]{4,40}"),
}
T = TypeVar("T")


def _call(source: str, func: Callable[[], T]) -> T:
    """Run a client call and convert every failure into a user-facing error."""
    try:
        return func()
    except MetadataNotConfiguredError as exc:
        raise ServiceNotConfiguredError(str(exc)) from exc
    except MetadataClientError as exc:
        raise ExternalServiceError(str(exc)) from exc
    except DATA_ERRORS as exc:
        logger.warning("Unexpected data from %s: %s", source, type(exc).__name__)
        raise ExternalServiceError("The service returned data Curio couldn't read. Please try again later.") from exc


def search(media_type: str, query: str, limit: int = 10) -> list[MetadataResult]:
    query = " ".join(query.split())[:120]
    if len(query) < 2:
        raise CurioError("Type at least two characters to search.")
    source = SOURCE_FOR_TYPE[media_type]
    if source == "google_books":
        return _call(source, lambda: google_books_client().search(query, limit=limit))
    if source == "tmdb":
        return _call(source, lambda: tmdb_client().search(query, kind=media_type, limit=limit))
    return _call(source, lambda: itunes_client().search(query, entity=media_type, limit=limit))


def details(media_type: str, source: str, external_id: str) -> MetadataResult:
    if SOURCE_FOR_TYPE.get(media_type) != source:
        raise CurioError("That source doesn't provide this type of item.")
    if not _ID_PATTERNS[source].fullmatch(external_id):
        raise CurioError("Invalid item identifier.")
    if source == "google_books":
        return _call(source, lambda: google_books_client().details(external_id))
    if source == "tmdb":
        return _call(source, lambda: tmdb_client().details(media_type, external_id))
    return _call(source, lambda: itunes_client().details(external_id, entity=media_type))


def discover(media_type: str, genre: str, limit: int = 10) -> list[MetadataResult]:
    """Find genre matches or raise a provider error."""
    source = SOURCE_FOR_TYPE[media_type]
    if source == "google_books":
        return _call(source, lambda: google_books_client().discover(genre, limit=limit))
    if source == "itunes":
        return _call(source, lambda: itunes_client().discover(genre, entity=media_type, limit=limit))
    if not get_settings().tmdb_enabled:
        return []
    return _call(source, lambda: tmdb_client().discover(media_type, genre, limit=limit))


# Cover artwork
_covers = TTLCache(ttl_seconds=24 * 3600, max_entries=2000)


def _norm(text: str | None) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def _titles_match(wanted: str, found: str) -> bool:
    """True when one title equals or starts with the other, word for word."""
    if not wanted or not found:
        return False
    return f"{found} ".startswith(f"{wanted} ") or f"{wanted} ".startswith(f"{found} ")


def _best_match(
    results: list[MetadataResult], title: str, creator: str | None, year: int | None
) -> MetadataResult | None:
    """Prefer an exact title, then the closest year and the same creator."""
    wanted = _norm(title)
    creators = split_creators(creator)
    first_creator = _norm(creators[0]) if creators else ""
    best: tuple[float, MetadataResult] | None = None
    for result in results:
        found = _norm(result.title)
        if not result.image_url or not _titles_match(wanted, found):
            continue
        score = 0.0 if found == wanted else 1.0
        if year and result.release_year:
            score += min(abs(result.release_year - year), 5) * 0.3
        if first_creator and first_creator in _norm(result.creator):
            score -= 0.75
        if best is None or score < best[0]:
            best = (score, result)
    return best[1] if best else None


def _cover_key(media_type: str, title: str, creator: str | None, year: int | None) -> str:
    return f"{media_type}|{_norm(title)}|{_norm(creator)}|{year or ''}"


def known_cover(media_type: str, title: str, creator: str | None = None, year: int | None = None) -> str | None:
    """Use a cached cover without contacting a provider."""
    if not get_settings().auto_covers:
        return None
    return _covers.get(_cover_key(media_type, title, creator, year)) or None


def find_cover(media_type: str, title: str, creator: str | None = None, year: int | None = None) -> str | None:
    """Return a cover URL for a title, or ``None`` when no confident match exists."""
    if not get_settings().auto_covers or media_type not in SOURCE_FOR_TYPE or not _norm(title):
        return None
    is_screen = media_type in ("movie", "tv")
    if is_screen and not get_settings().tmdb_enabled:
        return None

    key = _cover_key(media_type, title, creator, year)
    cached = _covers.get(key)
    if cached is not None:
        return cached or None

    names = split_creators(creator)
    # Books and music are matched better with the author/artist in the query.
    query = title if is_screen or not names else f"{title} {names[0]}"
    provider_failed = False
    try:
        match = _best_match(search(media_type, query, limit=10), title, creator, year)
    except CurioError:
        match, provider_failed = None, True

    if match is None and media_type == "book":
        # Open Library works without a key.
        try:
            main_title = title.split(":")[0].strip() or title  # subtitles narrow the search too much
            fallback = open_library_client().search_covers(main_title, names[0] if names else None)
            match = _best_match(fallback, title, creator, year)
            provider_failed = False
        except (MetadataClientError, *DATA_ERRORS):
            pass

    url = match.image_url if match else None
    if url or not provider_failed:  # don't remember failures caused by an outage or rate limit
        _covers.set(key, url or "")
    return url


# JSON API
def _authenticate(db: DbSession, _user: CurrentUser) -> None:
    db.close()  # return the connection before waiting on a provider


api_router = APIRouter(prefix="/api/metadata", tags=["metadata"], dependencies=[Depends(_authenticate)])


@api_router.get("/sources", response_model=list[MetadataSourceStatus])
def list_sources() -> list[dict]:
    """Which metadata providers are configured."""
    return metadata_sources()


@api_router.get("/search", response_model=MetadataSearchResponse)
def search_metadata(
    media_type: str = Query(..., alias="type", description="book, movie, tv, song or album"),
    q: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(10, ge=1, le=20),
) -> dict:
    """Search the provider that matches ``type`` and return normalised results."""
    if media_type not in SOURCE_FOR_TYPE:
        raise CurioError("Online lookup isn't available for this type.")
    return {"source": SOURCE_FOR_TYPE[media_type], "query": q, "results": search(media_type, q, limit)}


@api_router.get("/cover", response_model=CoverOut)
def api_cover(
    media_type: str = Query(..., alias="type"),
    title: str = Query(..., min_length=1, max_length=255),
    creator: str = Query("", max_length=255),
    year: str = Query("", max_length=4),
) -> dict:
    """Cover art for a title that is not in the library (e.g. a recommendation)."""
    return {"image_url": find_cover(media_type, title, creator or None, parse_int(year, maximum=2100))}


@api_router.get("/details", response_model=MetadataResult)
def metadata_details(
    media_type: str = Query(..., alias="type"),
    source: str = Query(...),
    external_id: str = Query(..., alias="id", max_length=64),
) -> MetadataResult:
    """Full details (director/creator, genres, keywords) for one result."""
    return details(media_type, source, external_id)
