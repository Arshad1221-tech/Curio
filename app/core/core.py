"""Curio settings, request validation, security, rendering and profiling."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import Counter, deque
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Path as PathParam, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import DictLoader
from pydantic import ValidationError
from sqlalchemy import event
from sqlalchemy.engine import Engine
from starlette.datastructures import FormData, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send


# --- Config -----------------------------------------------------------------------------
# Application configuration.
#
# All settings are read from environment variables (optionally loaded from a
# local ``.env`` file). Secrets such as API keys are never hard-coded.

BASE_DIR = Path(__file__).resolve().parents[2]
APP_DIR = BASE_DIR / "app"
DATA_DIR = BASE_DIR / "data"
# The interface (Jinja2 templates, CSS, JavaScript, images) lives outside the Python package.
FRONTEND_DIR = BASE_DIR / "frontend"
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"

APP_NAME = "Curio"
TAGLINE = "Collect what you love. Discover what’s next."

load_dotenv(BASE_DIR / ".env")

logger = logging.getLogger("curio")

_PLACEHOLDER_SECRETS = {"", "change-me", "changeme", "secret"}


def _env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        logger.warning("Invalid integer for %s; using default %s", name, default)
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        logger.warning("Invalid number for %s; using default %s", name, default)
        return default


def _default_database_url() -> str:
    return f"sqlite:///{(DATA_DIR / 'curio.db').as_posix()}"


@dataclass(frozen=True)
class Settings:
    """Typed, immutable view of the runtime configuration."""

    debug: bool
    secret_key: str
    database_url: str
    session_max_age: int
    secure_cookies: bool
    http_timeout: float
    tmdb_api_key: str
    tmdb_read_access_token: str
    google_books_api_key: str
    itunes_country: str
    auto_covers: bool = True
    pdf_covers: bool = True
    # Development profiling.
    profile: bool = False
    slow_request_ms: int = 1000
    slow_query_ms: int = 300
    app_name: str = APP_NAME
    tagline: str = TAGLINE

    @property
    def tmdb_enabled(self) -> bool:
        return bool(self.tmdb_api_key or self.tmdb_read_access_token)


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings.

    ``CURIO_ENV=production`` hardens the defaults: a real ``CURIO_SECRET_KEY`` is
    required, cookies are marked Secure unless explicitly disabled, and debug
    mode (which shows tracebacks) is never enabled.
    """
    production = _env_str("CURIO_ENV", "development").lower() == "production"

    secret = _env_str("CURIO_SECRET_KEY")
    if secret.lower() in _PLACEHOLDER_SECRETS:
        if production:
            raise RuntimeError("CURIO_SECRET_KEY must be set to a long random value when CURIO_ENV=production.")
        secret = secrets.token_urlsafe(48)
        logger.warning(
            "CURIO_SECRET_KEY is not set. A temporary key was generated; "
            "users will be logged out when the server restarts."
        )

    debug = _env_bool("CURIO_DEBUG", False)
    if debug and production:
        logger.warning("CURIO_DEBUG is ignored when CURIO_ENV=production.")
        debug = False

    return Settings(
        debug=debug,
        secret_key=secret,
        database_url=_env_str("CURIO_DATABASE_URL") or _default_database_url(),
        session_max_age=_env_int("CURIO_SESSION_MAX_AGE", 60 * 60 * 24 * 14),
        secure_cookies=_env_bool("CURIO_SECURE_COOKIES", production),
        http_timeout=_env_float("CURIO_HTTP_TIMEOUT", 8.0),
        tmdb_api_key=_env_str("TMDB_API_KEY"),
        tmdb_read_access_token=_env_str("TMDB_READ_ACCESS_TOKEN"),
        google_books_api_key=_env_str("GOOGLE_BOOKS_API_KEY"),
        itunes_country=(_env_str("ITUNES_COUNTRY", "US") or "US").upper()[:2],
        auto_covers=_env_bool("CURIO_AUTO_COVERS", True),
        pdf_covers=_env_bool("CURIO_PDF_COVERS", True),
        profile=_env_bool("CURIO_PROFILE", False),
        slow_request_ms=_env_int("CURIO_SLOW_REQUEST_MS", 1000),
        slow_query_ms=_env_int("CURIO_SLOW_QUERY_MS", 300),
    )


