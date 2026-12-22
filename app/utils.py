"""Shared helpers: errors, text, form values, caching and template rendering."""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import Path as PathParam, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.datastructures import FormData

from app.config import (
    APP_NAME,
    EXTERNAL_SOURCES,
    media_meta,
    MEDIA_TYPES,
    SORT_OPTIONS,
    SQUARE_ARTWORK_TYPES,
    STATIC_DIR,
    STATUSES,
    TAGLINE,
    TEMPLATES_DIR,
)


# Errors
class CurioError(Exception):
    """Base class for expected, user-facing errors."""

    status_code = 400
    title = "Something went wrong"

    def __init__(self, message: str = "", field: str | None = None) -> None:
        super().__init__(message)
        self.message = message or self.title
        self.field = field  # the form field to highlight, if any


class NotFoundError(CurioError):
    status_code = 404
    title = "Not found"


class ConflictError(CurioError):
    status_code = 409
    title = "Already exists"


class ExternalServiceError(CurioError):
    status_code = 502
    title = "External service unavailable"


class ServiceNotConfiguredError(CurioError):
    status_code = 503
    title = "Service not configured"


class LoginRequired(Exception):
    """Raised when a page needs a signed-in user."""

    def __init__(self, next_url: str = "/dashboard") -> None:
        super().__init__("Login required")
        self.next_url = next_url


def form_errors(exc: ValidationError | CurioError) -> dict[str, str]:
    """Map a validation or domain error to {field: message} for a form."""
    if isinstance(exc, CurioError):
        return {exc.field or "__all__": exc.message}
    errors: dict[str, str] = {}
    for error in exc.errors():
        field = str(error["loc"][0]) if error["loc"] else "__all__"
        message = error["msg"].removeprefix("Value error, ")
        errors.setdefault(field, message[:1].upper() + message[1:])
    return errors


