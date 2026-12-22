"""Authenticated persistent shopping cart endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_app_settings, get_current_time, get_current_user
from app.core.config import Settings
from app.db.models import UserModel
from app.db.session import get_db_session
from app.repositories import CartNotActiveError, CrossRestaurantCartError
from app.schemas.cart import (
    CartAddItemApiRequest,
    CartDetailResponse,
    CartUpdateQuantityApiRequest,
)
from app.services.cart_service import (
    CartConflictError,
    CartItemNotFoundError,
    DishNotFoundError,
    RestaurantUnavailableError,
    add_cart_item,
    clear_cart,
    get_cart,
    remove_cart_item,
    update_cart_item,
)
from app.services.profile_service import AddressNotFoundError
from app.services.safety_service import SafetyViolationError


def _safety_http_exception(exc: SafetyViolationError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "message": str(exc),
            "safety_decision": exc.decision.model_dump(mode="json"),
        },
    )


router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get(
    "",
    response_model=CartDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve the authenticated user's active cart",
)
def read_cart(
    address_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> CartDetailResponse:
    """Return active cart totals and an optional Phase 08 ETA estimate."""
    try:
        return get_cart(
            session,
            user_id=current_user.id,
            address_id=address_id,
            now=now,
            settings=settings,
        )
    except AddressNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found.",
        ) from exc


@router.post(
    "/items",
    response_model=CartDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Add a dish to the authenticated user's active cart",
)
def post_cart_item(
    payload: CartAddItemApiRequest,
    address_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> CartDetailResponse:
    """Add a dish (or increment its quantity if already present) using persisted DB pricing."""
    try:
        return add_cart_item(
            session,
            user_id=current_user.id,
            dish_id=payload.dish_id,
            quantity=payload.quantity,
            address_id=address_id,
            now=now,
            settings=settings,
        )
    except (DishNotFoundError, AddressNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (
        CrossRestaurantCartError,
        RestaurantUnavailableError,
        CartNotActiveError,
        CartConflictError,
    ) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SafetyViolationError as exc:
        raise _safety_http_exception(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.patch(
    "/items/{dish_id}",
    response_model=CartDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Update an item's quantity in the authenticated user's active cart",
)
def patch_cart_item(
    dish_id: str,
    payload: CartUpdateQuantityApiRequest,
    address_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> CartDetailResponse:
    """Set quantity for an existing cart item; no-op updates leave cart.version unchanged."""
    try:
        return update_cart_item(
            session,
            user_id=current_user.id,
            dish_id=dish_id,
            quantity=payload.quantity,
            address_id=address_id,
            now=now,
            settings=settings,
        )
    except (CartItemNotFoundError, AddressNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (CartNotActiveError, CartConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SafetyViolationError as exc:
        raise _safety_http_exception(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.delete(
    "/items/{dish_id}",
    response_model=CartDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Remove a dish from the authenticated user's active cart",
)
def delete_cart_item(
    dish_id: str,
    address_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> CartDetailResponse:
    """Remove a single dish while preserving the active cart and its restaurant."""
    try:
        return remove_cart_item(
            session,
            user_id=current_user.id,
            dish_id=dish_id,
            address_id=address_id,
            now=now,
            settings=settings,
        )
    except (CartItemNotFoundError, AddressNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (CartNotActiveError, CartConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.delete(
    "",
    response_model=CartDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Clear all items from the authenticated user's active cart",
)
def delete_cart(
    address_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> CartDetailResponse:
    """Clear all items from the active cart while keeping it ACTIVE."""
    try:
        return clear_cart(
            session,
            user_id=current_user.id,
            address_id=address_id,
            now=now,
            settings=settings,
        )
    except AddressNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (CartNotActiveError, CartConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