# --- Constants --------------------------------------------------------------------------

MEDIA_TYPES: dict[str, dict[str, str]] = {
    "book": {"label": "Book", "plural": "Books", "icon": "bi-book", "creator": "Author"},
    "movie": {"label": "Movie", "plural": "Movies", "icon": "bi-film", "creator": "Director"},
    "tv": {"label": "TV Show", "plural": "TV Shows", "icon": "bi-tv", "creator": "Creator"},
    "song": {"label": "Song", "plural": "Songs", "icon": "bi-music-note-beamed", "creator": "Artist"},
    "album": {"label": "Album", "plural": "Albums", "icon": "bi-vinyl", "creator": "Artist"},
    "other": {"label": "Other", "plural": "Other interests", "icon": "bi-stars", "creator": "Creator"},
}

MEDIA_TYPE_KEYS: tuple[str, ...] = tuple(MEDIA_TYPES.keys())

# Square artwork (music) vs. portrait posters/covers (everything else).
SQUARE_ARTWORK_TYPES = frozenset({"song", "album"})

STATUSES: dict[str, str] = {
    "wishlist": "Wishlist",
    "in_progress": "In progress",
    "completed": "Completed",
}
STATUS_KEYS: tuple[str, ...] = tuple(STATUSES.keys())
DEFAULT_STATUS = "completed"

EXTERNAL_SOURCES: dict[str, str] = {
    "manual": "Added manually",
    "tmdb": "TMDB",
    "google_books": "Google Books",
    "itunes": "iTunes",
    "catalogue": "Curio catalogue",
    "community": "Curio community",
}

SORT_OPTIONS: dict[str, str] = {
    "recent": "Recently added",
    "title": "Title (A–Z)",
    "rating": "Highest rated",
    "year": "Newest release",
}

ITEMS_PER_PAGE = 24
MAX_TAGS_PER_ITEM = 20
MAX_GENRES_PER_ITEM = 12
MAX_KEYWORDS_PER_ITEM = 20
MAX_LABEL_LENGTH = 40  # longest single tag, genre or keyword


# --- Params -----------------------------------------------------------------------------
# Safe parsing of numeric request input (path ids, query numbers, form id lists).
#
# Two classes of input used to crash the app with HTTP 500:
#
# * integers larger than SQLite's 64-bit INTEGER (``/items/99999999999999999999``)
#   raise ``OverflowError`` inside the database driver;
# * Unicode "digits" such as ``²`` pass ``str.isdigit()`` but make ``int()`` raise
#   ``ValueError``.
#
# Every id or number that comes from the client goes through this module, so bad
# input becomes a 404 page or is simply ignored.

MAX_ID = 2**63 - 1  # largest value an SQLite INTEGER column can hold

# Path parameter for database ids: out-of-range values fail validation (shown as 404).
EntityId = Annotated[int, PathParam(ge=1, le=MAX_ID)]


