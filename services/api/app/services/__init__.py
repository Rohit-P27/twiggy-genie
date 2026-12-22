"""Services package for transactional domain, auth, profile, and address logic."""

from app.services.auth_service import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    authenticate_user,
    register_user,
)
from app.services.menu_service import MenuValidationError, get_restaurant_menu
from app.services.opening_hours import (
    IST,
    IST_TIMEZONE_NAME,
    ScheduleStatus,
    evaluate_availability,
    parse_open_hours,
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
from app.services.restaurant_service import (
    RestaurantNotFoundError,
    discover_restaurants,
    get_restaurant_detail,
    list_cities,
    list_cuisines,
)

__all__ = [
    "ALLOWED_ORDER_TRANSITIONS",
    "AddressNotFoundError",
    "DefaultAddressConflictError",
    "EmailAlreadyRegisteredError",
    "IST",
    "IST_TIMEZONE_NAME",
    "InvalidCredentialsError",
    "MenuValidationError",
    "ProfileValidationError",
    "RestaurantNotFoundError",
    "ScheduleStatus",
    "authenticate_user",
    "create_address",
    "delete_address",
    "discover_restaurants",
    "evaluate_availability",
    "get_address",
    "get_or_create_profile",
    "get_restaurant_detail",
    "get_restaurant_menu",
    "list_addresses",
    "list_cities",
    "list_cuisines",
    "parse_open_hours",
    "register_user",
    "set_default_address",
    "transition_order_status",
    "update_address",
    "update_profile",
]
