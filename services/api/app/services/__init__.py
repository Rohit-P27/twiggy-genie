"""Minimal services package for transactional domain invariants."""

from app.services.order_lifecycle import ALLOWED_ORDER_TRANSITIONS, transition_order_status

__all__ = [
    "ALLOWED_ORDER_TRANSITIONS",
    "transition_order_status",
]
