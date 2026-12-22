"""Services package for transactional domain, auth, profile, and address logic."""

from app.services.auth_service import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    authenticate_user,
    register_user,
)
from app.services.order_lifecycle import ALLOWED_ORDER_TRANSITIONS, transition_order_status
from app.services.profile_service import (
    AddressNotFoundError,
    DefaultAddressConflictError,
    ProfileValidationError,
    create_address,
    delete_address,
    get_address,
    get_or_create_profile,
    list_addresses,
    set_default_address,
    update_address,
    update_profile,
)

__all__ = [
    "ALLOWED_ORDER_TRANSITIONS",
    "AddressNotFoundError",
    "DefaultAddressConflictError",
    "EmailAlreadyRegisteredError",
    "InvalidCredentialsError",
    "ProfileValidationError",
    "authenticate_user",
    "create_address",
    "delete_address",
    "get_address",
    "get_or_create_profile",
    "list_addresses",
    "register_user",
    "set_default_address",
    "transition_order_status",
    "update_address",
    "update_profile",
]
