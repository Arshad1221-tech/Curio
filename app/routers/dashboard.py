from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.core.templates import render
from app.database import get_db
from app.models import User
from app.recommendations import service as recommendations
from app.schemas.stats import DashboardStatsOut
from app.services import dashboard_service


router = APIRouter(include_in_schema=False)
api_router = APIRouter(prefix="/api/stats", tags=["dashboard"])


@router.get("/dashboard")
def dashboard(
    request: Request, suggestions_only: bool = False,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
) -> Response:
    if suggestions_only:
        suggestions = recommendations.get_recommendations(db, user, limit=4)
        return render(request, "dashboard/_suggestions.html", {"suggestions": suggestions}, fragment=True)
    stats = dashboard_service.get_dashboard_stats(db, user)
    suggestions = recommendations.get_recommendations(db, user, limit=4, include_online=False) if stats.total_items else None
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


@api_router.get("", response_model=DashboardStatsOut)
def api_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> DashboardStatsOut:
    """Collection counts and personal statistics for the signed-in user."""
    return DashboardStatsOut.from_stats(dashboard_service.get_dashboard_stats(db, user))
