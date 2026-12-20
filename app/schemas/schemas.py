"""Validation and response schemas for forms and the JSON API."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal, TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, field_validator, ValidationInfo

from app.core.core import (
    canonical_genres,
    clean_list,
    DEFAULT_STATUS,
    display_genre,
    MAX_GENRES_PER_ITEM,
    MAX_KEYWORDS_PER_ITEM,
    MAX_LABEL_LENGTH,
    MAX_TAGS_PER_ITEM,
)

if TYPE_CHECKING:
    from app.services.recommendation import Recommendation
    from app.services.services import DashboardStats


# --- User -------------------------------------------------------------------------------

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
RESERVED_USERNAMES = {"admin", "root", "curio", "api", "static", "shared", "login", "logout", "register"}


def _strip_or_none(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _check_password_strength(value: str) -> str:
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("Password must contain at least one letter and one number")
    return value


def _normalise_email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL_PATTERN.fullmatch(value):
        raise ValueError("Enter a valid email address")
    return value


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    email: str = Field(min_length=3, max_length=255)
    display_name: str | None = Field(default=None, max_length=80)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        value = value.strip()
        if not USERNAME_PATTERN.fullmatch(value):
            raise ValueError("Use 3–30 letters, numbers, dots, dashes or underscores")
        if value.lower() in RESERVED_USERNAMES:
            raise ValueError("That username is reserved; please choose another")
        return value

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalise_email(value)

    @field_validator("display_name", mode="before")
    @classmethod
    def _clean_display_name(cls, value: object) -> object:
        return _strip_or_none(value)

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        return _check_password_strength(value)

    @field_validator("confirm_password")
    @classmethod
    def _passwords_match(cls, value: str, info: ValidationInfo) -> str:
        if "password" in info.data and value != info.data["password"]:
            raise ValueError("Passwords do not match")
        return value


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    email: str = Field(min_length=3, max_length=255)
    bio: str | None = Field(default=None, max_length=500)

    @field_validator("display_name", "bio", mode="before")
    @classmethod
    def _clean_optional(cls, value: object) -> object:
        return _strip_or_none(value)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalise_email(value)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        return _check_password_strength(value)

    @field_validator("confirm_password")
    @classmethod
    def _passwords_match(cls, value: str, info: ValidationInfo) -> str:
        if "new_password" in info.data and value != info.data["new_password"]:
            raise ValueError("Passwords do not match")
        return value


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    display_name: str | None
    bio: str | None
    created_at: datetime


# --- Item -------------------------------------------------------------------------------

MediaType = Literal["book", "movie", "tv", "song", "album", "other"]
Status = Literal["wishlist", "in_progress", "completed"]
ExternalSource = Literal["manual", "tmdb", "google_books", "itunes", "catalogue", "community"]

_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_TRUTHY = {"1", "true", "on", "yes"}


class ItemIn(BaseModel):
    """Validated data for creating or updating an item (from forms or JSON)."""

    media_type: MediaType
    title: str = Field(min_length=1, max_length=255)
    creator: str | None = Field(default=None, max_length=255)
    release_year: int | None = Field(default=None, ge=1000, le=2100)
    description: str | None = Field(default=None, max_length=5000)
    genres: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    image_url: str | None = Field(default=None, max_length=1000)
    external_source: ExternalSource = "manual"
    external_id: str | None = Field(default=None, max_length=100)
    external_url: str | None = Field(default=None, max_length=1000)
    rating: int | None = Field(default=None, ge=1, le=5)
    is_favourite: bool = False
    status: Status = DEFAULT_STATUS  # type: ignore[assignment]
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("media_type", mode="before")
    @classmethod
    def _media_type(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip().lower()
            if not value:
                raise ValueError("Choose what kind of item this is")
        return value

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, value: object) -> object:
        if isinstance(value, str):
            value = " ".join(value.split())
            if not value:
                raise ValueError("Title is required")
        return value

    @field_validator("creator", "description", "notes", "image_url", "external_id", "external_url", mode="before")
    @classmethod
    def _optional_text(cls, value: object) -> object:
        return _strip_or_none(value)

    @field_validator("release_year", "rating", mode="before")
    @classmethod
    def _optional_int(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not value or value == "0":
                return None
        return value

    @field_validator("external_source", mode="before")
    @classmethod
    def _source(cls, value: object) -> object:
        return value.strip() or "manual" if isinstance(value, str) else (value or "manual")

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, value: object) -> object:
        return value.strip() or DEFAULT_STATUS if isinstance(value, str) else (value or DEFAULT_STATUS)

    @field_validator("is_favourite", mode="before")
    @classmethod
    def _favourite(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() in _TRUTHY
        return bool(value)

    @field_validator("genres", mode="before")
    @classmethod
    def _genres(cls, value: object) -> list[str]:
        genres = canonical_genres(value if isinstance(value, (str, list, tuple)) else None)
        shortened = (display_genre(g)[:MAX_LABEL_LENGTH].strip() for g in genres)
        return list(dict.fromkeys(g for g in shortened if g))[:MAX_GENRES_PER_ITEM]

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, value: object) -> list[str]:
        return clean_list(
            value if isinstance(value, (str, list, tuple)) else None,
            max_items=MAX_TAGS_PER_ITEM,
            max_length=MAX_LABEL_LENGTH,
            lower=True,
        )

    @field_validator("keywords", mode="before")
    @classmethod
    def _keywords(cls, value: object) -> list[str]:
        return clean_list(
            value if isinstance(value, (str, list, tuple)) else None,
            max_items=MAX_KEYWORDS_PER_ITEM,
            max_length=MAX_LABEL_LENGTH,
            lower=True,
        )

    @field_validator("image_url", "external_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _URL_RE.match(value):
            raise ValueError("Enter a full web address starting with http:// or https://")
        if value.lower().startswith("http://"):
            value = "https://" + value[7:]  # avoid mixed-content warnings for cover images
        return value


class ItemOut(BaseModel):
    """JSON representation of an item."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    media_type: str
    title: str
    creator: str | None
    release_year: int | None
    description: str | None
    genres: list[str] = Field(validation_alias="genre_list")
    tags: list[str] = Field(validation_alias="tag_names")
    image_url: str | None
    rating: int | None
    is_favourite: bool
    status: str
    notes: str | None
    external_source: str
    external_id: str | None
    created_at: datetime
    updated_at: datetime


