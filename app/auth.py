"""Accounts: password security, sessions, CSRF protection and profile pages."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import metadata_sources
from app.database import DbSession
from app.models import Collection, Item, User
from app.schemas import PasswordChange, ProfileUpdate, UserCreate, UserOut
from app.utils import (
    ConflictError,
    CSRF_KEY,
    CurioError,
    flash,
    form_errors,
    LoginRequired,
    MAX_ID,
    redirect,
    render,
    safe_next_url,
)


# Password hashing
ALGORITHM = "pbkdf2_sha256"
DEFAULT_ITERATIONS = 600_000
SALT_BYTES = 16


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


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


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    """Hash used to equalise login timing when a username does not exist."""
    return hash_password(secrets.token_urlsafe(16))


# CSRF protection
async def verify_csrf(request: Request) -> None:
    """Reject requests without a valid CSRF token in the header or form."""
    expected = request.session.get(CSRF_KEY)
    supplied = request.headers.get("X-CSRF-Token")

    if not supplied:
        content_type = request.headers.get("content-type", "")
        if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
            form = await request.form()  # Starlette caches the parsed form for the route
            value = form.get("csrf_token")
            supplied = value if isinstance(value, str) else None

    if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
        raise HTTPException(
            status_code=403,
            detail="Your session expired or the form could not be verified. Please refresh the page and try again.",
        )


# Add to every route that changes data.
CSRF_PROTECTED = [Depends(verify_csrf)]


# Login throttling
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


# Sessions
SESSION_USER_KEY = "user_id"
SESSION_AUTH_KEY = "auth"


def session_fingerprint(password_hash: str) -> str:
    """Invalidate other sessions when the password hash changes."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:24]


def _session_is_current(request: Request, user: User) -> bool:
    """False when the password changed after this session was created."""
    stored = request.session.get(SESSION_AUTH_KEY)
    return isinstance(stored, str) and hmac.compare_digest(stored, session_fingerprint(user.password_hash))


def get_optional_user(request: Request, db: DbSession) -> User | None:
    """Return the signed-in user, or ``None`` for anonymous visitors."""
    user_id = request.session.get(SESSION_USER_KEY)
    user = db.get(User, user_id) if isinstance(user_id, int) and 0 < user_id <= MAX_ID else None
    if user is not None and not _session_is_current(request, user):
        user = None
    if user_id is not None and user is None:
        # The account was deleted or its password changed elsewhere: end this session.
        request.session.pop(SESSION_USER_KEY, None)
        request.session.pop(SESSION_AUTH_KEY, None)
    request.state.user = user
    return user


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


def get_current_user(request: Request, user: OptionalUser) -> User:
    """Require a signed-in user; anonymous visitors are sent to the login page."""
    if user is None:
        next_url = "/dashboard"
        if request.method == "GET":
            next_url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise LoginRequired(next_url)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def login_user(request: Request, user: User) -> None:
    """Start a fresh session for ``user`` (prevents session fixation)."""
    request.session.clear()  # also drops the CSRF token; the next page issues a new one
    request.session[SESSION_USER_KEY] = user.id
    request.session[SESSION_AUTH_KEY] = session_fingerprint(user.password_hash)
    request.state.user = user


def logout_user(request: Request) -> None:
    request.session.clear()
    request.state.user = None


# Accounts
def get_user_by_username(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.username) == username.strip().lower()))


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))


