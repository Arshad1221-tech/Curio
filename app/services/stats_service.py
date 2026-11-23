"""Personal statistics shown on the dashboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import MEDIA_TYPES, STATUS_KEYS, STATUSES
from app.models import Collection, Item, Tag, User
from app.models.base import utcnow
from app.services import collection_service, item_service
from app.services.chart_utils import axis_ticks, percentages, share_of

ACTIVITY_MONTHS = 6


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
    collections_overview: list[tuple[Collection, int]] = field(default_factory=list)
    recent_items: list[Item] = field(default_factory=list)
    top_rated: list[Item] = field(default_factory=list)

    @property
    def favourite_share(self) -> int:
        return share_of(self.favourites_count, self.total_items)

    @property
    def rated_share(self) -> int:
        return share_of(self.rated_count, self.total_items)

    @property
    def completed_share(self) -> int:
        return share_of(self.status_counts.get("completed", 0), self.total_items)

    @property
    def max_genre_count(self) -> int:
        return max((count for _, count in self.top_genres), default=0) or 1

    @property
    def max_rating_count(self) -> int:
        return max(self.rating_distribution.values(), default=0) or 1

    @property
    def max_collection_count(self) -> int:
        return max((count for _, count in self.collections_overview), default=0) or 1

    @property
    def activity_top(self) -> int:
        return self.activity_ticks[-1] or 1


def _count(db: Session, stmt) -> int:
    return db.scalar(stmt) or 0


def _segments(labels: dict[str, str], counts: dict[str, int]) -> list[Segment]:
    """Every part in a fixed order (so each part keeps its colour), zeros included."""
    keys = list(labels)
    shares = percentages([counts.get(key, 0) for key in keys])
    return [Segment(key, labels[key], counts.get(key, 0), share) for key, share in zip(keys, shares, strict=True)]


def _non_empty(segments: list[Segment]) -> list[Segment]:
    """Parts drawn in a segmented bar: a part at zero draws nothing."""
    return [segment for segment in segments if segment.count > 0]


def _month_keys(now: datetime, months: int) -> list[tuple[int, int]]:
    """(year, month) pairs for the last ``months`` months, oldest first, ending with ``now``'s month."""
    year, month = now.year, now.month
    keys: list[tuple[int, int]] = []
    for _ in range(months):
        keys.append((year, month))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return list(reversed(keys))


def _monthly_activity(db: Session, user: User, now: datetime) -> list[MonthBucket]:
    months = _month_keys(now, ACTIVITY_MONTHS)
    first_year, first_month = months[0]
    created = db.scalars(
        select(Item.created_at).where(Item.user_id == user.id, Item.created_at >= datetime(first_year, first_month, 1))
    ).all()
    counts: dict[tuple[int, int], int] = {key: 0 for key in months}
    for timestamp in created:
        key = (timestamp.year, timestamp.month)
        if key in counts:
            counts[key] += 1
    buckets = []
    for year, month in months:
        sample = datetime(year, month, 1)
        buckets.append(
            MonthBucket(
                key=f"{year}-{month:02d}",
                label=sample.strftime("%b"),
                long_label=sample.strftime("%B %Y"),
                count=counts[(year, month)],
                is_current=(year, month) == (now.year, now.month),
            )
        )
    return buckets


def get_dashboard_stats(db: Session, user: User) -> DashboardStats:
    owned = Item.user_id == user.id
    now = utcnow()

    average = db.scalar(select(func.avg(Item.rating)).where(owned, Item.rating.is_not(None)))
    rating_rows = db.execute(
        select(Item.rating, func.count(Item.id)).where(owned, Item.rating.is_not(None)).group_by(Item.rating)
    ).all()
    status_rows = db.execute(select(Item.status, func.count(Item.id)).where(owned).group_by(Item.status)).all()

    rating_distribution = {star: 0 for star in range(5, 0, -1)}
    rating_distribution.update({int(r): c for r, c in rating_rows if r})
    status_counts = {key: 0 for key in STATUS_KEYS}
    status_counts.update({s: c for s, c in status_rows})

    recent = db.scalars(
        select(Item).where(owned).options(selectinload(Item.tags)).order_by(Item.created_at.desc(), Item.id.desc()).limit(5)
    ).all()
    top_rated = db.scalars(
        select(Item)
        .where(owned, Item.rating.is_not(None))
        .order_by(Item.rating.desc(), Item.is_favourite.desc(), Item.updated_at.desc())
        .limit(5)
    ).all()

    activity = _monthly_activity(db, user, now)
    type_counts = item_service.type_counts(db, user)
    status_rows = _segments(STATUSES, status_counts)
    return DashboardStats(
        total_items=sum(type_counts.values()),
        type_counts=type_counts,
        type_segments=_non_empty(_segments({k: v["plural"] for k, v in MEDIA_TYPES.items()}, type_counts)),
        favourites_count=_count(db, select(func.count(Item.id)).where(owned, Item.is_favourite.is_(True))),
        rated_count=sum(rating_distribution.values()),
        average_rating=round(float(average), 1) if average is not None else None,
        collections_count=_count(db, select(func.count(Collection.id)).where(Collection.user_id == user.id)),
        shared_collections_count=_count(
            db, select(func.count(Collection.id)).where(Collection.user_id == user.id, Collection.share_token.is_not(None))
        ),
        tags_count=_count(db, select(func.count(Tag.id)).where(Tag.user_id == user.id)),
        added_last_30_days=_count(db, select(func.count(Item.id)).where(owned, Item.created_at >= now - timedelta(days=30))),
        added_this_month=activity[-1].count,
        status_counts=status_counts,
        status_rows=status_rows,
        status_segments=_non_empty(status_rows),
        rating_distribution=rating_distribution,
        top_genres=item_service.genre_counts(db, user)[:6],
        top_tags=item_service.tag_counts(db, user)[:12],
        activity=activity,
        activity_ticks=axis_ticks(max((bucket.count for bucket in activity), default=0)),
        collections_overview=collection_service.collection_sizes(db, user, limit=5),
        recent_items=list(recent),
        top_rated=list(top_rated),
    )
