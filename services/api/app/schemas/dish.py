"""Source dataset and API schemas for dishes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import Allergen, VegType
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
from app.schemas.restaurant import PaginationMeta, SortOrder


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


MenuSortField = Literal["price", "rating", "name", "spice_level"]
AllergenInfoStatus = Literal["declared", "unknown"]


class MenuDishResponse(DishResponse):
    """Menu dish representation with explicit allergen-declaration status.

    Never claims a dish is allergen-free or medically safe; empty declarations
    are explicitly reported as `allergen_info_status="unknown"`.
    """

    allergen_info_status: AllergenInfoStatus
    allergen_notice: str


class AppliedMenuFilters(BaseModel):
    """Echo of validated menu filter and sorting parameters applied to a query."""

    model_config = ConfigDict(extra="forbid")

    veg_type: VegType | None = None
    jain_friendly: bool | None = None
    min_spice_level: int | None = None
    max_spice_level: int | None = None
    exclude_allergens: list[Allergen] = Field(default_factory=list)
    include_unknown_allergens: bool = False
    max_price: PositiveMoneyAmount | None = None
    min_rating: float | None = None
    search: str | None = None
    sort_by: MenuSortField = "rating"
    sort_order: SortOrder = "desc"


class RestaurantMenuResponse(BaseModel):
    """Paginated menu listing for a single verified restaurant."""

    model_config = ConfigDict(extra="forbid")

    restaurant_id: RestaurantId
    items: list[MenuDishResponse]
    pagination: PaginationMeta
    filters: AppliedMenuFilters
