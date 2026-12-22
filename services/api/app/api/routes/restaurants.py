"""Public restaurant discovery endpoints (no authentication required for browsing)."""

from __future__ import annotations

import math
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_time
from app.db.session import get_db_session
from app.schemas.restaurant import (
    RestaurantDetailResponse,
    RestaurantListResponse,
    RestaurantSortField,
    SortOrder,
)
from app.services.restaurant_service import (
    RestaurantNotFoundError,
    discover_restaurants,
    get_restaurant_detail,
    list_cities,
    list_cuisines,
)

router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get(
    "",
    response_model=RestaurantListResponse,
    status_code=status.HTTP_200_OK,
    summary="Discover and filter restaurants",
)
def search_restaurants(
    city: str | None = Query(default=None, max_length=100),
    cuisine: str | None = Query(default=None, max_length=100),
    search: str | None = Query(default=None, max_length=120),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    max_price_band: int | None = Query(default=None, ge=1, le=3),
    operational_only: bool = Query(default=False),
    open_now: bool = Query(default=False),
    sort_by: RestaurantSortField = Query(default="rating"),  # noqa: B008
    sort_order: SortOrder | None = Query(default=None),  # noqa: B008
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_db_session),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> RestaurantListResponse:
    """Search, filter, sort, and paginate restaurants with Asia/Kolkata availability."""
    if min_rating is not None and not math.isfinite(min_rating):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_rating must be a finite number between 0 and 5.",
        )

    return discover_restaurants(
        session,
        city=city,
        cuisine=cuisine,
        search=search,
        min_rating=min_rating,
        max_price_band=max_price_band,
        operational_only=operational_only,
        open_now=open_now,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
        now=now,
    )


# Declare static routes before `/{restaurant_id}` so they are not captured as IDs.
@router.get(
    "/cities",
    response_model=list[str],
    status_code=status.HTTP_200_OK,
    summary="List supported cities derived from persisted restaurants",
)
def get_cities(
    session: Session = Depends(get_db_session),  # noqa: B008
) -> list[str]:
    return list_cities(session)


@router.get(
    "/cuisines",
    response_model=list[str],
    status_code=status.HTTP_200_OK,
    summary="List available cuisines derived from persisted restaurants",
)
def get_cuisines(
    session: Session = Depends(get_db_session),  # noqa: B008
) -> list[str]:
    return list_cuisines(session)


@router.get(
    "/{restaurant_id}",
    response_model=RestaurantDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get detailed information for a single restaurant",
)
def get_restaurant(
    restaurant_id: str,
    session: Session = Depends(get_db_session),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> RestaurantDetailResponse:
    try:
        return get_restaurant_detail(session, restaurant_id=restaurant_id, now=now)
    except RestaurantNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Restaurant not found.",
        ) from exc