def parse_int(value: object, *, minimum: int = 1, maximum: int = MAX_ID) -> int | None:
    """Parse a plain ASCII integer within ``[minimum, maximum]``; otherwise return ``None``."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isascii() or not text.isdigit():
        return None
    number = int(text)
    return number if minimum <= number <= maximum else None


def parse_id_list(values: Iterable[object]) -> list[int]:
    """Valid, de-duplicated ids from a list of raw form values (invalid entries are skipped)."""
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
    """Dependency that parses the request form once, so endpoints can stay synchronous.

    Synchronous endpoints run in FastAPI's thread pool, which keeps the blocking
    SQLAlchemy calls off the event loop.
    """
    return await request.form()


# --- Security ---------------------------------------------------------------------------
# Password hashing and token utilities.
#
# Passwords are hashed with PBKDF2-HMAC-SHA256 from the Python standard library
# (600,000 iterations, 16-byte random salt per password, OWASP 2023 guidance).
# Hashes are stored as ``pbkdf2_sha256$<iterations>$<salt>$<hash>`` so the
# work factor can be increased later without breaking existing accounts.

ALGORITHM = "pbkdf2_sha256"
DEFAULT_ITERATIONS = 600_000
SALT_BYTES = 16


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def hash_password(password: str, iterations: int = DEFAULT_ITERATIONS) -> str:
    """Return a salted PBKDF2 hash string for ``password``."""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{ALGORITHM}${iterations}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Check ``password`` against a stored hash using a constant-time comparison."""
    try:
        algorithm, iterations_text, salt_text, digest_text = stored_hash.split("$", 3)
        if algorithm != ALGORITHM:
            return False
        iterations = int(iterations_text)
        salt = _b64decode(salt_text)
        expected = _b64decode(digest_text)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def needs_rehash(stored_hash: str, iterations: int = DEFAULT_ITERATIONS) -> bool:
    """True when a hash was produced with an older (weaker) work factor."""
    try:
        algorithm, iterations_text, _, _ = stored_hash.split("$", 3)
        return algorithm != ALGORITHM or int(iterations_text) < iterations
    except ValueError:
        return True


def session_fingerprint(password_hash: str) -> str:
    """Short digest of the stored hash, kept in the session.

    When the password changes the fingerprint changes too, so every other
    session that was signed in with the old password stops being accepted.
    """
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:24]


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    """Hash used to equalise login timing when a username does not exist."""
    return hash_password(secrets.token_urlsafe(16))


def generate_token(nbytes: int = 18) -> str:
    """Unguessable URL-safe token (used for public share links)."""
    return secrets.token_urlsafe(nbytes)


# --- Csrf -------------------------------------------------------------------------------
# Cross-Site Request Forgery (CSRF) protection.
#
# A random token is stored in the signed session cookie. Every state-changing
# request must echo it back, either as a ``csrf_token`` form field or as an
# ``X-CSRF-Token`` header (used by JavaScript ``fetch`` calls).

SESSION_KEY = "csrf_token"
HEADER_NAME = "X-CSRF-Token"
FORM_FIELD = "csrf_token"


def get_csrf_token(request: Request) -> str:
    """Return the session's CSRF token, creating one if necessary."""
    if "session" not in request.scope:
        return ""
    token = request.session.get(SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        request.session[SESSION_KEY] = token
    return token


def rotate_csrf_token(request: Request) -> str:
    """Issue a fresh token (called after login/logout)."""
    token = secrets.token_urlsafe(32)
    request.session[SESSION_KEY] = token
    return token


async def verify_csrf(request: Request) -> None:
    """FastAPI dependency that rejects requests without a valid CSRF token."""
    expected = request.session.get(SESSION_KEY)
    supplied = request.headers.get(HEADER_NAME)

    if not supplied:
        content_type = request.headers.get("content-type", "")
        if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
            form = await request.form()  # Starlette caches the parsed form for the route
            value = form.get(FORM_FIELD)
            supplied = value if isinstance(value, str) else None

    if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your session expired or the form could not be verified. Please refresh the page and try again.",
        )


# --- Rate limit -------------------------------------------------------------------------
# Very small in-memory limiter for failed login attempts.
#
# It slows down password-guessing against a single account from a single client.
# State lives in process memory, so it resets on restart and is not shared
# between multiple server processes (documented limitation).

class LoginAttemptLimiter:
    def __init__(self, max_attempts: int = 5, window_seconds: int = 600, max_keys: int = 10_000) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_keys = max_keys  # bounds memory when many different usernames are tried
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def key(client_ip: str | None, identifier: str) -> str:
        return f"{client_ip or 'unknown'}|{identifier.strip().lower()}"

    def _prune(self, attempts: deque[float], now: float) -> None:
        while attempts and now - attempts[0] > self.window_seconds:
            attempts.popleft()

    def _prune_all(self, now: float) -> None:
        for key in list(self._failures):
            self._prune(self._failures[key], now)
            if not self._failures[key]:
                del self._failures[key]

    def is_blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            attempts = self._failures.get(key)
            if not attempts:
                return False
            self._prune(attempts, now)
            return len(attempts) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if key not in self._failures and len(self._failures) >= self.max_keys:
                self._prune_all(now)
                if len(self._failures) >= self.max_keys:  # still full: forget the stalest key
                    stalest = min(self._failures, key=lambda k: self._failures[k][-1])
                    del self._failures[stalest]
            attempts = self._failures.setdefault(key, deque())
            self._prune(attempts, now)
            attempts.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


