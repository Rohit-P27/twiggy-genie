"""Public restaurant discovery endpoints (no authentication required for browsing)."""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_time
from app.db.session import get_db_session
from app.domain.enums import Allergen, VegType
from app.schemas.dish import MenuSortField, RestaurantMenuResponse
from app.schemas.restaurant import (
    RestaurantDetailResponse,
    RestaurantListResponse,
    RestaurantSortField,
    SortOrder,
)
from app.services.menu_service import MenuValidationError, get_restaurant_menu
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


def _parse_max_price(raw_price: str | None) -> Decimal | None:
    """Strictly parse positive INR decimal query values without float rounding or booleans."""
    if raw_price is None:
        return None
    stripped = raw_price.strip()
    if not stripped or stripped.lower() in {"true", "false", "nan", "inf", "-inf", "infinity"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="max_price must be a positive decimal amount with at most 2 decimal places.",
        )
    try:
        parsed = Decimal(stripped)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="max_price must be a positive decimal amount with at most 2 decimal places.",
        ) from exc

    if not parsed.is_finite() or parsed <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="max_price must be greater than 0.",
        )
    sign, digits, exponent = parsed.as_tuple()
    if isinstance(exponent, int) and exponent < -2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="max_price must have at most 2 decimal places.",
        )
    if len(digits) > 12:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="max_price exceeds supported precision.",
        )
    return parsed


@router.get(
    "/{restaurant_id}/menu",
    response_model=RestaurantMenuResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve and filter a restaurant's menu",
)
def get_menu(
    restaurant_id: str,
    veg_type: VegType | None = Query(default=None),  # noqa: B008
    jain_friendly: bool | None = Query(default=None),
    min_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: list[Allergen] | None = Query(default=None),  # noqa: B008
    include_unknown_allergens: bool = Query(default=False),
    max_price: str | None = Query(default=None, max_length=32),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    search: str | None = Query(default=None, max_length=120),
    sort_by: MenuSortField = Query(default="rating"),  # noqa: B008
    sort_order: SortOrder | None = Query(default=None),  # noqa: B008
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_db_session),  # noqa: B008
) -> RestaurantMenuResponse:
    """Return paginated dishes with conservative allergen-safety filtering."""
    if min_rating is not None and not math.isfinite(min_rating):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_rating must be a finite number between 0 and 5.",
        )
    parsed_max_price = _parse_max_price(max_price)

    try:
        return get_restaurant_menu(
            session,
            restaurant_id=restaurant_id,
            veg_type=veg_type,
            jain_friendly=jain_friendly,
            min_spice_level=min_spice_level,
            max_spice_level=max_spice_level,
            exclude_allergens=exclude_allergens,
            include_unknown_allergens=include_unknown_allergens,
            max_price=parsed_max_price,
            min_rating=min_rating,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        )
    except RestaurantNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Restaurant not found.",
        ) from exc
    except MenuValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