class FavouriteOut(BaseModel):
    id: int
    is_favourite: bool


# --- Collection -------------------------------------------------------------------------

class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, value: object) -> object:
        if isinstance(value, str):
            value = " ".join(value.split())
            if not value:
                raise ValueError("Give your collection a name")
        return value

    @field_validator("description", mode="before")
    @classmethod
    def _description(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value


class CollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    item_count: int
    is_shared: bool
    created_at: datetime
    updated_at: datetime


# --- Metadata ---------------------------------------------------------------------------

MetadataSource = Literal["tmdb", "google_books", "itunes"]


class MetadataResult(BaseModel):
    """One search result from TMDB, Google Books or iTunes in a common shape."""

    source: MetadataSource
    external_id: str
    media_type: str
    title: str
    creator: str | None = None
    release_year: int | None = None
    description: str | None = None
    genres: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    image_url: str | None = None
    external_url: str | None = None


class MetadataSearchResponse(BaseModel):
    source: MetadataSource
    query: str
    results: list[MetadataResult]


class CoverOut(BaseModel):
    image_url: str | None


class MetadataSourceStatus(BaseModel):
    key: MetadataSource
    name: str
    media_types: list[str]
    enabled: bool
    requires_key: bool
    note: str


# --- Stats ------------------------------------------------------------------------------

class NamedCount(BaseModel):
    name: str
    count: int


class RecentItem(BaseModel):
    id: int
    title: str
    media_type: str
    rating: int | None
    is_favourite: bool


class DashboardStatsOut(BaseModel):
    total_items: int
    type_counts: dict[str, int]
    favourites_count: int
    rated_count: int
    average_rating: float | None
    collections_count: int
    shared_collections_count: int
    tags_count: int
    added_last_30_days: int
    status_counts: dict[str, int]
    rating_distribution: dict[int, int]
    top_genres: list[NamedCount]
    top_tags: list[NamedCount]
    monthly_additions: list[NamedCount]
    recent_items: list[RecentItem]

    @classmethod
    def from_stats(cls, stats: DashboardStats) -> DashboardStatsOut:
        return cls(
            total_items=stats.total_items,
            type_counts=stats.type_counts,
            favourites_count=stats.favourites_count,
            rated_count=stats.rated_count,
            average_rating=stats.average_rating,
            collections_count=stats.collections_count,
            shared_collections_count=stats.shared_collections_count,
            tags_count=stats.tags_count,
            added_last_30_days=stats.added_last_30_days,
            status_counts=stats.status_counts,
            rating_distribution=stats.rating_distribution,
            top_genres=[NamedCount(name=n, count=c) for n, c in stats.top_genres],
            top_tags=[NamedCount(name=n, count=c) for n, c in stats.top_tags],
            monthly_additions=[NamedCount(name=b.key, count=b.count) for b in stats.activity],
            recent_items=[
                RecentItem(id=i.id, title=i.title, media_type=i.media_type, rating=i.rating, is_favourite=i.is_favourite)
                for i in stats.recent_items
            ],
        )


# --- Recommendation ---------------------------------------------------------------------

class RecommendationOut(BaseModel):
    media_type: str
    title: str
    creator: str | None
    release_year: int | None
    genres: list[str]
    image_url: str | None
    origin: str
    source: str
    external_id: str | None
    external_url: str | None
    match_percent: int
    reasons: list[str]

    @classmethod
    def from_recommendation(cls, rec: Recommendation) -> RecommendationOut:
        item = rec.item
        return cls(
            media_type=item.media_type,
            title=item.title,
            creator=item.creator,
            release_year=item.release_year,
            genres=item.genres,
            image_url=item.image_url,
            origin=item.origin,
            source=item.source,
            external_id=item.external_id,
            external_url=item.external_url,
            match_percent=rec.match_percent,
            reasons=rec.reasons,
        )


class RecommendationListOut(BaseModel):
    cold_start: bool
    library_size: int
    online_used: bool
    online_errors: list[str]
    recommendations: list[RecommendationOut]
