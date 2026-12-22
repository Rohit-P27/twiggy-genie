"""Restaurant discovery service: filtering, pagination, sorting, and schedule availability."""

from __future__ import annotations

import math
from datetime import datetime

from sqlalchemy.orm import Session

from app.db.models import RestaurantModel
from app.repositories import RestaurantRepository
from app.schemas.restaurant import (
    AppliedRestaurantFilters,
    PaginationMeta,
    RestaurantDetailResponse,
    RestaurantDiscoveryItem,
    RestaurantListResponse,
    RestaurantSortField,
    SortOrder,
)
from app.services.opening_hours import evaluate_availability


class RestaurantNotFoundError(LookupError):
    """Raised when a requested restaurant ID does not exist in the catalog."""


def _default_sort_order(sort_by: RestaurantSortField) -> SortOrder:
    return "desc" if sort_by == "rating" else "asc"


def _normalize_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _to_discovery_item(restaurant: RestaurantModel, *, now: datetime) -> RestaurantDiscoveryItem:
    status = evaluate_availability(
        is_open=restaurant.is_open,
        open_hours=restaurant.open_hours,
        now=now,
    )
    return RestaurantDiscoveryItem(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        description=restaurant.description,
        lat=restaurant.lat,
        lng=restaurant.lng,
        rating=restaurant.rating,
        open_hours=restaurant.open_hours,
        is_open=restaurant.is_open,
        price_band=restaurant.price_band,
        is_within_hours=status.is_within_hours,
        schedule_valid=status.schedule_valid,
        is_available_now=status.is_available_now,
        timezone=status.timezone,
        evaluated_at=status.evaluated_at,
    )


def discover_restaurants(
    session: Session,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    search: str | None = None,
    min_rating: float | None = None,
    max_price_band: int | None = None,
    operational_only: bool = False,
    open_now: bool = False,
    sort_by: RestaurantSortField = "rating",
    sort_order: SortOrder | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime,
) -> RestaurantListResponse:
    """Query restaurants with composable filters, deterministic sorting, and pagination.

    When `open_now=True`, both operational availability (`is_open=True`) AND
    schedule validity/window at `now` (Asia/Kolkata) are required. Distinct
    `open_hours` strings are evaluated with the exact opening-hours engine and
    passed as a parameterized SQL `IN` clause so counting and pagination remain
    inside the database with zero full-table loads.
    """
    norm_city = _normalize_optional_text(city)
    norm_cuisine = _normalize_optional_text(cuisine)
    norm_search = _normalize_optional_text(search)
    resolved_order: SortOrder = sort_order or _default_sort_order(sort_by)
    effective_operational = operational_only or open_now

    repo = RestaurantRepository(session)
    allowed_schedules: list[str] | None = None
    if open_now:
        distinct_schedules = repo.list_distinct_open_hours()
        allowed_schedules = [
            sched
            for sched in distinct_schedules
            if evaluate_availability(is_open=True, open_hours=sched, now=now).is_within_hours
            is True
        ]

    offset = (page - 1) * page_size
    rows, total = repo.search_restaurants(
        city=norm_city,
        cuisine=norm_cuisine,
        search=norm_search,
        min_rating=min_rating,
        max_price_band=max_price_band,
        operational_only=effective_operational,
        allowed_open_hours=allowed_schedules,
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
    filters = AppliedRestaurantFilters(
        city=norm_city,
        cuisine=norm_cuisine,
        search=norm_search,
        min_rating=min_rating,
        max_price_band=max_price_band,
        operational_only=effective_operational,
        open_now=open_now,
        sort_by=sort_by,
        sort_order=resolved_order,
    )
    return RestaurantListResponse(
        items=[_to_discovery_item(row, now=now) for row in rows],
        pagination=pagination,
        filters=filters,
    )


def get_restaurant_detail(
    session: Session,
    *,
    restaurant_id: str,
    now: datetime,
) -> RestaurantDetailResponse:
    """Return full restaurant details enriched with Asia/Kolkata opening status."""
    restaurant = RestaurantRepository(session).get_by_id(restaurant_id)
    if restaurant is None:
        raise RestaurantNotFoundError("Restaurant not found.")
    item = _to_discovery_item(restaurant, now=now)
    return RestaurantDetailResponse(**item.model_dump())


def list_cities(session: Session) -> list[str]:
    """Return distinct cities from persisted restaurant rows."""
    return RestaurantRepository(session).list_distinct_cities()


def list_cuisines(session: Session) -> list[str]:
    """Return distinct cuisines from persisted restaurant rows."""
    return RestaurantRepository(session).list_distinct_cuisines()