# Text
_WHITESPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z][a-z'\-]{2,}")
_HTML_TAG_RE = re.compile(r"<[^>]+>")

STOPWORDS = frozenset(
    """
    a about above after again against all almost also although always am among an and another any anyone
    anything are around as at away back be became because become becomes been before being below best
    between both but by came can cannot could did do does doing done down during each either else even
    ever every few find finds first for found from further get gets give given gives go goes going got
    had has have having he her here hers herself him himself his how however i if in into is it its
    itself just know known last later least less like made make makes making many may me might more
    most much must my myself near need never new next no nor not now of off often on once one only
    onto or other others our ours ourselves out over own part people put rather really same see seems
    set several she should show shows since so some something soon still such take takes taking than
    that the their theirs them themselves then there these they thing things this those though three
    through thus to together too two under until up upon us use used very via was way ways we well
    were what whatever when where whether which while who whole whom whose why will with within without
    would year years yet you your yours yourself yourselves
    book books novel novels story stories film films movie movies series season seasons episode episodes
    song songs album albums track tracks edition volume author written writer director directed star
    stars starring life lives world time times day days man men woman women young old bestselling
    acclaimed award winning bestseller classic must-read
    travels travel mysterious dangerous secret secrets control against forms beloved famous opening title
    begins begin follows follow tells tell including whose era home
    """.split()
)

# Canonical genre names (lower-case) so "Sci-Fi" and "Science Fiction" match.
GENRE_SYNONYMS: dict[str, str] = {
    "sci-fi": "science fiction",
    "scifi": "science fiction",
    "sci fi": "science fiction",
    "science-fiction": "science fiction",
    "sf": "science fiction",
    "hip hop": "hip-hop",
    "hiphop": "hip-hop",
    "rap/hip-hop": "hip-hop",
    "rnb": "r&b",
    "r & b": "r&b",
    "rhythm and blues": "r&b",
    "self help": "self-help",
    "nonfiction": "non-fiction",
    "non fiction": "non-fiction",
    "thrillers": "thriller",
    "mysteries": "mystery",
    "comedies": "comedy",
    "musicals": "musical",
    "documentaries": "documentary",
    "young adult fiction": "young adult",
    "juvenile fiction": "young adult",
    "biography & autobiography": "biography",
    "kids": "family",
    "suspense": "thriller",
    "electronica": "electronic",
    "dance-pop": "pop",
}
DROPPED_GENRES = frozenset({"general", "other", "misc", "miscellaneous", "music"})
GENRE_DISPLAY_OVERRIDES: dict[str, str] = {"r&b": "R&B", "tv movie": "TV Movie", "edm": "EDM", "k-pop": "K-Pop"}


def normalise_label(value: str) -> str:
    """Lower-case, trim and collapse internal whitespace."""
    return _WHITESPACE_RE.sub(" ", value).strip().lower()


def strip_html(value: str | None) -> str:
    return _HTML_TAG_RE.sub(" ", value or "").strip()


def _iter_values(values: Iterable[str] | str | None) -> Iterable[str]:
    if values is None:
        return []
    if isinstance(values, str):
        return values.split(",")
    result: list[str] = []
    for value in values:
        if isinstance(value, str):
            result.extend(value.split(","))
    return result


def clean_list(
    values: Iterable[str] | str | None,
    *,
    max_items: int,
    max_length: int = 40,
    lower: bool = False,
) -> list[str]:
    """Split on commas, trim, truncate and de-duplicate (case-insensitively)."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in _iter_values(values):
        value = _WHITESPACE_RE.sub(" ", raw).strip().lstrip("#").strip()
        if not value:
            continue
        value = value[:max_length].strip()
        if lower:
            value = value.lower()
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(value)
        if len(cleaned) >= max_items:
            break
    return cleaned


def split_csv(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def to_csv(values: Iterable[str]) -> str:
    return ",".join(v.replace(",", " ").strip() for v in values if v and v.strip())


def canonical_genres(values: Iterable[str] | str | None) -> list[str]:
    """Split compound genres and merge synonyms."""
    result: list[str] = []
    for raw in _iter_values(values):
        label = normalise_label(raw)
        if not label:
            continue
        pieces = [GENRE_SYNONYMS[label]] if label in GENRE_SYNONYMS else re.split(r"\s*/\s*|\s+&\s+", label)
        for piece in pieces:
            cleaned = normalise_label(piece)
            genre = GENRE_SYNONYMS.get(cleaned, cleaned)
            if genre and genre not in DROPPED_GENRES and genre not in result:
                result.append(genre)
    return result


def display_genre(genre: str) -> str:
    """Human-friendly capitalisation for a canonical genre."""
    key = normalise_label(genre)
    if key in GENRE_DISPLAY_OVERRIDES:
        return GENRE_DISPLAY_OVERRIDES[key]
    return " ".join(
        "-".join(piece[:1].upper() + piece[1:] for piece in word.split("-")) for word in key.split(" ")
    )


def extract_keywords(*texts: str | None, limit: int = 12) -> list[str]:
    """Extract the most common words, ignoring stop words."""
    counts: Counter[str] = Counter()
    for text in texts:
        for match in _WORD_RE.finditer(strip_html(text).lower()):
            word = match.group(0).strip("'-").removesuffix("'s")
            if len(word) >= 3 and word not in STOPWORDS:
                counts[word] += 1
    return [word for word, _ in counts.most_common(limit)]  # ties keep the order they appeared in


def merge_unique(*lists: Iterable[str], limit: int) -> list[str]:
    seen: set[str] = set()
    merged: list[str] = []
    for values in lists:
        for value in values:
            key = value.lower()
            if key and key not in seen:
                seen.add(key)
                merged.append(value)
                if len(merged) >= limit:
                    return merged
    return merged


def split_creators(creator: str | None) -> list[str]:
    """'Lana Wachowski, Lilly Wachowski' -> ['Lana Wachowski', 'Lilly Wachowski']."""
    if not creator:
        return []
    return [name.strip() for name in creator.replace("&", ",").split(",") if name.strip()]


def strip_or_none(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


# Request values
MAX_ID = 2**63 - 1  # largest value an SQLite INTEGER column can hold

# Path parameter for database ids: out-of-range values fail validation (shown as 404).
EntityId = Annotated[int, PathParam(ge=1, le=MAX_ID)]


def parse_int(value: object, *, minimum: int = 1, maximum: int = MAX_ID) -> int | None:
    """Return a bounded ASCII integer or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isascii() or not text.isdigit():
        return None
    number = int(text)
    return number if minimum <= number <= maximum else None


def parse_id_list(values: Iterable[object]) -> list[int]:
    """Parse unique valid IDs from submitted values."""
    ids: list[int] = []
    for value in values:
        number = parse_int(value)
        if number is not None and number not in ids:
            ids.append(number)
    return ids


def form_text(form: FormData, name: str) -> str:
    """A form field as text ('' when missing or when it is an uploaded file)."""
    value = form.get(name)
    return value if isinstance(value, str) else ""


async def form_data(request: Request) -> FormData:
    """Parse the form before running synchronous handlers."""
    return await request.form()


# Caching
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


# Templates
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
FLASH_KEY = "_flashes"
CSRF_KEY = "csrf_token"


def _format_date(value: datetime | None, fmt: str = "%d %b %Y") -> str:
    return value.strftime(fmt) if value else ""


def query_string(params: dict[str, Any] | None = None, **overrides: Any) -> str:
    """Build ``?a=1&b=2`` from current filter values, dropping empty entries."""
    merged: dict[str, Any] = dict(params or {})
    merged.update(overrides)
    # Preserve zero when dropping empty values.
    clean = {k: v for k, v in merged.items() if v is not None and v is not False and v != "" and v != []}
    return f"?{urlencode(clean, doseq=True)}" if clean else ""


@lru_cache(maxsize=64)
def _content_hash(path: str, _modified_ns: int) -> str:
    return hashlib.sha256((STATIC_DIR / path).read_bytes()).hexdigest()[:12]


def static_url(path: str) -> str:
    """Fingerprint static URLs for browser caching."""
    try:
        modified = (STATIC_DIR / path).stat().st_mtime_ns
    except OSError:
        return f"/static/{path}"
    return f"/static/{path}?v={_content_hash(path, modified)}"


templates.env.globals.update(
    static_url=static_url,
    app_name=APP_NAME,
    tagline=TAGLINE,
    MEDIA_TYPES=MEDIA_TYPES,
    STATUSES=STATUSES,
    SORT_OPTIONS=SORT_OPTIONS,
    EXTERNAL_SOURCES=EXTERNAL_SOURCES,
    SQUARE_ARTWORK_TYPES=SQUARE_ARTWORK_TYPES,
    media_meta=media_meta,
    query_string=query_string,
    current_year=lambda: datetime.now().year,
)
templates.env.filters["datefmt"] = _format_date


# Session values used by every page
def get_csrf_token(request: Request) -> str:
    """Return the session's CSRF token, creating one if necessary."""
    if "session" not in request.scope:
        return ""
    if not request.session.get(CSRF_KEY):
        request.session[CSRF_KEY] = secrets.token_urlsafe(32)
    return request.session[CSRF_KEY]


def flash(request: Request, message: str, category: str = "success") -> None:
    """Queue a one-time message shown on the next rendered page."""
    if "session" not in request.scope:
        return
    messages = list(request.session.get(FLASH_KEY, []))
    messages.append({"message": message, "category": category})
    request.session[FLASH_KEY] = messages


def _pop_flashes(request: Request) -> list[dict[str, str]]:
    if "session" not in request.scope:
        return []
    return request.session.pop(FLASH_KEY, [])


def render(
    request: Request,
    template_name: str,
    context: dict[str, Any] | None = None,
    status_code: int = 200,
    *,
    fragment: bool = False,
) -> HTMLResponse:
    """Render with shared context and preserve flashes on partial updates."""
    base_context: dict[str, Any] = {
        "request": request,
        "user": getattr(request.state, "user", None),
        "csrf_token": get_csrf_token(request),
        "flashes": [] if fragment else _pop_flashes(request),
    }
    base_context.update(context or {})
    return templates.TemplateResponse(request, template_name, base_context, status_code=status_code)


def redirect(url: str, status_code: int = 303) -> RedirectResponse:
    """Post/Redirect/Get helper (303 forces the browser to issue a GET)."""
    return RedirectResponse(url=url, status_code=status_code)


def safe_next_url(value: str | None, default: str = "/dashboard") -> str:
    """Only allow local redirects to prevent open-redirect attacks."""
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return default
