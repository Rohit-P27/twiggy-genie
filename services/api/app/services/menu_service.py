"""Menu discovery service with conservative allergen-safety semantics."""

from __future__ import annotations

import math
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.models import DishModel
from app.domain.enums import Allergen, VegType
from app.repositories import DishRepository, RestaurantRepository
from app.schemas.dish import (
    AllergenInfoStatus,
    AppliedMenuFilters,
    MenuDishResponse,
    MenuSortField,
    RestaurantMenuResponse,
)
from app.schemas.restaurant import PaginationMeta, SortOrder
from app.services.restaurant_service import RestaurantNotFoundError

_UNKNOWN_ALLERGEN_NOTICE = (
    "Allergen information not declared in source data; cannot confirm absence of allergens."
)
_DECLARED_FILTERED_NOTICE = "No selected allergens listed in declared allergen data."
_DECLARED_DEFAULT_NOTICE = "Based on declared allergen data in source catalog."


class MenuValidationError(ValueError):
    """Raised when menu filter parameters violate cross-field business rules."""


def _default_menu_sort_order(sort_by: MenuSortField) -> SortOrder:
    return "desc" if sort_by == "rating" else "asc"


def _normalize_search(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _to_menu_dish(dish: DishModel, *, allergen_filter_active: bool) -> MenuDishResponse:
    allergens = [Allergen(item) for item in dish.allergens]
    if not allergens:
        status: AllergenInfoStatus = "unknown"
        notice = _UNKNOWN_ALLERGEN_NOTICE
    elif allergen_filter_active:
        status = "declared"
        notice = _DECLARED_FILTERED_NOTICE
    else:
        status = "declared"
        notice = _DECLARED_DEFAULT_NOTICE

    return MenuDishResponse(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=dish.name,
        veg_type=VegType(dish.veg_type),
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=allergens,
        price=dish.price,
        prep_minutes=dish.prep_minutes,
        rating=dish.rating,
        allergen_info_status=status,
        allergen_notice=notice,
    )


def get_restaurant_menu(
    session: Session,
    *,
    restaurant_id: str,
    veg_type: VegType | None = None,
    jain_friendly: bool | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    exclude_allergens: list[Allergen] | None = None,
    include_unknown_allergens: bool = False,
    max_price: Decimal | None = None,
    min_rating: float | None = None,
    search: str | None = None,
    sort_by: MenuSortField = "rating",
    sort_order: SortOrder | None = None,
    page: int = 1,
    page_size: int = 20,
) -> RestaurantMenuResponse:
    """Return a filtered, sorted, paginated menu for an existing restaurant."""
    if (
        min_spice_level is not None
        and max_spice_level is not None
        and min_spice_level > max_spice_level
    ):
        raise MenuValidationError("min_spice_level cannot exceed max_spice_level.")

    if RestaurantRepository(session).get_by_id(restaurant_id) is None:
        raise RestaurantNotFoundError("Restaurant not found.")

    norm_search = _normalize_search(search)
    resolved_order: SortOrder = sort_order or _default_menu_sort_order(sort_by)
    unique_excluded = sorted(set(exclude_allergens or []), key=lambda item: item.value)
    allergen_filter_active = bool(unique_excluded)

    offset = (page - 1) * page_size
    rows, total = DishRepository(session).search_menu_for_restaurant(
        restaurant_id,
        veg_type=veg_type.value if veg_type is not None else None,
        jain_friendly=jain_friendly,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        exclude_allergens=[item.value for item in unique_excluded] or None,
        include_unknown_allergens=include_unknown_allergens,
        max_price=max_price,
        min_rating=min_rating,
        search=norm_search,
        sort_by=sort_by,
        sort_order=resolved_order,
        limit=page_size,
        offset=offset,
    )

    total_pages = math.ceil(total / page_size) if total > 0 else 0
    pagination = PaginationMeta(
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_previous=page > 1 and total_pages > 0,
    )
    filters = AppliedMenuFilters(
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        exclude_allergens=unique_excluded,
        include_unknown_allergens=include_unknown_allergens,
        max_price=max_price,
        min_rating=min_rating,
        search=norm_search,
        sort_by=sort_by,
        sort_order=resolved_order,
    )
    return RestaurantMenuResponse(
        restaurant_id=restaurant_id,
        items=[_to_menu_dish(row, allergen_filter_active=allergen_filter_active) for row in rows],
        pagination=pagination,
        filters=filters,
    )
