from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.core.templates import query_string, render
from app.database import get_db
from app.models import User
from app.recommendations import service as recommendations
from app.recommendations.engine import Recommendation
from app.services import metadata_service


router = APIRouter(include_in_schema=False)


DISCOVER_TYPES = ("book", "movie", "tv", "song", "album")


def _unique(recommendations: list[Recommendation]) -> list[Recommendation]:
    """Deduplicate personal and starter picks."""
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
    suggestions_only: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Browse popular picks, media types and genres, and search the online providers."""
    personal = recommendations.get_recommendations(db, user, limit=48, include_online=suggestions_only)
    picks = recommendations.with_known_covers(recommendations.popular_picks(db, user, limit=12))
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
        "next_url": "/discover" + query_string({"genre": wanted}),
    }
    if suggestions_only:
        return render(request, "discover/_suggestions.html", context, fragment=True)
    context["lookup_unavailable"] = [t for t, ok in metadata_service.lookup_availability().items() if not ok]
    return render(request, "discover/index.html", context)
