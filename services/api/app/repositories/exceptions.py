"""Domain-integrity exceptions raised by repository write checks."""

from __future__ import annotations


class OwnershipIntegrityError(ValueError):
    """Raised when an operation attempts to link or mutate another user's resource."""


class CartNotActiveError(ValueError):
    """Raised when attempting to mutate or confirm a non-ACTIVE cart."""


class InvalidOrderTransitionError(ValueError):
    """Raised when an order lifecycle transition violates allowed state rules."""
