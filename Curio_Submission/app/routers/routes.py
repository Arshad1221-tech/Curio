"""Session dependencies, HTML pages and JSON endpoints."""

from __future__ import annotations

import hmac
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.clients import clients
from app.core.core import (
    ConflictError,
    CurioError,
    domain_error,
    EntityId,
    flash,
    form_data,
    form_text,
    login_limiter,
    LoginRequired,
    MAX_ID,
    MEDIA_TYPE_KEYS,
    parse_id_list,
    parse_int,
    query_string,
    redirect,
    render,
    rotate_csrf_token,
    safe_next_url,
    session_fingerprint,
    validation_errors,
    verify_csrf,
)
from app.database import get_db
from app.models.models import Collection, Item, User
from app.schemas.schemas import (
    CollectionIn,
    CollectionOut,
    CoverOut,
    DashboardStatsOut,
    FavouriteOut,
    ItemIn,
    ItemOut,
    MetadataResult,
    MetadataSearchResponse,
    MetadataSourceStatus,
    PasswordChange,
    ProfileUpdate,
    RecommendationListOut,
    RecommendationOut,
    UserCreate,
    UserOut,
)
from app.services import recommendation, services
from app.services.recommendation import Recommendation
from app.services.services import ItemFilters


# --- Dependencies -----------------------------------------------------------------------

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


# --- Pages ------------------------------------------------------------------------------

pages_router = APIRouter(include_in_schema=False)


@pages_router.get("/", response_class=HTMLResponse)
def landing(request: Request, _user: User | None = Depends(get_current_user_optional)) -> HTMLResponse:
    """Landing page with the Curio name and tagline."""
    return render(request, "landing.html", {"active": "home"})


# --- Auth -------------------------------------------------------------------------------

auth_router = APIRouter(include_in_schema=False)


@auth_router.get("/register")
def register_page(request: Request, user: User | None = Depends(get_current_user_optional)) -> Response:
    if user:
        return redirect("/dashboard")
    return render(request, "auth/register.html", {"values": {}, "errors": {}})


@auth_router.post("/register", dependencies=[Depends(verify_csrf)])
def register(
    request: Request,
    username: str = Form(""),
    email: str = Form(""),
    display_name: str = Form(""),
    password: str = Form(""),
    confirm_password: str = Form(""),
    db: Session = Depends(get_db),
    _current: User | None = Depends(get_current_user_optional),
) -> Response:
    values = {"username": username, "email": email, "display_name": display_name}
    try:
        data = UserCreate(
            username=username,
            email=email,
            display_name=display_name,
            password=password,
            confirm_password=confirm_password,
        )
        user = services.register_user(db, data)
    except ValidationError as exc:
        return render(request, "auth/register.html", {"values": values, "errors": validation_errors(exc)}, 400)
    except ConflictError as exc:
        return render(request, "auth/register.html", {"values": values, "errors": domain_error(exc)}, 400)

    login_user(request, user)
    flash(request, f"Welcome to Curio, {user.name}! Start by adding something you love.")
    return redirect("/dashboard")


@auth_router.get("/login")
def login_page(
    request: Request,
    next_url: str | None = Query(None, alias="next"),
    user: User | None = Depends(get_current_user_optional),
) -> Response:
    if user:
        return redirect(safe_next_url(next_url))
    return render(request, "auth/login.html", {"values": {}, "errors": {}, "next_url": safe_next_url(next_url)})


@auth_router.post("/login", dependencies=[Depends(verify_csrf)])
def login(
    request: Request,
    identifier: str = Form(""),
    password: str = Form(""),
    next_url: str = Form("", alias="next"),
    db: Session = Depends(get_db),
    _current: User | None = Depends(get_current_user_optional),
) -> Response:
    destination = safe_next_url(next_url)
    context = {"values": {"identifier": identifier}, "next_url": destination}

    if not identifier.strip() or not password:
        context["errors"] = {"__all__": "Enter your username or email and your password."}
        return render(request, "auth/login.html", context, 400)

    limiter_key = login_limiter.key(request.client.host if request.client else None, identifier)
    if login_limiter.is_blocked(limiter_key):
        context["errors"] = {"__all__": "Too many failed attempts. Please wait a few minutes and try again."}
        return render(request, "auth/login.html", context, 429)

    user = services.authenticate(db, identifier, password)
    if user is None:
        login_limiter.record_failure(limiter_key)
        context["errors"] = {"__all__": "Incorrect username/email or password."}
        return render(request, "auth/login.html", context, 400)

    login_limiter.reset(limiter_key)
    login_user(request, user)
    flash(request, f"Welcome back, {user.name}!")
    return redirect(destination)


