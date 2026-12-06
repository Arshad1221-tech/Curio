"""Personalised recommendations ("Discover") page and JSON endpoint."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.core.constants import MEDIA_TYPE_KEYS
from app.core.csrf import verify_csrf
from app.core.dependencies import get_current_user
from app.core.forms import validation_errors
from app.core.params import form_data, form_text
from app.core.templating import flash, query_string, redirect, render, safe_next_url
from app.database import get_db
from app.models import User
from app.schemas.item import ItemIn
from app.schemas.recommendation import RecommendationListOut, RecommendationOut
from app.services import item_service, metadata_service, recommendation_service
from app.services.recommendation_engine import Recommendation

router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])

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
    result = recommendation_service.get_recommendations(
        db, user, media_type=selected_type or None, include_online=include_online
    )
    result.recommendations = recommendation_service.with_known_covers(result.recommendations)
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


@router.get("/recommendations")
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
    statuses = metadata_service.source_statuses()
    context.update(
        active="recommendations",
        online=wants_online,
        online_pending=in_background and context["result"].library_size > 0,
        query={"type": selected_type, "online": "1" if wants_online else ""},
        tmdb_enabled=any(s.key == "tmdb" and s.enabled for s in statuses),
    )
    context["next_url"] = "/recommendations" + query_string(context["query"])
    return render(request, "recommendations/index.html", context)


@router.get("/recommendations/results")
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


@router.get("/discover")
def discover_page(
    request: Request,
    genre: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Browse popular picks, media types and genres, and search the online providers."""
    personal = recommendation_service.get_recommendations(db, user, limit=48)
    personal.recommendations = recommendation_service.with_known_covers(personal.recommendations)
    picks = recommendation_service.with_known_covers(recommendation_service.popular_picks(db, user, limit=12))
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
        "lookup_unavailable": [t for t, ok in metadata_service.lookup_availability().items() if not ok],
    }
    return render(request, "discover/index.html", context)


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
    online: bool = False,
    limit: int = Query(24, ge=1, le=50),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RecommendationListOut:
    """Ranked recommendations for the signed-in user."""
    selected = media_type if media_type in MEDIA_TYPE_KEYS else None
    result = recommendation_service.get_recommendations(db, user, media_type=selected, include_online=online, limit=limit)
    return RecommendationListOut(
        cold_start=result.cold_start,
        library_size=result.library_size,
        online_used=result.online_used,
        online_errors=result.online_errors,
        recommendations=[RecommendationOut.from_recommendation(r) for r in result.recommendations],
    )
