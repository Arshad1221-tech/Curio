"""Dashboard statistics, chart data and the overview page."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import CurrentUser
from app.config import MEDIA_TYPES, STATUSES
from app.database import DbSession
from app.library import collection_overview
from app.models import Collection, Item, item_tags, Tag, User, utcnow
from app.recommendations import get_recommendations
from app.schemas import DashboardStatsOut
from app.utils import render, split_csv


# Chart maths
def axis_ticks(max_value: int) -> list[int]:
    """Return integer ticks covering zero through max_value."""
    if max_value <= 0:
        return [0, 1]
    if max_value <= 4:
        return list(range(max_value + 1))
    options: list[tuple[int, int, int]] = []  # (axis top, intervals, step)
    for intervals in (3, 4, 5):
        raw = max_value / intervals
        magnitude = 10 ** math.floor(math.log10(raw))
        step = next(
            int(m * magnitude) for m in (1, 2, 2.5, 5, 10)
            if m * magnitude >= raw and float(m * magnitude).is_integer()
        )
        options.append((step * intervals, intervals, step))
    _, intervals, step = min(options)  # the axis that wastes the least space
    return [step * i for i in range(intervals + 1)]


def percentages(values: Sequence[int]) -> list[int]:
    """Round shares to whole percentages that sum to 100."""
    total = sum(values)
    if total <= 0:
        return [0] * len(values)
    raw = [value * 100 / total for value in values]
    shares = [math.floor(r) for r in raw]
    by_remainder = sorted(range(len(values)), key=lambda i: raw[i] - shares[i], reverse=True)
    for index in by_remainder[:100 - sum(shares)]:
        shares[index] += 1
    return shares


def share_of(part: int, whole: int) -> int:
    """Rounded percentage of ``part`` in ``whole`` (0 when the whole is empty)."""
    return round(100 * part / whole) if whole > 0 else 0


# Statistics
ACTIVITY_MONTHS = 6
RECENT_LIMIT = 12
IN_PROGRESS_LIMIT = 6
TOP_RATED_LIMIT = 5


@dataclass(frozen=True)
class Segment:
    """One part of a whole (a media type or a status) with its share of the total."""

    key: str
    label: str
    count: int
    share: int  # whole-number percentage; all shares of one whole add up to 100


@dataclass(frozen=True)
class MonthBucket:
    key: str  # "2026-11"
    label: str  # "Nov"
    long_label: str  # "November 2026"
    count: int
    is_current: bool


@dataclass
class DashboardStats:
    total_items: int
    type_counts: dict[str, int]
    type_segments: list[Segment]
    favourites_count: int
    rated_count: int
    average_rating: float | None
    collections_count: int
    shared_collections_count: int
    tags_count: int
    added_last_30_days: int
    added_this_month: int
    status_counts: dict[str, int]
    status_rows: list[Segment]  # all statuses (list beside the bar)
    status_segments: list[Segment]  # non-empty statuses (the bar itself)
    rating_distribution: dict[int, int]
    top_genres: list[tuple[str, int]]
    top_tags: list[tuple[str, int]]
    activity: list[MonthBucket]
    activity_ticks: list[int]
    collections_overview: list[tuple[Collection, int]]
    recent_items: list[Item]  # newest first
    top_rated: list[Item]
    in_progress: list[Item]  # newest first

    @property
    def favourite_share(self) -> int:
        return share_of(self.favourites_count, self.total_items)

    @property
    def rated_share(self) -> int:
        return share_of(self.rated_count, self.total_items)

    @property
    def completed_share(self) -> int:
        return share_of(self.status_counts["completed"], self.total_items)

    @property
    def max_genre_count(self) -> int:
        return max((count for _, count in self.top_genres), default=1)

    @property
    def max_rating_count(self) -> int:
        return max(self.rating_distribution.values()) or 1

    @property
    def max_collection_count(self) -> int:
        return max((count for _, count in self.collections_overview), default=0) or 1

    @property
    def activity_top(self) -> int:
        return self.activity_ticks[-1]


def _segments(labels: dict[str, str], counts: dict[str, int]) -> list[Segment]:
    """Every part in a fixed order (so each part keeps its colour), zeros included."""
    shares = percentages([counts[key] for key in labels])
    return [Segment(key, label, counts[key], share) for (key, label), share in zip(labels.items(), shares, strict=True)]


def _activity(created: Iterable[datetime], now: datetime) -> list[MonthBucket]:
    """Items added per month, oldest month first."""
    counts = Counter((timestamp.year, timestamp.month) for timestamp in created)
    buckets = []
    for months_ago in reversed(range(ACTIVITY_MONTHS)):
        year, month = divmod(now.year * 12 + now.month - 1 - months_ago, 12)
        first = datetime(year, month + 1, 1)
        buckets.append(
            MonthBucket(
                key=f"{first:%Y-%m}",
                label=f"{first:%b}",
                long_label=f"{first:%B %Y}",
                count=counts[(first.year, first.month)],
                is_current=months_ago == 0,
            )
        )
    return buckets


def _tag_counts(db: Session, user: User) -> list[tuple[str, int]]:
    """Every tag of the user with its number of items (unused tags included, with 0)."""
    stmt = (
        select(Tag.name, func.count(item_tags.c.item_id))
        .outerjoin(item_tags, item_tags.c.tag_id == Tag.id)
        .where(Tag.user_id == user.id)
        .group_by(Tag.id, Tag.name)
    )
    return sorted(db.execute(stmt).all(), key=lambda pair: (-pair[1], pair[0]))


def get_dashboard_stats(db: Session, user: User) -> DashboardStats:
    """Build the overview with four queries."""
    now = utcnow()
    rows = db.execute(
        select(
            Item.id, Item.media_type, Item.status, Item.rating, Item.is_favourite,
            Item.created_at, Item.updated_at, Item.genres,
        ).where(Item.user_id == user.id)
    ).all()

    type_counts = dict.fromkeys(MEDIA_TYPES, 0) | Counter(row.media_type for row in rows)
    status_counts = dict.fromkeys(STATUSES, 0) | Counter(row.status for row in rows)
    ratings = [row.rating for row in rows if row.rating]
    rating_counts = Counter(ratings)
    genres = Counter(genre for row in rows for genre in split_csv(row.genres))

    newest_first = sorted(rows, key=lambda r: (r.created_at, r.id), reverse=True)
    best_first = sorted(
        (r for r in rows if r.rating), key=lambda r: (r.rating, r.is_favourite, r.updated_at), reverse=True
    )
    recent_ids = [r.id for r in newest_first[:RECENT_LIMIT]]
    in_progress_ids = [r.id for r in newest_first if r.status == "in_progress"][:IN_PROGRESS_LIMIT]
    top_rated_ids = [r.id for r in best_first[:TOP_RATED_LIMIT]]
    wanted = {*recent_ids, *in_progress_ids, *top_rated_ids}
    by_id = {item.id: item for item in db.scalars(select(Item).where(Item.id.in_(wanted)))} if wanted else {}

    def loaded(ids: list[int]) -> list[Item]:
        return [by_id[i] for i in ids if i in by_id]  # skip items deleted between the two queries

    activity = _activity((r.created_at for r in rows), now)
    collections = sorted(collection_overview(db, user), key=lambda c: (-c.item_count, c.name.lower()))
    tags = _tag_counts(db, user)
    type_rows = _segments({key: meta["plural"] for key, meta in MEDIA_TYPES.items()}, type_counts)
    status_rows = _segments(STATUSES, status_counts)
    return DashboardStats(
        total_items=len(rows),
        type_counts=type_counts,
        type_segments=[segment for segment in type_rows if segment.count],
        favourites_count=sum(1 for row in rows if row.is_favourite),
        rated_count=len(ratings),
        average_rating=round(sum(ratings) / len(ratings), 1) if ratings else None,
        collections_count=len(collections),
        shared_collections_count=sum(1 for collection in collections if collection.is_shared),
        tags_count=len(tags),
        added_last_30_days=sum(1 for row in rows if row.created_at >= now - timedelta(days=30)),
        added_this_month=activity[-1].count,
        status_counts=status_counts,
        status_rows=status_rows,
        status_segments=[segment for segment in status_rows if segment.count],
        rating_distribution={star: rating_counts[star] for star in range(5, 0, -1)},
        top_genres=sorted(genres.items(), key=lambda pair: (-pair[1], pair[0]))[:6],
        top_tags=[(name, count) for name, count in tags if count][:12],
        activity=activity,
        activity_ticks=axis_ticks(max(bucket.count for bucket in activity)),
        collections_overview=[(collection, collection.item_count) for collection in collections[:5]],
        recent_items=loaded(recent_ids),
        top_rated=loaded(top_rated_ids),
        in_progress=loaded(in_progress_ids),
    )


# Dashboard page and JSON API
router = APIRouter(include_in_schema=False)
api_router = APIRouter()


@router.get("/dashboard")
def dashboard_page(request: Request, db: DbSession, user: CurrentUser, suggestions_only: bool = False) -> Response:
    if suggestions_only:
        suggestions = get_recommendations(db, user, limit=4)
        return render(request, "suggestions.html", {"active": "dashboard", "suggestions": suggestions}, fragment=True)
    stats = get_dashboard_stats(db, user)
    context = {
        "active": "dashboard",
        "stats": stats,
        "suggestions": get_recommendations(db, user, limit=4, include_online=False) if stats.total_items else None,
        "recent": stats.recent_items,
        "in_progress": stats.in_progress,
        # Server-local date: Curio is designed to run on the user's own machine.
        "today": datetime.now().strftime("%A, %d %B %Y"),
    }
    return render(request, "dashboard.html", context)


@api_router.get("/api/stats", response_model=DashboardStatsOut, tags=["dashboard"])
def api_stats(db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """Collection counts and personal statistics for the signed-in user."""
    stats = get_dashboard_stats(db, user)

    def named(pairs: Iterable[tuple[str, int]]) -> list[dict[str, Any]]:
        return [{"name": name, "count": count} for name, count in pairs]

    return vars(stats) | {
        "top_genres": named(stats.top_genres),
        "top_tags": named(stats.top_tags),
        "monthly_additions": named((bucket.key, bucket.count) for bucket in stats.activity),
        "recent_items": stats.recent_items[:5],
    }
