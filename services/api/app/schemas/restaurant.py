"""Source dataset and API schemas for restaurants."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import (
    AwareDatetime,
    Latitude,
    Longitude,
    NonBlankStr,
    OpenHours,
    PriceBand,
    Rating,
    RestaurantId,
)


class RestaurantSource(BaseModel):
    """Exact contract for rows in `twiggy_genie_v1/restaurants.json`.

    `description` is untrusted external text and is validated only as a string
    without interpreting or sanitizing embedded content.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    city: NonBlankStr = Field(min_length=1, max_length=100)
    cuisine: NonBlankStr = Field(min_length=1, max_length=100)
    description: str = Field(max_length=2000)
    lat: Latitude
    lng: Longitude
    rating: Rating
    open_hours: OpenHours
    is_open: bool
    price_band: PriceBand


class RestaurantSummary(BaseModel):
    """Compact public restaurant representation for list/search responses."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    city: NonBlankStr = Field(min_length=1, max_length=100)
    cuisine: NonBlankStr = Field(min_length=1, max_length=100)
    rating: Rating
    open_hours: OpenHours
    is_open: bool
    price_band: PriceBand


class RestaurantResponse(RestaurantSummary):
    """Full public restaurant detail response."""

    description: str = Field(max_length=2000)
    lat: Latitude
    lng: Longitude


RestaurantSortField = Literal["rating", "name", "price_band"]
SortOrder = Literal["asc", "desc"]


class RestaurantDiscoveryItem(BaseModel):
    """Public restaurant representation enriched with schedule-based availability.

    Note: `open_hours` is intentionally `str` (rather than strict `OpenHours`)
    so a single malformed schedule row in the database never crashes discovery.
    `description` is untrusted external text preserved verbatim.
    """

    model_config = ConfigDict(extra="forbid")

    id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    city: NonBlankStr = Field(min_length=1, max_length=100)
    cuisine: NonBlankStr = Field(min_length=1, max_length=100)
    description: str = Field(max_length=2000)
    lat: Latitude
    lng: Longitude
    rating: Rating
    open_hours: str = Field(max_length=16)
    is_open: bool
    price_band: PriceBand
    is_within_hours: bool | None
    schedule_valid: bool
    is_available_now: bool
    timezone: str
    evaluated_at: AwareDatetime


class RestaurantDetailResponse(RestaurantDiscoveryItem):
    """Detailed restaurant discovery response."""


class PaginationMeta(BaseModel):
    """Pagination metadata reflecting all active query filters."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=0)
    has_next: bool
    has_previous: bool


class AppliedRestaurantFilters(BaseModel):
    """Echo of normalized discovery query parameters applied to a response."""

    model_config = ConfigDict(extra="forbid")

    city: str | None = None
    cuisine: str | None = None
    search: str | None = None
    min_rating: float | None = None
    max_price_band: int | None = None
    operational_only: bool = False
    open_now: bool = False
    sort_by: RestaurantSortField = "rating"
    sort_order: SortOrder = "desc"


class RestaurantListResponse(BaseModel):
    """Paginated restaurant discovery response."""

    model_config = ConfigDict(extra="forbid")

    items: list[RestaurantDiscoveryItem]
    pagination: PaginationMeta
    filters: AppliedRestaurantFilters
