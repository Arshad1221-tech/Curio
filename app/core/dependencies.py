"""FastAPI dependencies for authentication and session handling."""

from __future__ import annotations

import hmac

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.csrf import rotate_csrf_token
from app.core.errors import LoginRequired
from app.core.params import MAX_ID
from app.core.security import session_fingerprint
from app.database import get_db
from app.models import User

SESSION_USER_KEY = "user_id"
SESSION_AUTH_KEY = "auth"


def _session_is_current(request: Request, user: User) -> bool:
    """False when the password changed after this session was created."""
    stored = request.session.get(SESSION_AUTH_KEY)
    return isinstance(stored, str) and hmac.compare_digest(stored, session_fingerprint(user.password_hash))


def get_current_user_optional(request: Request, db: Session = Depends(get_db)) -> User | None:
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


def get_current_user(request: Request, user: User | None = Depends(get_current_user_optional)) -> User:
    """Require a signed-in user; anonymous visitors are sent to the login page."""
    if user is None:
        if request.method == "GET":
            next_url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        else:
            next_url = "/dashboard"
        raise LoginRequired(next_url)
    return user


def login_user(request: Request, user: User) -> None:
    """Start a fresh session for ``user`` (prevents session fixation)."""
    request.session.clear()
    request.session[SESSION_USER_KEY] = user.id
    request.session[SESSION_AUTH_KEY] = session_fingerprint(user.password_hash)
    rotate_csrf_token(request)
    request.state.user = user


def refresh_session_auth(request: Request, user: User) -> None:
    """Keep the *current* session valid after the user changes their own password."""
    request.session[SESSION_AUTH_KEY] = session_fingerprint(user.password_hash)


def logout_user(request: Request) -> None:
    request.session.clear()
    rotate_csrf_token(request)
    request.state.user = None