def register_user(db: Session, data: UserCreate) -> User:
    """Create a new account; raises ``ConflictError`` for duplicate username/email."""
    if get_user_by_username(db, data.username):
        raise ConflictError("That username is already taken.", field="username")
    if get_user_by_email(db, data.email):
        raise ConflictError("An account with that email already exists.", field="email")

    user = User(
        username=data.username,
        email=data.email,
        display_name=data.display_name,
        password_hash=hash_password(data.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:  # race condition between check and insert
        db.rollback()
        raise ConflictError("That username or email is already registered.") from exc
    db.refresh(user)
    return user


def authenticate(db: Session, identifier: str, password: str) -> User | None:
    """Return the user for a valid username/email + password, else ``None``."""
    user = get_user_by_email(db, identifier) if "@" in identifier else get_user_by_username(db, identifier)
    if user is None:
        verify_password(password, dummy_hash())  # equalise timing to avoid user enumeration
        return None
    if not verify_password(password, user.password_hash):
        return None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        db.commit()
    return user


def update_profile(db: Session, user: User, data: ProfileUpdate) -> None:
    existing = get_user_by_email(db, data.email)
    if existing is not None and existing.id != user.id:
        raise ConflictError("Another account already uses that email.", field="email")
    user.display_name = data.display_name
    user.email = data.email
    user.bio = data.bio
    db.commit()


def change_password(db: Session, user: User, data: PasswordChange) -> None:
    if not verify_password(data.current_password, user.password_hash):
        raise CurioError("Your current password is incorrect.", field="current_password")
    if data.current_password == data.new_password:
        raise CurioError("Choose a password different from your current one.", field="new_password")
    user.password_hash = hash_password(data.new_password)
    db.commit()


def delete_account(db: Session, user: User, password: str) -> None:
    """Permanently delete the account and all of its items, tags and collections."""
    if not verify_password(password, user.password_hash):
        raise CurioError("Password is incorrect; your account was not deleted.", field="delete_password")
    db.delete(user)
    db.commit()


def account_summary(db: Session, user: User) -> dict[str, int]:
    """Item, favourite and collection counts in one query."""
    items = select(func.count(Item.id)).where(Item.user_id == user.id)
    collections = select(func.count(Collection.id)).where(Collection.user_id == user.id)
    row = db.execute(
        select(
            items.scalar_subquery().label("item_count"),
            items.where(Item.is_favourite.is_(True)).scalar_subquery().label("favourite_count"),
            collections.scalar_subquery().label("collection_count"),
        )
    ).one()
    return dict(row._mapping)


# Sign-up and login pages
router = APIRouter(include_in_schema=False)
api_router = APIRouter()


@router.get("/")
def landing(request: Request, _user: OptionalUser) -> Response:
    """Landing page with the Curio name and tagline."""
    return render(request, "landing.html", {"active": "home"})


@router.get("/register")
def register_page(request: Request, user: OptionalUser) -> Response:
    if user:
        return redirect("/dashboard")
    return render(request, "auth.html", {"mode": "register", "values": {}, "errors": {}})


@router.post("/register", dependencies=CSRF_PROTECTED)
def submit_registration(
    request: Request,
    db: DbSession,
    _user: OptionalUser,
    username: str = Form(""),
    email: str = Form(""),
    display_name: str = Form(""),
    password: str = Form(""),
    confirm_password: str = Form(""),
) -> Response:
    values = {"username": username, "email": email, "display_name": display_name}
    try:
        user = register_user(db, UserCreate(**values, password=password, confirm_password=confirm_password))
    except (ValidationError, ConflictError) as exc:
        return render(request, "auth.html", {"mode": "register", "values": values, "errors": form_errors(exc)}, 400)

    login_user(request, user)
    flash(request, f"Welcome to Curio, {user.name}! Start by adding something you love.")
    return redirect("/dashboard")


@router.get("/login")
def login_page(request: Request, user: OptionalUser, next_url: str | None = Query(None, alias="next")) -> Response:
    if user:
        return redirect(safe_next_url(next_url))
    context = {"mode": "login", "values": {}, "errors": {}, "next_url": safe_next_url(next_url)}
    return render(request, "auth.html", context)


@router.post("/login", dependencies=CSRF_PROTECTED)
def submit_login(
    request: Request,
    db: DbSession,
    _user: OptionalUser,
    identifier: str = Form(""),
    password: str = Form(""),
    next_url: str = Form("", alias="next"),
) -> Response:
    destination = safe_next_url(next_url)

    def failed(message: str, status_code: int = 400) -> Response:
        context = {
            "mode": "login", "values": {"identifier": identifier},
            "errors": {"__all__": message}, "next_url": destination,
        }
        return render(request, "auth.html", context, status_code)

    if not identifier.strip() or not password:
        return failed("Enter your username or email and your password.")

    limiter_key = login_limiter.key(request.client.host if request.client else None, identifier)
    if login_limiter.is_blocked(limiter_key):
        return failed("Too many failed attempts. Please wait a few minutes and try again.", 429)

    user = authenticate(db, identifier, password)
    if user is None:
        login_limiter.record_failure(limiter_key)
        return failed("Incorrect username/email or password.")

    login_limiter.reset(limiter_key)
    login_user(request, user)
    flash(request, f"Welcome back, {user.name}!")
    return redirect(destination)


@router.post("/logout", dependencies=CSRF_PROTECTED)
def submit_logout(request: Request) -> Response:
    logout_user(request)
    flash(request, "You have been logged out. See you soon!", "info")
    return redirect("/")


# Profile pages
def _render_profile(request: Request, db: Session, user: User, status_code: int = 200, **extra: Any) -> Response:
    context: dict[str, Any] = {
        "active": "profile",
        "summary": account_summary(db, user),
        "values": {"display_name": user.display_name or "", "email": user.email, "bio": user.bio or ""},
        "profile_errors": {},
        "password_errors": {},
        "delete_errors": {},
        "sources": metadata_sources(),  # shown on the Settings tab
    }
    return render(request, "profile.html", context | extra, status_code)


@router.get("/profile")
def profile_page(request: Request, db: DbSession, user: CurrentUser) -> Response:
    return _render_profile(request, db, user)


@router.post("/profile", dependencies=CSRF_PROTECTED)
def submit_profile(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    display_name: str = Form(""),
    email: str = Form(""),
    bio: str = Form(""),
) -> Response:
    values = {"display_name": display_name, "email": email, "bio": bio}
    try:
        update_profile(db, user, ProfileUpdate(**values))
    except (ValidationError, CurioError) as exc:
        return _render_profile(request, db, user, 400, values=values, profile_errors=form_errors(exc))
    flash(request, "Your profile has been updated.")
    return redirect("/profile")


@router.post("/profile/password", dependencies=CSRF_PROTECTED)
def submit_password(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
) -> Response:
    try:
        data = PasswordChange(
            current_password=current_password, new_password=new_password, confirm_password=confirm_password
        )
        change_password(db, user, data)
    except (ValidationError, CurioError) as exc:
        return _render_profile(request, db, user, 400, password_errors=form_errors(exc))
    # Keep this session valid; every other session is now signed out.
    request.session[SESSION_AUTH_KEY] = session_fingerprint(user.password_hash)
    flash(request, "Your password has been changed. Any other signed-in devices have been logged out.")
    return redirect("/profile")


@router.post("/profile/delete", dependencies=CSRF_PROTECTED)
def submit_account_deletion(
    request: Request, db: DbSession, user: CurrentUser, delete_password: str = Form("")
) -> Response:
    try:
        delete_account(db, user, delete_password)
    except CurioError as exc:
        return _render_profile(request, db, user, 400, delete_errors=form_errors(exc))
    logout_user(request)
    flash(request, "Your account and all of its data have been permanently deleted.", "info")
    return redirect("/")


@api_router.get("/api/me", response_model=UserOut, tags=["profile"])
def read_current_user(user: CurrentUser) -> User:
    """Return the signed-in user's profile."""
    return user
