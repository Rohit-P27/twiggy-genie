"""Services package for transactional domain and authentication logic."""

from app.services.auth_service import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    authenticate_user,
    register_user,
)
from app.services.order_lifecycle import ALLOWED_ORDER_TRANSITIONS, transition_order_status

__all__ = [
    "ALLOWED_ORDER_TRANSITIONS",
    "EmailAlreadyRegisteredError",
    "InvalidCredentialsError",
    "authenticate_user",
    "register_user",
    "transition_order_status",
]
