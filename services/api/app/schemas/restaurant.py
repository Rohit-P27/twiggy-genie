"""Source dataset and API schemas for restaurants."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import (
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
