"""Transactional order/delivery lifecycle transition enforcement.

`orders.status` is the single authoritative lifecycle status. The database
enforces equality with `deliveries.status` via the composite foreign key
`(order_id, status) -> orders(id, status) ON UPDATE CASCADE`. This module
validates legal transitions and records the corresponding delivery timestamp
atomically within the caller's database session/transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.db.models import DeliveryModel, OrderModel
from app.repositories.exceptions import InvalidOrderTransitionError

ALLOWED_ORDER_TRANSITIONS: dict[str, frozenset[str]] = {
    "PLACED": frozenset({"ACCEPTED", "CANCELLED"}),
    "ACCEPTED": frozenset({"PREPARING", "CANCELLED"}),
    "PREPARING": frozenset({"OUT_FOR_DELIVERY", "CANCELLED"}),
    "OUT_FOR_DELIVERY": frozenset({"DELIVERED", "CANCELLED"}),
    "DELIVERED": frozenset(),
    "CANCELLED": frozenset(),
}

# Customer-initiated cancellation is restricted strictly to PLACED orders.
USER_CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED"})

TERMINAL_ORDER_STATUSES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})

NEXT_SIMULATED_STATUS: dict[str, str] = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}

ACTIVE_ORDER_STATUSES: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
)

_DELIVERY_TIMESTAMP_COLUMNS: dict[str, str] = {
    "ACCEPTED": "accepted_at",
    "PREPARING": "preparing_at",
    "OUT_FOR_DELIVERY": "out_for_delivery_at",
    "DELIVERED": "delivered_at",
    "CANCELLED": "cancelled_at",
}


def transition_order_status(
    session: Session,
    *,
    order_id: str,
    user_id: uuid.UUID,
    target_status: str,
    cancellation_reason: str | None = None,
    note: str | None = None,
    now: datetime | None = None,
) -> OrderModel:
    """Validate and apply an order lifecycle transition atomically.

    Updates `orders.status` with an optimistic status predicate so concurrent
    conflicting transitions cannot silently overwrite one another. The DB
    composite FK cascades the new status onto `deliveries.status`, and the
    matching delivery lifecycle timestamp is updated in the same transaction.
    """
    if target_status not in ALLOWED_ORDER_TRANSITIONS:
        raise InvalidOrderTransitionError(f"Unknown order status '{target_status}'.")
    if cancellation_reason is not None and target_status != "CANCELLED":
        raise InvalidOrderTransitionError(
            "cancellation_reason is only allowed when transitioning to 'CANCELLED'."
        )

    order = session.scalar(
        select(OrderModel).where(
            OrderModel.id == order_id,
            OrderModel.user_id == user_id,
        )
    )
    if order is None:
        raise ValueError(f"Order '{order_id}' does not exist for user '{user_id}'.")

    current_status = order.status
    allowed = ALLOWED_ORDER_TRANSITIONS[current_status]
    if target_status not in allowed:
        raise InvalidOrderTransitionError(
            f"Illegal order status transition: '{current_status}' -> '{target_status}'."
        )

    ts = now or utc_now()
    order_values: dict[str, object] = {
        "status": target_status,
        "updated_at": ts,
    }
    if target_status == "CANCELLED" and cancellation_reason is not None:
        order_values["cancellation_reason"] = cancellation_reason

    result = session.execute(
        update(OrderModel)
        .where(
            OrderModel.id == order_id,
            OrderModel.user_id == user_id,
            OrderModel.status == current_status,
        )
        .values(**order_values)
    )
    if result.rowcount != 1:
        raise InvalidOrderTransitionError(
            f"Concurrent update changed order '{order_id}' away from '{current_status}'."
        )

    ts_col = _DELIVERY_TIMESTAMP_COLUMNS.get(target_status)
    if ts_col is not None:
        delivery_values: dict[str, object] = {
            ts_col: ts,
            "updated_at": ts,
        }
        if note is not None:
            delivery_values["note"] = note
        # status itself is already updated by ON UPDATE CASCADE from orders.status.
        session.execute(
            update(DeliveryModel)
            .where(DeliveryModel.order_id == order_id)
            .values(**delivery_values)
        )

    session.flush()
    session.expire_all()
    updated = session.scalar(
        select(OrderModel).where(
            OrderModel.id == order_id,
            OrderModel.user_id == user_id,
        )
    )
    assert updated is not None
    return updated
