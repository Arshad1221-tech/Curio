from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.core.constants import MEDIA_TYPE_KEYS
from app.core.dependencies import get_current_user
from app.core.exceptions import validation_errors
from app.core.params import form_data, form_text
from app.core.security import verify_csrf
from app.core.templates import flash, query_string, redirect, render, safe_next_url
from app.database import get_db
from app.models import User
from app.recommendations import service as recommendations
from app.schemas.item import ItemIn
from app.schemas.recommendation import RecommendationListOut, RecommendationOut
from app.services import item_service, metadata_service


router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])

SAVE_FIELDS = (
    "media_type", "title", "creator", "release_year", "description", "genres", "keywords",
    "image_url", "external_source", "external_id", "external_url",
)


def _results_context(
    db: Session, user: User, media_type: str, online: bool, *, background: bool = False
) -> dict[str, object]:
    """Prepare full-page or background recommendation results."""
    selected_type = media_type if media_type in MEDIA_TYPE_KEYS else ""
    result = recommendations.get_recommendations(
        db, user, media_type=selected_type or None, include_online=online and not background
    )
    query = {"type": selected_type, "online": "1" if online else "0"}
    return {
        "result": result,
        "selected_type": selected_type,
        "online": online,
        "online_pending": online and background and result.library_size > 0,
        "query": query,
        # Saving a suggestion returns to the page, not to the background request's URL.
        "next_url": "/recommendations" + query_string(query),
    }


@router.get("/recommendations")
def recommendations_page(
    request: Request,
    media_type: str = Query("", alias="type"),
    online: bool = True,
    wait: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Show local picks immediately or wait for online results with wait=1."""
    context = _results_context(db, user, media_type, online, background=not wait)
    context.update(active="recommendations", tmdb_enabled=metadata_service.lookup_availability()["movie"])
    return render(request, "recommendations/index.html", context)


@router.get("/recommendations/results")
def recommendations_results(
    request: Request,
    media_type: str = Query("", alias="type"),
    online: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Just the results part of the Recommendations page (fetched in the background)."""
    context = _results_context(db, user, media_type, online)
    return render(request, "recommendations/_results.html", context, fragment=True)


@router.post("/recommendations/save", dependencies=[Depends(verify_csrf)])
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

    existing = item_service.find_duplicate(db, user, data.media_type, data.title, data.external_id)
    if existing:
        flash(request, f"“{existing.title}” is already in your library.", "info")
        return redirect(back)

    item = item_service.create_item(db, user, data)
    flash(request, f"“{item.title}” was added to your wishlist.")
    return redirect(back)


@api_router.get("", response_model=RecommendationListOut)
def api_recommendations(
    media_type: str = Query("", alias="type"),
    online: bool = True,
    limit: int = Query(24, ge=1, le=50),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RecommendationListOut:
    """Ranked recommendations for the signed-in user."""
    selected = media_type if media_type in MEDIA_TYPE_KEYS else None
    result = recommendations.get_recommendations(db, user, media_type=selected, include_online=online, limit=limit)
    return RecommendationListOut(
        cold_start=result.cold_start,
        library_size=result.library_size,
        online_used=result.online_used,
        online_errors=result.online_errors,
        recommendations=[RecommendationOut.from_recommendation(r) for r in result.recommendations],
    )