@auth_router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request) -> Response:
    logout_user(request)
    flash(request, "You have been logged out. See you soon!", "info")
    return redirect("/")


# --- Profile ----------------------------------------------------------------------------

profile_router = APIRouter(include_in_schema=False)
profile_api_router = APIRouter(prefix="/api", tags=["profile"])


def _render_profile(request: Request, db: Session, user: User, status_code: int = 200, **extra: Any) -> Response:
    context: dict[str, Any] = {
        "active": "profile",
        "summary": services.account_summary(db, user),
        "values": {"display_name": user.display_name or "", "email": user.email, "bio": user.bio or ""},
        "profile_errors": {},
        "password_errors": {},
        "delete_errors": {},
        "sources": clients.source_statuses(),  # shown on the Settings tab
    }
    context.update(extra)
    return render(request, "profile/profile.html", context, status_code)


@profile_router.get("/profile")
def profile_page(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    return _render_profile(request, db, user)


@profile_router.post("/profile", dependencies=[Depends(verify_csrf)])
def update_profile(
    request: Request,
    display_name: str = Form(""),
    email: str = Form(""),
    bio: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    values = {"display_name": display_name, "email": email, "bio": bio}
    try:
        services.update_profile(db, user, ProfileUpdate(display_name=display_name, email=email, bio=bio))
    except ValidationError as exc:
        return _render_profile(request, db, user, 400, values=values, profile_errors=validation_errors(exc))
    except CurioError as exc:
        return _render_profile(request, db, user, 400, values=values, profile_errors=domain_error(exc))
    flash(request, "Your profile has been updated.")
    return redirect("/profile")


@profile_router.post("/profile/password", dependencies=[Depends(verify_csrf)])
def change_password(
    request: Request,
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    try:
        data = PasswordChange(
            current_password=current_password, new_password=new_password, confirm_password=confirm_password
        )
        services.change_password(db, user, data)
    except ValidationError as exc:
        return _render_profile(request, db, user, 400, password_errors=validation_errors(exc))
    except CurioError as exc:
        return _render_profile(request, db, user, 400, password_errors=domain_error(exc))
    refresh_session_auth(request, user)
    flash(request, "Your password has been changed. Any other signed-in devices have been logged out.")
    return redirect("/profile")


@profile_router.post("/profile/delete", dependencies=[Depends(verify_csrf)])
def delete_account(
    request: Request,
    delete_password: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    try:
        services.delete_account(db, user, delete_password)
    except CurioError as exc:
        return _render_profile(request, db, user, 400, delete_errors=domain_error(exc))
    logout_user(request)
    flash(request, "Your account and all of its data have been permanently deleted.", "info")
    return redirect("/")


@profile_api_router.get("/me", response_model=UserOut)
def read_current_user(user: User = Depends(get_current_user)) -> User:
    """Return the signed-in user's profile."""
    return user


# --- Dashboard --------------------------------------------------------------------------

dashboard_router = APIRouter(include_in_schema=False)
dashboard_api_router = APIRouter(prefix="/api/stats", tags=["dashboard"])


@dashboard_router.get("/dashboard")
def dashboard(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    stats = services.get_dashboard_stats(db, user)
    suggestions = recommendation.get_recommendations(db, user, limit=4) if stats.total_items else None
    if suggestions:
        suggestions.recommendations = recommendation.with_known_covers(suggestions.recommendations)
    context = {
        "active": "dashboard",
        "stats": stats,
        "suggestions": suggestions,
        "recent": stats.recent_list,
        "in_progress": stats.in_progress,
        # Server-local date: Curio is designed to run on the user's own machine.
        "today": datetime.now().strftime("%A, %d %B %Y"),
    }
    return render(request, "dashboard.html", context)


@dashboard_api_router.get("", response_model=DashboardStatsOut)
def api_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> DashboardStatsOut:
    """Collection counts and personal statistics for the signed-in user."""
    return DashboardStatsOut.from_stats(services.get_dashboard_stats(db, user))


# --- Items ------------------------------------------------------------------------------

items_router = APIRouter(include_in_schema=False)
items_api_router = APIRouter(prefix="/api/items", tags=["items"])

ITEM_TEXT_FIELDS = (
    "media_type", "title", "creator", "release_year", "description", "genres", "tags", "keywords",
    "image_url", "external_source", "external_id", "external_url", "rating", "status", "notes",
)


@dataclass
class ItemFormData:
    values: dict[str, Any]
    collection_ids: list[int]


def read_item_form(form: FormData = Depends(form_data)) -> ItemFormData:
    """Collect the raw item form fields (kept as strings so the form can be re-displayed)."""
    values: dict[str, Any] = {name: form_text(form, name) for name in ITEM_TEXT_FIELDS}
    values["is_favourite"] = form_text(form, "is_favourite").strip().lower() in {"1", "true", "on", "yes"}
    return ItemFormData(values=values, collection_ids=parse_id_list(form.getlist("collection_ids")))


def _values_from_item(item: Item) -> dict[str, Any]:
    return {
        "media_type": item.media_type,
        "title": item.title,
        "creator": item.creator or "",
        "release_year": item.release_year or "",
        "description": item.description or "",
        "genres": ", ".join(item.genre_list),
        "tags": ", ".join(item.tag_names),
        "keywords": ", ".join(item.keyword_list),
        "image_url": item.image_url or "",
        "external_source": item.external_source,
        "external_id": item.external_id or "",
        "external_url": item.external_url or "",
        "rating": item.rating or "",
        "status": item.status,
        "notes": item.notes or "",
        "is_favourite": item.is_favourite,
    }


def _render_form(
    request: Request,
    db: Session,
    user: User,
    *,
    values: dict[str, Any],
    selected_collections: list[int],
    errors: dict[str, str] | None = None,
    item: Item | None = None,
    status_code: int = 200,
    collections: list[Collection] | None = None,
) -> Response:
    context = {
        "active": "items",
        "values": values,
        "errors": errors or {},
        "item": item,
        "editing": item is not None,
        "collections": collections if collections is not None else services.collection_overview(db, user),
        "selected_collections": set(selected_collections),
        "known_tags": [name for name, _ in services.tag_counts(db, user)],
        "lookup_unavailable": [t for t, ok in clients.lookup_availability().items() if not ok],
    }
    return render(request, "items/form.html", context, status_code)


# --- Library ---------------------------------------------------------------------
@items_router.get("/items")
def library(
    request: Request,
    q: str = "",
    media_type: str = Query("", alias="type"),
    tag: str = "",
    genre: str = "",
    status: str = "",
    favourites: str = "",
    rating: str = "",
    sort: str = "",
    page: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    filters = ItemFilters.from_params(
        q=q, media_type=media_type, tag=tag, genre=genre, status=status,
        favourites=favourites, rating=rating, sort=sort, page=page,
    )
    counts, genres = services.library_facets(db, user)
    context = {
        "active": "items",
        "filters": filters,
        "query": filters.as_query(),
        "result": services.list_items(db, user, filters, with_tags=False),
        "type_counts": counts,
        "library_total": sum(counts.values()),
        "tags": services.tag_counts(db, user),
        "genres": genres,
    }
    return render(request, "items/list.html", context)


# --- Create ----------------------------------------------------------------------
@items_router.get("/items/new")
def new_item_page(
    request: Request,
    media_type: str = Query("", alias="type"),
    collection: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    values = {"media_type": media_type if media_type in MEDIA_TYPE_KEYS else "book", "status": "completed"}
    collection_id = parse_int(collection)
    selected = [collection_id] if collection_id is not None else []
    return _render_form(request, db, user, values=values, selected_collections=selected)


@items_router.post("/items/new", dependencies=[Depends(verify_csrf)])
def create_item(
    request: Request,
    form: ItemFormData = Depends(read_item_form),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    try:
        data = ItemIn(**form.values)
    except ValidationError as exc:
        return _render_form(
            request, db, user, values=form.values, selected_collections=form.collection_ids,
            errors=validation_errors(exc), status_code=400,
        )
    duplicate = services.find_duplicate(db, user, data.media_type, data.title, data.external_id)
    item = services.create_item(db, user, data, form.collection_ids)
    if duplicate:
        flash(request, f"Added “{item.title}”. Note: you already had a similar item in your library.", "warning")
    else:
        flash(request, f"“{item.title}” was added to your library.")
    return redirect(f"/items/{item.id}")


# --- Read / update / delete ------------------------------------------------------
@items_router.get("/items/{item_id}")
def item_detail(
    request: Request, item_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    item = services.get_item_with_tags(db, user, item_id)
    collections = services.collection_overview(db, user, member_of=item.id)
    member_of = [c for c in collections if c.has_item]
    context = {
        "active": "items",
        "item": item,
        "collections": collections,
        "item_collections": member_of,
        "member_ids": {c.id for c in member_of},
    }
    return render(request, "items/detail.html", context)


@items_router.get("/items/{item_id}/edit")
def edit_item_page(
    request: Request, item_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    item = services.get_item_with_tags(db, user, item_id)
    collections = services.collection_overview(db, user, member_of=item.id)
    return _render_form(
        request, db, user, values=_values_from_item(item), item=item, collections=collections,
        selected_collections=[c.id for c in collections if c.has_item],
    )


@items_router.post("/items/{item_id}/edit", dependencies=[Depends(verify_csrf)])
def update_item(
    request: Request,
    item_id: EntityId,
    form: ItemFormData = Depends(read_item_form),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    item = services.get_item(db, user, item_id)
    try:
        data = ItemIn(**form.values)
    except ValidationError as exc:
        return _render_form(
            request, db, user, values=form.values, selected_collections=form.collection_ids,
            errors=validation_errors(exc), item=item, status_code=400,
        )
    item = services.update_item(db, user, item_id, data, form.collection_ids)
    flash(request, f"Your changes to “{item.title}” were saved.")
    return redirect(f"/items/{item.id}")


@items_router.post("/items/{item_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_item(
    request: Request, item_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    title = services.delete_item(db, user, item_id)
    flash(request, f"“{title}” was removed from your library.", "info")
    return redirect("/items")


@items_router.post("/items/{item_id}/collections", dependencies=[Depends(verify_csrf)])
def update_item_collections(
    request: Request,
    item_id: EntityId,
    form: FormData = Depends(form_data),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    ids = parse_id_list(form.getlist("collection_ids"))
    item = services.set_item_collections(db, user, item_id, ids)
    flash(request, f"Collections updated for “{item.title}”.")
    return redirect(f"/items/{item.id}")


# --- JSON API --------------------------------------------------------------------
@items_api_router.get("", response_model=list[ItemOut])
def api_list_items(
    q: str = "",
    media_type: str = Query("", alias="type"),
    tag: str = "",
    genre: str = "",
    status: str = "",
    favourites: str = "",
    rating: str = "",
    sort: str = "",
    page: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Item]:
    """List the signed-in user's items with optional search and filters."""
    filters = ItemFilters.from_params(
        q=q, media_type=media_type, tag=tag, genre=genre, status=status,
        favourites=favourites, rating=rating, sort=sort, page=page,
    )
    return services.list_items(db, user, filters).items


@items_api_router.get("/{item_id}", response_model=ItemOut)
def api_get_item(item_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Item:
    return services.get_item(db, user, item_id)


@items_api_router.post("/{item_id}/favourite", response_model=FavouriteOut, dependencies=[Depends(verify_csrf)])
def api_toggle_favourite(
    item_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> FavouriteOut:
    """Toggle the favourite flag (used by the heart buttons in the interface)."""
    item = services.toggle_favourite(db, user, item_id)
    return FavouriteOut(id=item.id, is_favourite=item.is_favourite)


@items_api_router.post("/{item_id}/cover", response_model=CoverOut, dependencies=[Depends(verify_csrf)])
def api_fill_cover(
    item_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> CoverOut:
    """Find and save cover art for an item that has none (called by the page as covers load)."""
    item = services.ensure_item_cover(db, user, item_id)
    return CoverOut(image_url=item.image_url)


# --- Collections ------------------------------------------------------------------------

collections_router = APIRouter(include_in_schema=False)
collections_api_router = APIRouter(prefix="/api/collections", tags=["collections"])


def _render_list(request: Request, db: Session, user: User, status_code: int = 200, **extra) -> Response:
    collections = services.list_collections(db, user)
    context = {
        "active": "collections",
        "collections": collections,
        # Lets the create form warn about a duplicate name before it is sent.
        "taken_names": [c.name for c in collections],
        "values": {},
        "errors": {},
        "open_create": False,
    }
    context.update(extra)
    return render(request, "collections/list.html", context, status_code)


def _render_detail(
    request: Request,
    db: Session,
    user: User,
    collection: Collection,
    *,
    media_type: str = "",
    sort: str = "",
    page: str = "",
    status_code: int = 200,
    **extra,
) -> Response:
    filters = ItemFilters.from_params(media_type=media_type, sort=sort or "title", page=page, collection_id=collection.id)
    result = services.list_items(db, user, filters, with_tags=False)
    context = {
        "active": "collections",
        "collection": collection,
        "filters": filters,
        "query": filters.as_query(),
        "result": result,
        "available_items": services.items_not_in_collection(db, user, collection),
        "values": {"name": collection.name, "description": collection.description or ""},
        "errors": {},
        "open_edit": False,
        "share_url": str(request.base_url).rstrip("/") + f"/shared/{collection.share_token}"
        if collection.share_token
        else None,
    }
    context.update(extra)
    return render(request, "collections/detail.html", context, status_code)


@collections_router.get("/collections")
def collections_page(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    return _render_list(request, db, user)


@collections_router.post("/collections", dependencies=[Depends(verify_csrf)])
def create_collection(
    request: Request,
    name: str = Form(""),
    description: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    values = {"name": name, "description": description}
    try:
        collection = services.create_collection(db, user, CollectionIn(name=name, description=description))
    except ValidationError as exc:
        return _render_list(request, db, user, 400, values=values, errors=validation_errors(exc), open_create=True)
    except ConflictError as exc:
        return _render_list(request, db, user, 400, values=values, errors=domain_error(exc), open_create=True)
    flash(request, f"Collection “{collection.name}” created. Add some items to it!")
    return redirect(f"/collections/{collection.id}")


@collections_router.get("/collections/{collection_id}")
def collection_detail(
    request: Request,
    collection_id: EntityId,
    media_type: str = Query("", alias="type"),
    sort: str = "",
    page: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    # The header shows the item count and a cover mosaic; both come with the collection in one query.
    collection = services.get_collection_summary(db, user, collection_id)
    return _render_detail(request, db, user, collection, media_type=media_type, sort=sort, page=page)


@collections_router.post("/collections/{collection_id}/edit", dependencies=[Depends(verify_csrf)])
def edit_collection(
    request: Request,
    collection_id: EntityId,
    name: str = Form(""),
    description: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    collection = services.get_collection_summary(db, user, collection_id)
    values = {"name": name, "description": description}
    try:
        collection = services.update_collection(
            db, user, collection_id, CollectionIn(name=name, description=description)
        )
    except ValidationError as exc:
        return _render_detail(request, db, user, collection, status_code=400, values=values,
                              errors=validation_errors(exc), open_edit=True)
    except ConflictError as exc:
        return _render_detail(request, db, user, collection, status_code=400, values=values,
                              errors=domain_error(exc), open_edit=True)
    flash(request, "Collection updated.")
    return redirect(f"/collections/{collection.id}")


@collections_router.post("/collections/{collection_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_collection(
    request: Request, collection_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    name = services.delete_collection(db, user, collection_id)
    flash(request, f"Collection “{name}” was deleted. Its items are still in your library.", "info")
    return redirect("/collections")


@collections_router.post("/collections/{collection_id}/items", dependencies=[Depends(verify_csrf)])
def add_items_to_collection(
    request: Request,
    collection_id: EntityId,
    form: FormData = Depends(form_data),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    result = services.add_items(db, user, collection_id, parse_id_list(form.getlist("item_ids")))
    message, category = result.message(services.get_collection(db, user, collection_id).name)
    flash(request, message, category)
    return redirect(f"/collections/{collection_id}")


@collections_router.post("/collections/{collection_id}/items/{item_id}/remove", dependencies=[Depends(verify_csrf)])
def remove_item_from_collection(
    request: Request,
    collection_id: EntityId,
    item_id: EntityId,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    title = services.remove_item(db, user, collection_id, item_id)
    flash(request, f"Removed “{title}” from this collection.", "info")
    return redirect(f"/collections/{collection_id}")


# --- JSON API --------------------------------------------------------------------
@collections_api_router.get("", response_model=list[CollectionOut])
def api_list_collections(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[Collection]:
    """List the signed-in user's collections."""
    return services.list_collections(db, user)


# --- Metadata ---------------------------------------------------------------------------
# JSON endpoints that proxy TMDB, Google Books and iTunes lookups.
#
# Requests go through the server so API keys never reach the browser.

metadata_router = APIRouter(prefix="/api/metadata", tags=["metadata"])


@metadata_router.get("/sources", response_model=list[MetadataSourceStatus])
def list_sources(_user: User = Depends(get_current_user)) -> list[MetadataSourceStatus]:
    """Which metadata providers are configured."""
    return clients.source_statuses()


@metadata_router.get("/search", response_model=MetadataSearchResponse)
def search_metadata(
    media_type: str = Query(..., alias="type", description="book, movie, tv, song or album"),
    q: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(10, ge=1, le=20),
    _user: User = Depends(get_current_user),
) -> MetadataSearchResponse:
    """Search the provider that matches ``type`` and return normalised results."""
    if media_type not in MEDIA_TYPE_KEYS or media_type not in clients.SOURCE_FOR_TYPE:
        raise CurioError("Online lookup isn't available for this type.")
    results = clients.search(media_type, q, limit)
    return MetadataSearchResponse(
        source=clients.SOURCE_FOR_TYPE[media_type],  # type: ignore[arg-type]
        query=q,
        results=results,
    )


@metadata_router.get("/cover", response_model=CoverOut)
def find_cover(
    media_type: str = Query(..., alias="type"),
    title: str = Query(..., min_length=1, max_length=255),
    creator: str = Query("", max_length=255),
    year: str = Query("", max_length=4),
    _user: User = Depends(get_current_user),
) -> CoverOut:
    """Cover art for a title that is not in the library (e.g. a recommendation)."""
    return CoverOut(image_url=services.find_cover(media_type, title, creator or None, parse_int(year, maximum=2100)))


@metadata_router.get("/details", response_model=MetadataResult)
def metadata_details(
    media_type: str = Query(..., alias="type"),
    source: str = Query(...),
    external_id: str = Query(..., alias="id", max_length=64),
    _user: User = Depends(get_current_user),
) -> MetadataResult:
    """Full details (director/creator, genres, keywords) for one result."""
    return clients.details(media_type, source, external_id)


# --- Recommendations --------------------------------------------------------------------

recommendations_router = APIRouter(include_in_schema=False)
recommendations_api_router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])

SAVE_FIELDS = (
    "media_type", "title", "creator", "release_year", "description", "genres", "keywords",
    "image_url", "external_source", "external_id", "external_url",
)


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "on", "yes"}


def _results_context(
    db: Session, user: User, selected_type: str, include_online: bool
) -> dict[str, object]:
    """What the results part of the Recommendations page needs (full page and background update)."""
    result = recommendation.get_recommendations(
        db, user, media_type=selected_type or None, include_online=include_online
    )
    result.recommendations = recommendation.with_known_covers(result.recommendations)
    query = {"type": selected_type, "online": "1" if include_online else ""}
    return {
        "result": result,
        "selected_type": selected_type,
        "online": include_online,
        "online_merged": include_online,  # the results include online suggestions
        "query": query,
        # Saving a suggestion returns to the page, not to the background request's URL.
        "next_url": "/recommendations" + query_string(query),
    }


@recommendations_router.get("/recommendations")
def recommendations_page(
    request: Request,
    media_type: str = Query("", alias="type"),
    online: str = "",
    wait: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Personal recommendations.

    Online suggestions mean waiting for TMDB, Google Books and iTunes, so by
    default the page is sent straight away with the catalogue and community
    matches, and the browser then fetches ``/recommendations/results`` with the
    online ones merged in. ``wait=1`` (the link offered when JavaScript is off)
    renders everything in one go instead.
    """
    selected_type = media_type if media_type in MEDIA_TYPE_KEYS else ""
    wants_online = _truthy(online)
    in_background = wants_online and not _truthy(wait)
    context = _results_context(db, user, selected_type, include_online=wants_online and not in_background)
    statuses = clients.source_statuses()
    context.update(
        active="recommendations",
        online=wants_online,
        online_pending=in_background and context["result"].library_size > 0,
        query={"type": selected_type, "online": "1" if wants_online else ""},
        tmdb_enabled=any(s.key == "tmdb" and s.enabled for s in statuses),
    )
    context["next_url"] = "/recommendations" + query_string(context["query"])
    return render(request, "recommendations/index.html", context)


@recommendations_router.get("/recommendations/results")
def recommendations_results(
    request: Request,
    media_type: str = Query("", alias="type"),
    online: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Just the results part of the Recommendations page (fetched in the background)."""
    selected_type = media_type if media_type in MEDIA_TYPE_KEYS else ""
    context = _results_context(db, user, selected_type, include_online=_truthy(online))
    return render(request, "recommendations/_results.html", context, fragment=True)


DISCOVER_TYPES = ("book", "movie", "tv", "song", "album")


def _unique(recommendations: list[Recommendation]) -> list[Recommendation]:
    """Drop repeated titles (the same title can be both a personal and a popular pick)."""
    seen: set[tuple[str, str]] = set()
    unique: list[Recommendation] = []
    for rec in recommendations:
        key = (rec.item.media_type, rec.item.title.casefold())
        if key not in seen:
            seen.add(key)
            unique.append(rec)
    return unique


@recommendations_router.get("/discover")
def discover_page(
    request: Request,
    genre: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Browse popular picks, media types and genres, and search the online providers."""
    personal = recommendation.get_recommendations(db, user, limit=48)
    personal.recommendations = recommendation.with_known_covers(personal.recommendations)
    picks = recommendation.with_known_covers(recommendation.popular_picks(db, user, limit=12))
    pool = _unique([*personal.recommendations, *picks])

    genre_counts = Counter(name for rec in pool for name in rec.item.genres)
    wanted = genre.strip()[:60]
    # Match the genre case-insensitively but display it as the catalogue spells it.
    selected_genre = next((name for name in genre_counts if name.casefold() == wanted.casefold()), wanted)
    genre_results = [
        rec for rec in pool if selected_genre and selected_genre.casefold() in {g.casefold() for g in rec.item.genres}
    ]
    rows = [(media_type, [rec for rec in personal.recommendations if rec.item.media_type == media_type][:10])
            for media_type in DISCOVER_TYPES]

    context = {
        "active": "discover",
        "personal": personal,
        "picks": picks,
        "rows": [(media_type, recs) for media_type, recs in rows if recs],
        "genres": [name for name, _ in genre_counts.most_common(16)],
        "selected_genre": selected_genre,
        "genre_results": genre_results,
        "lookup_unavailable": [t for t, ok in clients.lookup_availability().items() if not ok],
    }
    return render(request, "discover/index.html", context)


@recommendations_router.post("/recommendations/save", dependencies=[Depends(verify_csrf)])
def save_recommendation(
    request: Request,
    form: FormData = Depends(form_data),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Add a recommended title to the library as a wishlist item."""
    values = {name: form_text(form, name) for name in SAVE_FIELDS}
    values["status"] = "wishlist"
    back = safe_next_url(form_text(form, "next"), "/recommendations")
    try:
        data = ItemIn(**values)
    except ValidationError as exc:
        first_error = next(iter(validation_errors(exc).values()), "Invalid recommendation data.")
        flash(request, f"Couldn't save that suggestion: {first_error}", "danger")
        return redirect(back)

    existing = services.find_duplicate(db, user, data.media_type, data.title, data.external_id)
    if existing:
        flash(request, f"“{existing.title}” is already in your library.", "info")
        return redirect(back)

    item = services.create_item(db, user, data)
    flash(request, f"“{item.title}” was added to your wishlist.")
    return redirect(back)


@recommendations_api_router.get("", response_model=RecommendationListOut)
def api_recommendations(
    media_type: str = Query("", alias="type"),
    online: bool = False,
    limit: int = Query(24, ge=1, le=50),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RecommendationListOut:
    """Ranked recommendations for the signed-in user."""
    selected = media_type if media_type in MEDIA_TYPE_KEYS else None
    result = recommendation.get_recommendations(db, user, media_type=selected, include_online=online, limit=limit)
    return RecommendationListOut(
        cold_start=result.cold_start,
        library_size=result.library_size,
        online_used=result.online_used,
        online_errors=result.online_errors,
        recommendations=[RecommendationOut.from_recommendation(r) for r in result.recommendations],
    )


# --- Sharing ----------------------------------------------------------------------------

sharing_router = APIRouter(include_in_schema=False)

NO_INDEX = {"X-Robots-Tag": "noindex, nofollow"}


@sharing_router.post("/collections/{collection_id}/share", dependencies=[Depends(verify_csrf)])
def share_collection(
    request: Request, collection_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    collection = services.enable_sharing(db, user, collection_id)
    flash(request, f"Sharing is on for “{collection.name}”. Copy the link below to share it.")
    return redirect(f"/collections/{collection.id}")


@sharing_router.post("/collections/{collection_id}/unshare", dependencies=[Depends(verify_csrf)])
def unshare_collection(
    request: Request, collection_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    collection = services.disable_sharing(db, user, collection_id)
    flash(request, f"Sharing is off for “{collection.name}”. The old link no longer works.", "info")
    return redirect(f"/collections/{collection.id}")


@sharing_router.get("/shared/{token}")
def shared_collection_page(
    request: Request,
    token: str,
    db: Session = Depends(get_db),
    _viewer: User | None = Depends(get_current_user_optional),
) -> Response:
    """Public, read-only view of a shared collection (no login required)."""
    collection = services.get_shared_collection(db, token)
    context = {
        "collection": collection,
        "items": services.sorted_items(collection),
        "owner_name": collection.owner.name,
        "token": token,
    }
    response = render(request, "shared/collection.html", context)
    response.headers.update(NO_INDEX)
    return response


@sharing_router.get("/shared/{token}/export.pdf")
def shared_collection_pdf(token: str, db: Session = Depends(get_db)) -> Response:
    """PDF of a shared collection; personal notes and tags are never included."""
    collection = services.get_shared_collection(db, token)
    pdf = services.build_items_pdf(
        title=collection.name,
        description=collection.description,
        owner_name=collection.owner.name,
        items=services.sorted_items(collection),
        include_private=False,
        empty_message="This collection doesn't contain any items yet.",
        kind="Shared collection",
    )
    filename = services.safe_filename(collection.name)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', **NO_INDEX},
    )


# --- Export -----------------------------------------------------------------------------

export_router = APIRouter(tags=["export"])


def _pdf_response(pdf: bytes, filename: str) -> Response:
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@export_router.get("/collections/{collection_id}/export.pdf", response_class=Response)
def export_collection(
    collection_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    """Download one collection as a PDF (includes your notes and tags)."""
    collection = services.get_collection_with_items(db, user, collection_id)
    pdf = services.build_items_pdf(
        title=collection.name,
        description=collection.description,
        owner_name=user.name,
        items=services.sorted_items(collection),
        empty_message="This collection doesn't contain any items yet.",
    )
    return _pdf_response(pdf, services.safe_filename(collection.name))


@export_router.get("/export/library.pdf", response_class=Response)
def export_library(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    """Download the whole library as a PDF."""
    pdf = services.build_items_pdf(
        title=f"{user.name}'s library",
        description="Every book, film, show, song and album in your Curio library.",
        owner_name=user.name,
        items=services.all_items(db, user),
        empty_message="Your library is empty. Add something you love and export again.",
        kind="Library",
        accent="library",
    )
    return _pdf_response(pdf, services.safe_filename(f"{user.username}-library", "library"))


ROUTERS = (
    pages_router,
    auth_router,
    profile_router,
    profile_api_router,
    dashboard_router,
    dashboard_api_router,
    items_router,
    items_api_router,
    collections_router,
    collections_api_router,
    metadata_router,
    recommendations_router,
    recommendations_api_router,
    sharing_router,
    export_router,
)