login_limiter = LoginAttemptLimiter()


# --- Templating -------------------------------------------------------------------------

def _load_templates() -> Jinja2Templates:
    # Keep the original names so that Jinja extends, include and import still work.
    bundle = (TEMPLATES_DIR / "templates.html").read_text(encoding="utf-8")
    pages = {}
    for section in bundle.split("<!-- TEMPLATE: ")[1:]:
        name, body = section.split(" -->\n", 1)
        pages[name] = body.rstrip()
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.loader = DictLoader(pages)
    return templates


templates = _load_templates()
IMAGES = {
    name: base64.b64decode(data)
    for name, data in json.loads((STATIC_DIR / "img/images.json").read_text(encoding="utf-8")).items()
}

FLASH_KEY = "_flashes"


# --- Template filters and globals --------------------------------------------
def _format_date(value: datetime | None, fmt: str = "%d %b %Y") -> str:
    return value.strftime(fmt) if value else ""


def _media_meta(media_type: str | None) -> dict[str, str]:
    return MEDIA_TYPES.get(media_type or "other", MEDIA_TYPES["other"])


def query_string(params: dict[str, Any] | None = None, **overrides: Any) -> str:
    """Build ``?a=1&b=2`` from current filter values, dropping empty entries."""
    merged: dict[str, Any] = dict(params or {})
    merged.update(overrides)
    # Explicit checks: `v not in (None, "", False)` would also drop the number 0 (0 == False).
    clean = {k: v for k, v in merged.items() if v is not None and v is not False and v != "" and v != []}
    return f"?{urlencode(clean, doseq=True)}" if clean else ""


@lru_cache(maxsize=64)
def _content_hash(path: str, _modified_ns: int) -> str:
    return hashlib.sha256((STATIC_DIR / path).read_bytes()).hexdigest()[:12]


def static_url(path: str) -> str:
    """URL of a CSS/JS file with a content fingerprint: ``/static/css/curio.css?v=1a2b3c4d5e6f``.

    The fingerprint changes whenever the file does, so browsers may cache these
    files for a year without asking the server again (see ``CachedStaticFiles``).
    """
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
    media_meta=_media_meta,
    query_string=query_string,
    current_year=lambda: datetime.now().year,
)
templates.env.filters["datefmt"] = _format_date


# --- Flash messages ------------------------------------------------------------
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


# --- Rendering -----------------------------------------------------------------
def render(
    request: Request,
    template_name: str,
    context: dict[str, Any] | None = None,
    status_code: int = 200,
    *,
    fragment: bool = False,
) -> HTMLResponse:
    """Render a template with the shared context every page needs.

    ``fragment=True`` is for parts of a page fetched in the background: they don't
    show flash messages, so the messages are left for the next full page.
    """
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


# --- Errors -----------------------------------------------------------------------------
# Domain exceptions and global exception handlers.
#
# Browser requests receive friendly HTML error pages; ``/api`` requests receive
# JSON error bodies.

errors_logger = logging.getLogger("curio.errors")


# --- Domain exceptions -----------------------------------------------------------
class CurioError(Exception):
    """Base class for expected, user-facing errors raised by the service layer."""

    status_code = 400
    title = "Something went wrong"

    def __init__(self, message: str = "", field: str | None = None) -> None:
        super().__init__(message)
        self.message = message or self.title
        # Optional form field the error relates to (used to highlight inputs).
        self.field = field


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
    """Raised by auth dependencies when a page needs a signed-in user."""

    def __init__(self, next_url: str = "/dashboard") -> None:
        super().__init__("Login required")
        self.next_url = next_url


