"""Authenticated order retrieval and cancellation endpoints.

NOTE: Order placement (`POST /api/orders`) is intentionally NOT exposed in Phase 10
so future orders must flow through the Phase 15 confirmation workflow.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_time, get_current_user
from app.db.models import UserModel
from app.db.session import get_db_session
from app.repositories import InvalidOrderTransitionError
from app.schemas.order import CancelOrderRequest, OrderDetailApiResponse, OrderListApiResponse
from app.services.order_service import (
    OrderConflictError,
    OrderNotFoundError,
    cancel_user_order,
    get_user_order,
    list_user_orders,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.get(
    "",
    response_model=OrderListApiResponse,
    status_code=status.HTTP_200_OK,
    summary="List the authenticated user's orders",
)
def read_orders(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> OrderListApiResponse:
    """Return newest-first paginated orders owned by the authenticated user."""
    return list_user_orders(
        session,
        user_id=current_user.id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{order_id}",
    response_model=OrderDetailApiResponse,
    status_code=status.HTTP_200_OK,
    summary="Get details and delivery status for a single order",
)
def read_order(
    order_id: str,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> OrderDetailApiResponse:
    """Return an owned order's snapshots and delivery status; 404 otherwise."""
    try:
        return get_user_order(session, user_id=current_user.id, order_id=order_id)
    except OrderNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        ) from exc


@router.post(
    "/{order_id}/cancel",
    response_model=OrderDetailApiResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel an eligible PLACED order",
)
def cancel_order(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    now: datetime = Depends(get_current_time),  # noqa: B008
) -> OrderDetailApiResponse:
    """Cancel an owned PLACED order; rejects already-cancelled or progressed orders with 409."""
    reason = payload.reason if payload is not None else None
    try:
        return cancel_user_order(
            session,
            user_id=current_user.id,
            order_id=order_id,
            reason=reason,
            now=now,
        )
    except OrderNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        ) from exc
    except (InvalidOrderTransitionError, OrderConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
