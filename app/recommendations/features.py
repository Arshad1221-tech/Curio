from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.core.utils import canonical_genres, normalise_label, split_creators


# Content-based ranking

FEATURE_WEIGHTS: dict[str, float] = {
    "genre": 1.0,
    "tag": 0.8,
    "creator": 0.7,
    "keyword": 0.45,
    "type": 0.25,
}
MAX_SCORED_KEYWORDS = 15
FAVOURITE_BONUS = 1.5


@dataclass
class ContentItem:
    """Engine-level representation of a library item or candidate."""

    media_type: str
    title: str
    creator: str | None = None
    release_year: int | None = None
    description: str | None = None
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    image_url: str | None = None
    source: str = "catalogue"  # metadata source used for identity (tmdb, itunes, catalogue...)
    external_id: str | None = None
    external_url: str | None = None
    origin: str = "catalogue"  # where the candidate came from: catalogue, community or online
    rating: int | None = None
    is_favourite: bool = False
    starter: bool = False
    book_subject: str | None = None
    # Memoised feature vector (see feature_vector); never compared or shown.
    vector_cache: dict[str, float] | None = field(default=None, repr=False, compare=False)

    @property
    def identity_keys(self) -> set[str]:
        """Keys used to detect that two records describe the same work."""
        title = normalise_label(self.title)
        if self.media_type in ("album", "song"):
            title = re.sub(r"\s*[\[(](?:\d{4} )?remaster(?:ed)?(?: \d{4})?[\])]$", "", title)
        keys = {f"{self.media_type}:title:{title}"}
        if self.external_id:
            keys.add(f"{self.media_type}:{self.source}:{self.external_id}")
        return keys


def creator_names(creator: str | None) -> list[str]:
    return [normalise_label(name) for name in split_creators(creator)]


def feature_vector(item: ContentItem) -> dict[str, float]:
    """Compute and cache weighted features per item."""
    if item.vector_cache is None:
        item.vector_cache = _compute_vector(item)
    return item.vector_cache


def _compute_vector(item: ContentItem) -> dict[str, float]:
    vector: dict[str, float] = {}
    for genre in canonical_genres(item.genres):
        vector[f"genre:{genre}"] = FEATURE_WEIGHTS["genre"]
    if item.book_subject:
        vector[f"genre:{item.book_subject}"] = FEATURE_WEIGHTS["genre"] * 0.5
    for tag in item.tags:
        if tag.strip():
            vector[f"tag:{normalise_label(tag)}"] = FEATURE_WEIGHTS["tag"]
    for name in creator_names(item.creator):
        vector[f"creator:{name}"] = FEATURE_WEIGHTS["creator"]
    for keyword in item.keywords[:MAX_SCORED_KEYWORDS]:
        if keyword.strip():
            vector.setdefault(f"keyword:{normalise_label(keyword)}", FEATURE_WEIGHTS["keyword"])
    vector[f"type:{item.media_type}"] = FEATURE_WEIGHTS["type"]
    return vector


def preference_weight(rating: int | None, is_favourite: bool) -> float:
    """Convert ratings and favourites into preference weights."""
    weight = 1.0 if rating is None else (rating - 2.5) * 0.8
    if is_favourite:
        weight += FAVOURITE_BONUS
    return weight


def build_profile(library: Iterable[ContentItem]) -> dict[str, float]:
    profile: dict[str, float] = defaultdict(float)
    for item in library:
        weight = preference_weight(item.rating, item.is_favourite)
        for feature, value in feature_vector(item).items():
            profile[feature] += weight * value
    return dict(profile)