# --- Helpers ---------------------------------------------------------------------
ERROR_TITLES = {
    400: "Bad request",
    401: "Please log in",
    403: "Access denied",
    404: "Page not found",
    405: "Method not allowed",
    409: "Already exists",
    422: "Invalid input",
    500: "Unexpected error",
    502: "External service unavailable",
    503: "Service unavailable",
}
NOT_FOUND_MESSAGE = "We couldn't find the page you were looking for."


def wants_json(request: Request) -> bool:
    if request.url.path.startswith("/api/"):
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def _error_page(request: Request, status_code: int, message: str) -> Response:
    try:
        return render(
            request,
            "errors/error.html",
            {
                "status_code": status_code,
                "error_title": ERROR_TITLES.get(status_code, "Error"),
                "error_message": message,
            },
            status_code=status_code,
        )
    except Exception:  # pragma: no cover - last-resort fallback
        errors_logger.exception("Failed to render error page")
        return Response(f"{status_code} - {message}", status_code=status_code, media_type="text/plain")


def _respond(request: Request, status_code: int, message: str) -> Response:
    if wants_json(request):
        return JSONResponse({"detail": message}, status_code=status_code)
    return _error_page(request, status_code, message)


# --- Registration ----------------------------------------------------------------
def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(LoginRequired)
    async def handle_login_required(request: Request, exc: LoginRequired) -> Response:
        if wants_json(request):
            return JSONResponse({"detail": "Authentication required."}, status_code=401)
        return RedirectResponse(f"/login?next={quote(exc.next_url, safe='/')}", status_code=303)

    @app.exception_handler(CurioError)
    async def handle_curio_error(request: Request, exc: CurioError) -> Response:
        return _respond(request, exc.status_code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> Response:
        message = exc.detail if isinstance(exc.detail, str) else ERROR_TITLES.get(exc.status_code, "Error")
        if exc.status_code == 404 and message in ("Not Found", ERROR_TITLES[404]):
            message = NOT_FOUND_MESSAGE
        return _respond(request, exc.status_code, message)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
        errors = exc.errors()
        if wants_json(request):
            return JSONResponse({"detail": jsonable_encoder(errors)}, status_code=422)
        # A malformed or out-of-range path id (e.g. /items/abc) is effectively a missing page.
        if any(err.get("loc", [None])[0] == "path" for err in errors):
            return _error_page(request, 404, NOT_FOUND_MESSAGE)
        return _error_page(request, 400, "Some of the information sent was invalid. Please check the form and try again.")

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> Response:
        errors_logger.exception("Unhandled error while processing %s %s", request.method, request.url.path)
        return _respond(request, 500, "An unexpected error occurred. Please try again in a moment.")


# --- Forms ------------------------------------------------------------------------------

def _humanise(message: str) -> str:
    message = message.removeprefix("Value error, ").removeprefix("Assertion failed, ")
    return message[:1].upper() + message[1:] if message else "Invalid value"


def validation_errors(exc: ValidationError) -> dict[str, str]:
    """Map a Pydantic ``ValidationError`` to ``{field_name: message}``."""
    errors: dict[str, str] = {}
    for error in exc.errors():
        location = error.get("loc") or ()
        field = str(location[0]) if location else "__all__"
        errors.setdefault(field, _humanise(str(error.get("msg", ""))))
    return errors


def domain_error(exc: CurioError) -> dict[str, str]:
    """Map a service-layer error to a form error dictionary."""
    return {exc.field or "__all__": exc.message}


# --- Profiling --------------------------------------------------------------------------
# Lightweight request profiling: how long each request took and what the database did.
#
# * Every request is timed and its SQL statements are counted. This is cheap: one
#   context variable and two engine events.
# * With ``CURIO_PROFILE=true`` every request is logged, for example
#   ``GET /discover -> 200 in 41.2 ms (3 queries, 5.8 ms in the database)``, and the
#   response carries a ``Server-Timing`` header, which browser developer tools show
#   in the Network panel (select a request, then "Timing").
# * Requests slower than ``CURIO_SLOW_REQUEST_MS`` (default 1000) and SQL statements
#   slower than ``CURIO_SLOW_QUERY_MS`` (default 300) are always logged as
#   warnings, so slow pages show up in the console without turning profiling on.
#   Only the SQL text is logged, never the values sent with it.

profiling_logger = logging.getLogger("curio.perf")


@dataclass
class RequestStats:
    queries: int = 0
    db_seconds: float = 0.0


_current: ContextVar[RequestStats | None] = ContextVar("curio_request_stats", default=None)


def current_stats() -> RequestStats | None:
    """Statistics of the request being handled (``None`` outside a request)."""
    return _current.get()


_instrumented: set[int] = set()


def instrument_engine(engine: Engine, slow_query_ms: float) -> None:
    """Count and time every SQL statement; log the slow ones. Safe to call more than once."""
    if id(engine) in _instrumented:
        return
    _instrumented.add(id(engine))

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, _cursor, _statement, _parameters, _context, _executemany) -> None:
        conn.info.setdefault("curio_query_start", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        starts = conn.info.get("curio_query_start")
        if not starts:
            return
        elapsed = time.perf_counter() - starts.pop()
        stats = _current.get()
        if stats is not None:
            stats.queries += 1
            stats.db_seconds += elapsed
        if elapsed * 1000 >= slow_query_ms:
            profiling_logger.warning("Slow query (%.0f ms): %s", elapsed * 1000, " ".join(statement.split())[:300])


class ProfilingMiddleware:
    """Pure ASGI middleware that times each request (see the module docstring)."""

    def __init__(self, app: ASGIApp, *, enabled: bool, slow_request_ms: float) -> None:
        self.app = app
        self.enabled = enabled
        self.slow_request_ms = slow_request_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/static/"):
            await self.app(scope, receive, send)
            return

        stats = RequestStats()
        token = _current.set(stats)
        started = time.perf_counter()
        status = 0

        async def send_with_timing(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                if self.enabled:
                    app_ms = (time.perf_counter() - started) * 1000
                    MutableHeaders(scope=message).append(
                        "Server-Timing",
                        f'app;dur={app_ms:.1f}, db;dur={stats.db_seconds * 1000:.1f};desc="{stats.queries} queries"',
                    )
            await send(message)

        try:
            await self.app(scope, receive, send_with_timing)
        finally:
            _current.reset(token)
            total_ms = (time.perf_counter() - started) * 1000
            if self.enabled or total_ms >= self.slow_request_ms:
                level = logging.WARNING if total_ms >= self.slow_request_ms else logging.INFO
                profiling_logger.log(
                    level,
                    "%s %s -> %s in %.1f ms (%d queries, %.1f ms in the database)%s",
                    scope["method"], scope["path"], status, total_ms, stats.queries, stats.db_seconds * 1000,
                    "  [slow request]" if level == logging.WARNING else "",
                )


# --- Text utils -------------------------------------------------------------------------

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


def to_csv(values: Iterable[str]) -> str:
    return ",".join(v.replace(",", " ").strip() for v in values if v and v.strip())


def canonical_genres(values: Iterable[str] | str | None) -> list[str]:
    """Return lower-case canonical genres, splitting compound labels.

    ``"Sci-Fi & Fantasy"`` -> ``["science fiction", "fantasy"]``
    ``"Fiction / Science Fiction / General"`` -> ``["fiction", "science fiction"]``
    """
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
    """Very small keyword extractor: frequent non-stopword terms, in order of importance."""
    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    position = 0
    for text in texts:
        for match in _WORD_RE.finditer(strip_html(text).lower()):
            word = match.group(0).strip("'-")
            if word.endswith("'s"):
                word = word[:-2]
            if len(word) < 3 or word in STOPWORDS:
                continue
            counts[word] += 1
            first_seen.setdefault(word, position)
            position += 1
    ranked = sorted(counts, key=lambda w: (-counts[w], first_seen[w]))
    return ranked[:limit]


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
