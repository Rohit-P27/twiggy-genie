"""Source dataset and API schemas for dishes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import VegType
from app.domain.types import (
    AllergenList,
    DishId,
    NonBlankStr,
    PositiveMoneyAmount,
    PrepMinutes,
    Rating,
    RestaurantId,
    SpiceLevel,
)


class DishSource(BaseModel):
    """Exact contract for rows in `twiggy_genie_v1/dishes.json`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: DishId
    restaurant_id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    veg_type: VegType
    jain_friendly: bool
    spice_level: SpiceLevel
    allergens: AllergenList = Field(default_factory=list)
    price: PositiveMoneyAmount
    prep_minutes: PrepMinutes
    rating: Rating


class DishResponse(BaseModel):
    """Public dish response schema exposed by menu APIs."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: DishId
    restaurant_id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    veg_type: VegType
    jain_friendly: bool
    spice_level: SpiceLevel
    allergens: AllergenList = Field(default_factory=list)
    price: PositiveMoneyAmount
    prep_minutes: PrepMinutes
    rating: Rating
