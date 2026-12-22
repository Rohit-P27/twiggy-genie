"""Deterministic order-status simulator operating on persisted database orders.

Advances eligible non-terminal orders along:
`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`

This is strictly a local/internal development and testing simulator; it never
creates fake orders or represents real restaurant or courier acceptance.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.repositories import OrderRepository
from app.services.order_lifecycle import (
    ACTIVE_ORDER_STATUSES,
    NEXT_SIMULATED_STATUS,
    transition_order_status,
)
from app.services.order_service import OrderNotFoundError


@dataclass(frozen=True)
class SimulationStepResult:
    """Outcome of attempting to advance a single persisted order by one lifecycle step."""

    order_id: str
    previous_status: str
    new_status: str
    advanced: bool


def advance_order_once(
    session: Session,
    *,
    order_id: str,
    now: datetime | None = None,
) -> SimulationStepResult:
    """Advance a single persisted order by one valid step (idempotent at terminal states)."""
    repo = OrderRepository(session)
    order = repo.get_by_id_for_update(order_id)
    if order is None:
        session.rollback()
        raise OrderNotFoundError(f"Order '{order_id}' not found.")

    current = order.status
    next_status = NEXT_SIMULATED_STATUS.get(current)
    if next_status is None:
        # Terminal state (DELIVERED or CANCELLED): safe idempotent no-op.
        session.rollback()
        return SimulationStepResult(
            order_id=order_id,
            previous_status=current,
            new_status=current,
            advanced=False,
        )

    transition_order_status(
        session,
        order_id=order_id,
        user_id=order.user_id,
        target_status=next_status,
        note=f"Simulated progression: {current} -> {next_status}",
        now=now or utc_now(),
    )
    session.commit()
    return SimulationStepResult(
        order_id=order_id,
        previous_status=current,
        new_status=next_status,
        advanced=True,
    )


def advance_all_active_orders(
    session: Session,
    *,
    now: datetime | None = None,
) -> list[SimulationStepResult]:
    """Advance every non-terminal persisted order by one lifecycle step deterministically."""
    order_ids = OrderRepository(session).list_active_order_ids(ACTIVE_ORDER_STATUSES)
    ts = now or utc_now()
    return [advance_order_once(session, order_id=order_id, now=ts) for order_id in order_ids]
