from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import MEDIA_TYPE_KEYS, MEDIA_TYPES, STATUS_KEYS, STATUSES
from app.models import Collection, Item, item_tags, Tag, User, utcnow
from app.services.collection_service import collection_sizes
from app.services.item_service import type_counts


# Chart utils

def axis_ticks(max_value: int) -> list[int]:
    """Return integer ticks covering zero through max_value."""
    if max_value <= 0:
        return [0, 1]
    if max_value <= 4:
        return list(range(max_value + 1))
    best: tuple[float, float, int] | None = None
    for intervals in (3, 4, 5):
        raw = max_value / intervals
        magnitude = 10 ** math.floor(math.log10(raw))
        step = next(
            m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw and float(m * magnitude).is_integer()
        )
        top = step * intervals
        if best is None or top < best[0]:
            best = (top, step, intervals)
    assert best is not None
    _, step, intervals = best
    return [int(step * i) for i in range(intervals + 1)]


def percentages(values: Sequence[int]) -> list[int]:
    """Round shares to whole percentages that sum to 100."""
    total = sum(values)
    if total <= 0:
        return [0] * len(values)
    raw = [value * 100 / total for value in values]
    shares = [math.floor(r) for r in raw]
    leftover = 100 - sum(shares)
    by_remainder = sorted(range(len(values)), key=lambda i: raw[i] - shares[i], reverse=True)
    for index in by_remainder[:leftover]:
        shares[index] += 1
    return shares


def share_of(part: int, whole: int) -> int:
    """Rounded percentage of ``part`` in ``whole`` (0 when the whole is empty)."""
    return round(100 * part / whole) if whole > 0 else 0


# Stats service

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
    collections_overview: list[tuple[Collection, int]] = field(default_factory=list)
    recent_items: list[Item] = field(default_factory=list)  # 5 newest (JSON API)
    top_rated: list[Item] = field(default_factory=list)
    recent_list: list[Item] = field(default_factory=list)  # 12 newest ("Recently added" row)
    in_progress: list[Item] = field(default_factory=list)  # 6 newest in progress ("Continue")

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


def _segments(labels: dict[str, str], counts: dict[str, int]) -> list[Segment]:
    """Every part in a fixed order (so each part keeps its colour), zeros included."""
    keys = list(labels)
    shares = percentages([counts.get(key, 0) for key in keys])
    return [Segment(key, labels[key], counts.get(key, 0), share) for key, share in zip(keys, shares, strict=True)]


def _non_empty(segments: list[Segment]) -> list[Segment]:
    """Parts drawn in a segmented bar: a part at zero draws nothing."""
    return [segment for segment in segments if segment.count > 0]


def _month_keys(now: datetime, months: int) -> list[tuple[int, int]]:
    """Return recent months in chronological order."""
    year, month = now.year, now.month
    keys: list[tuple[int, int]] = []
    for _ in range(months):
        keys.append((year, month))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return list(reversed(keys))


def _activity(created: list[datetime], now: datetime) -> list[MonthBucket]:
    months = _month_keys(now, ACTIVITY_MONTHS)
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

    type_counts = {key: 0 for key in MEDIA_TYPE_KEYS}
    status_counts = {key: 0 for key in STATUS_KEYS}
    rating_distribution = {star: 0 for star in range(5, 0, -1)}
    genres: Counter[str] = Counter()
    favourites = added_last_30_days = rating_total = 0
    month_cutoff = now - timedelta(days=30)
    for row in rows:
        type_counts[row.media_type] = type_counts.get(row.media_type, 0) + 1
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
        if row.rating:
            rating_distribution[row.rating] = rating_distribution.get(row.rating, 0) + 1
            rating_total += row.rating
        favourites += bool(row.is_favourite)
        added_last_30_days += row.created_at >= month_cutoff
        genres.update(g.strip() for g in (row.genres or "").split(",") if g.strip())

    newest_first = sorted(rows, key=lambda r: (r.created_at, r.id), reverse=True)
    recent_ids = [r.id for r in newest_first[:RECENT_LIMIT]]
    in_progress_ids = [r.id for r in newest_first if r.status == "in_progress"][:IN_PROGRESS_LIMIT]
    top_rated_ids = [
        r.id for r in sorted(
            (r for r in rows if r.rating), key=lambda r: (r.rating, r.is_favourite, r.updated_at), reverse=True
        )[:TOP_RATED_LIMIT]
    ]
    wanted = set(recent_ids) | set(in_progress_ids) | set(top_rated_ids)
    by_id = {item.id: item for item in db.scalars(select(Item).where(Item.id.in_(wanted)))} if wanted else {}

    rated = sum(rating_distribution.values())
    activity = _activity([r.created_at for r in rows], now)
    collections = collection_sizes(db, user, limit=None)
    tags = _tag_counts(db, user)
    status_rows = _segments(STATUSES, status_counts)
    return DashboardStats(
        total_items=len(rows),
        type_counts=type_counts,
        type_segments=_non_empty(_segments({k: v["plural"] for k, v in MEDIA_TYPES.items()}, type_counts)),
        favourites_count=favourites,
        rated_count=rated,
        average_rating=round(rating_total / rated, 1) if rated else None,
        collections_count=len(collections),
        shared_collections_count=sum(1 for collection, _ in collections if collection.is_shared),
        tags_count=len(tags),
        added_last_30_days=added_last_30_days,
        added_this_month=activity[-1].count,
        status_counts=status_counts,
        status_rows=status_rows,
        status_segments=_non_empty(status_rows),
        rating_distribution=rating_distribution,
        top_genres=sorted(genres.items(), key=lambda pair: (-pair[1], pair[0]))[:6],
        top_tags=[(name, count) for name, count in tags if count][:12],
        activity=activity,
        activity_ticks=axis_ticks(max((bucket.count for bucket in activity), default=0)),
        collections_overview=collections[:5],
        # "if i in by_id": an item deleted between the two queries is simply left out.
        recent_items=[by_id[i] for i in recent_ids[:5] if i in by_id],
        top_rated=[by_id[i] for i in top_rated_ids if i in by_id],
        recent_list=[by_id[i] for i in recent_ids if i in by_id],
        in_progress=[by_id[i] for i in in_progress_ids if i in by_id],
    )
