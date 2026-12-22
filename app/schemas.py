"""Validation for submitted data and the shapes returned by the JSON API."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    ValidationInfo,
)

from app.config import (
    DEFAULT_STATUS,
    MAX_GENRES_PER_ITEM,
    MAX_KEYWORDS_PER_ITEM,
    MAX_LABEL_LENGTH,
    MAX_TAGS_PER_ITEM,
    TRUTHY,
)
from app.utils import canonical_genres, clean_list, display_genre, strip_or_none


# Accounts
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
RESERVED_USERNAMES = {"admin", "root", "curio", "api", "static", "shared", "login", "logout", "register"}


def _check_password_strength(value: str) -> str:
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("Password must contain at least one letter and one number")
    return value


def _normalise_email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL_PATTERN.fullmatch(value):
        raise ValueError("Enter a valid email address")
    return value


def _check_username(value: str) -> str:
    value = value.strip()
    if not USERNAME_PATTERN.fullmatch(value):
        raise ValueError("Use 3–30 letters, numbers, dots, dashes or underscores")
    if value.lower() in RESERVED_USERNAMES:
        raise ValueError("That username is reserved; please choose another")
    return value


def _check_confirmation(value: str, info: ValidationInfo) -> str:
    """Compare with the new password (skipped when that was itself invalid)."""
    password = info.data.get("password", info.data.get("new_password"))
    if password is not None and value != password:
        raise ValueError("Passwords do not match")
    return value


Username = Annotated[str, Field(min_length=3, max_length=30), AfterValidator(_check_username)]
Email = Annotated[str, Field(min_length=3, max_length=255), AfterValidator(_normalise_email)]
NewPassword = Annotated[str, Field(min_length=8, max_length=128), AfterValidator(_check_password_strength)]
Confirmation = Annotated[str, AfterValidator(_check_confirmation)]
DisplayName = Annotated[str | None, Field(max_length=80), BeforeValidator(strip_or_none)]


class UserCreate(BaseModel):
    username: Username
    email: Email
    display_name: DisplayName = None
    password: NewPassword
    confirm_password: Confirmation


class ProfileUpdate(BaseModel):
    display_name: DisplayName = None
    email: Email
    bio: Annotated[str | None, Field(max_length=500), BeforeValidator(strip_or_none)] = None


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: NewPassword
    confirm_password: Confirmation


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    display_name: str | None
    bio: str | None
    created_at: datetime


# Library items
MediaType = Literal["book", "movie", "tv", "song", "album", "other"]
Status = Literal["wishlist", "in_progress", "completed"]
ExternalSource = Literal["manual", "tmdb", "google_books", "itunes", "catalogue", "community"]

_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


class ItemIn(BaseModel):
    """Validated data for creating or updating an item."""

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
        return strip_or_none(value)

    @field_validator("release_year", "rating", mode="before")
    @classmethod
    def _optional_int(cls, value: object) -> object:
        value = strip_or_none(value)
        return None if value == "0" else value

    @field_validator("external_source", "status", mode="before")
    @classmethod
    def _choice(cls, value: object, info: ValidationInfo) -> object:
        return strip_or_none(value) or (DEFAULT_STATUS if info.field_name == "status" else "manual")

    @field_validator("is_favourite", mode="before")
    @classmethod
    def _favourite(cls, value: object) -> bool:
        return value.strip().lower() in TRUTHY if isinstance(value, str) else bool(value)

    @field_validator("genres", mode="before")
    @classmethod
    def _genres(cls, value: object) -> list[str]:
        genres = canonical_genres(value if isinstance(value, (str, list, tuple)) else None)
        shortened = (display_genre(g)[:MAX_LABEL_LENGTH].strip() for g in genres)
        return list(dict.fromkeys(g for g in shortened if g))[:MAX_GENRES_PER_ITEM]

    @field_validator("tags", "keywords", mode="before")
    @classmethod
    def _labels(cls, value: object, info: ValidationInfo) -> list[str]:
        return clean_list(
            value if isinstance(value, (str, list, tuple)) else None,
            max_items=MAX_TAGS_PER_ITEM if info.field_name == "tags" else MAX_KEYWORDS_PER_ITEM,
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
    model_config = ConfigDict(from_attributes=True)

    id: int
    is_favourite: bool


# Collections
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
        return strip_or_none(value)


class CollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    item_count: int
    is_shared: bool
    created_at: datetime
    updated_at: datetime


# Online metadata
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
    model_config = ConfigDict(from_attributes=True)

    image_url: str | None


class MetadataSourceStatus(BaseModel):
    key: MetadataSource
    name: str
    media_types: list[str]
    enabled: bool
    requires_key: bool
    note: str


# Recommendations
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


class RecommendationListOut(BaseModel):
    cold_start: bool
    library_size: int
    online_used: bool
    online_errors: list[str]
    recommendations: list[RecommendationOut]


# Dashboard
class NamedCount(BaseModel):
    name: str
    count: int


class RecentItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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
