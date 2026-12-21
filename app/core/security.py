from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from functools import lru_cache

from fastapi import HTTPException, Request, status


# Password hashing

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
    """Invalidate other sessions when the password hash changes."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:24]


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    """Hash used to equalise login timing when a username does not exist."""
    return hash_password(secrets.token_urlsafe(16))


def generate_token(nbytes: int = 18) -> str:
    """Unguessable URL-safe token (used for public share links)."""
    return secrets.token_urlsafe(nbytes)


# CSRF protection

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
