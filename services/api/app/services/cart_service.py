"""Transactional persistent cart service with ownership, pricing, and ETA integration."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AddressModel, CartModel
from app.repositories import (
    CartRepository,
    CrossRestaurantCartError,
    DishRepository,
    RestaurantRepository,
    UserRepository,
)
from app.schemas.auth import _ensure_utc
from app.schemas.cart import (
    CartAddressSummary,
    CartDetailResponse,
    CartDishItemResponse,
    CartRestaurantSummary,
)
from app.services.delivery_service import (
    DeliveryEstimateError,
    InvalidCoordinatesError,
    MissingCoordinatesError,
    estimate_delivery,
)
from app.services.profile_service import AddressNotFoundError
from app.services.safety_service import (
    SafetyViolationError,
    evaluate_cart_safety,
    get_effective_safety_profile,
)


class DishNotFoundError(LookupError):
    """Raised when a requested dish does not exist in the catalog."""


class CartItemNotFoundError(LookupError):
    """Raised when a dish is not present in the authenticated user's active cart."""


class RestaurantUnavailableError(ValueError):
    """Raised when adding a dish from an operationally closed restaurant."""


class CartConflictError(RuntimeError):
    """Raised when concurrent cart mutations conflict on uniqueness or locks."""


class CartValidationError(ValueError):
    """Raised when a cart mutation violates quantity or pricing invariants."""


def _resolve_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None,
) -> AddressModel | None:
    user_repo = UserRepository(session)
    if address_id is not None:
        addr = user_repo.get_address_for_user(user_id=user_id, address_id=address_id)
        if addr is None:
            raise AddressNotFoundError("Address not found.")
        return addr

    profile = user_repo.get_profile(user_id)
    if profile is None or profile.default_address_id is None:
        return None
    return user_repo.get_address_for_user(user_id=user_id, address_id=profile.default_address_id)


def _build_cart_response(
    session: Session,
    *,
    user_id: uuid.UUID,
    cart: CartModel | None,
    address_id: uuid.UUID | None,
    now: datetime,
    settings: Settings | None = None,
) -> CartDetailResponse:
    selected_address = _resolve_address(session, user_id=user_id, address_id=address_id)
    addr_summary = (
        CartAddressSummary(
            id=selected_address.id,
            label=selected_address.label,
            line1=selected_address.line1,
            city=selected_address.city,
            state=selected_address.state,
            country=selected_address.country,
            pincode=selected_address.pincode,
            has_coordinates=(selected_address.lat is not None and selected_address.lng is not None),
        )
        if selected_address is not None
        else None
    )

    if cart is None:
        return CartDetailResponse(
            cart_id=None,
            version=0,
            status="EMPTY",
            restaurant_id=None,
            restaurant=None,
            items=[],
            subtotal=Decimal("0.00"),
            delivery_address=addr_summary,
            delivery_estimate=None,
            delivery_estimate_unavailable_reason=None,
            updated_at=None,
        )

    sorted_items = sorted(cart.items, key=lambda row: row.dish_id)
    item_responses = [
        CartDishItemResponse(
            dish_id=item.dish_id,
            dish_name=item.dish.name,
            quantity=item.quantity,
            unit_price=item.unit_price,
            item_subtotal=item.item_subtotal,
        )
        for item in sorted_items
    ]
    subtotal = sum((item.item_subtotal for item in item_responses), Decimal("0.00"))
    rest = cart.restaurant
    rest_summary = CartRestaurantSummary(
        id=rest.id,
        name=rest.name,
        city=rest.city,
        cuisine=rest.cuisine,
        is_open=rest.is_open,
        open_hours=rest.open_hours,
    )

    delivery_estimate = None
    unavailable_reason: str | None = None
    if item_responses and selected_address is not None:
        try:
            delivery_estimate = estimate_delivery(
                session,
                restaurant_id=cart.restaurant_id,
                address_id=selected_address.id,
                dish_ids=[item.dish_id for item in item_responses],
                user_id=user_id,
                settings=settings,
                calculated_at=now,
            )
        except (MissingCoordinatesError, InvalidCoordinatesError, DeliveryEstimateError) as exc:
            unavailable_reason = str(exc)
        except ValidationError:
            unavailable_reason = (
                "Delivery estimate is unavailable for the selected restaurant and address distance."
            )

    return CartDetailResponse(
        cart_id=cart.id,
        version=cart.version,
        status=cart.status,  # type: ignore[arg-type]
        restaurant_id=cart.restaurant_id,
        restaurant=rest_summary,
        items=item_responses,
        subtotal=subtotal,
        delivery_address=addr_summary,
        delivery_estimate=delivery_estimate,
        delivery_estimate_unavailable_reason=unavailable_reason,
        updated_at=_ensure_utc(cart.updated_at),
    )


def get_cart(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None = None,
    now: datetime,
    settings: Settings | None = None,
) -> CartDetailResponse:
    """Return the authenticated user's active cart (or an explicit empty response)."""
    cart = CartRepository(session).get_active_for_user(user_id)
    return _build_cart_response(
        session,
        user_id=user_id,
        cart=cart,
        address_id=address_id,
        now=now,
        settings=settings,
    )


def add_cart_item(
    session: Session,
    *,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int,
    address_id: uuid.UUID | None = None,
    now: datetime,
    settings: Settings | None = None,
) -> CartDetailResponse:
    """Add a dish (or increment its quantity) inside a locked transaction."""
    dish = DishRepository(session).get_by_id(dish_id)
    if dish is None:
        raise DishNotFoundError("Dish not found.")

    restaurant = RestaurantRepository(session).get_by_id(dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise RestaurantUnavailableError("Restaurant is currently unavailable to accept orders.")

    # Validate caller-supplied address ownership before mutating or committing
    # the cart so an unauthorized/unknown address_id never leaves partial state.
    if address_id is not None:
        _resolve_address(session, user_id=user_id, address_id=address_id)

    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)
    try:
        # Serialize concurrent cart creation/mutation per user on PostgreSQL.
        user_repo.lock_user_for_update(user_id)
        cart = cart_repo.get_active_for_user_for_update(user_id)
        if cart is None:
            cart = cart_repo.create_cart(user_id=user_id, restaurant_id=dish.restaurant_id)
        elif dish.restaurant_id != cart.restaurant_id:
            raise CrossRestaurantCartError(
                f"Active cart belongs to restaurant '{cart.restaurant_id}'; "
                f"cannot add dish from '{dish.restaurant_id}'."
            )

        cart_repo.add_or_increment_item(cart=cart, dish=dish, quantity=quantity)

        # Re-read flushed cart items, authoritative dishes, and profile for FULL cart safety.
        flushed_items = cart_repo.list_items(cart.id)
        projected_ids = sorted({item.dish_id for item in flushed_items})
        dish_map = {row.id: row for row in DishRepository(session).get_by_ids(projected_ids)}
        projected_pairs = [
            (dish_map[item.dish_id], item.quantity)
            for item in flushed_items
            if item.dish_id in dish_map
        ]
        diet, excluded_allergens, default_budget = get_effective_safety_profile(session, user_id)
        decision = evaluate_cart_safety(
            dishes_and_quantities=projected_pairs,
            diet=diet,
            excluded_allergens=excluded_allergens,
            default_budget=default_budget,
            is_order_attempt=False,
        )
        if not decision.eligible:
            raise SafetyViolationError(decision)

        session.commit()
    except ValueError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CartConflictError("Concurrent cart update conflicted; please retry.") from exc

    session.expire_all()
    refreshed = cart_repo.get_active_for_user(user_id)
    return _build_cart_response(
        session,
        user_id=user_id,
        cart=refreshed,
        address_id=address_id,
        now=now,
        settings=settings,
    )


def update_cart_item(
    session: Session,
    *,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int,
    address_id: uuid.UUID | None = None,
    now: datetime,
    settings: Settings | None = None,
) -> CartDetailResponse:
    """Update the quantity of an existing dish in the user's active cart."""
    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)
    try:
        user_repo.lock_user_for_update(user_id)
        cart = cart_repo.get_active_for_user_for_update(user_id)
        if cart is None:
            raise CartItemNotFoundError("Cart item not found.")

        updated = cart_repo.update_item_quantity(cart=cart, dish_id=dish_id, quantity=quantity)
        if updated is None:
            raise CartItemNotFoundError("Cart item not found.")

        # Revalidate the COMPLETE flushed projected cart against the user's current profile.
        flushed_items = cart_repo.list_items(cart.id)
        projected_ids = sorted({item.dish_id for item in flushed_items})
        dish_map = {row.id: row for row in DishRepository(session).get_by_ids(projected_ids)}
        projected_pairs = [
            (dish_map[item.dish_id], item.quantity)
            for item in flushed_items
            if item.dish_id in dish_map
        ]
        diet, excluded_allergens, default_budget = get_effective_safety_profile(session, user_id)
        decision = evaluate_cart_safety(
            dishes_and_quantities=projected_pairs,
            diet=diet,
            excluded_allergens=excluded_allergens,
            default_budget=default_budget,
            is_order_attempt=False,
        )
        if not decision.eligible:
            raise SafetyViolationError(decision)

        session.commit()
    except (CartItemNotFoundError, ValueError):
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CartConflictError("Concurrent cart update conflicted; please retry.") from exc

    session.expire_all()
    refreshed = cart_repo.get_active_for_user(user_id)
    return _build_cart_response(
        session,
        user_id=user_id,
        cart=refreshed,
        address_id=address_id,
        now=now,
        settings=settings,
    )


def remove_cart_item(
    session: Session,
    *,
    user_id: uuid.UUID,
    dish_id: str,
    address_id: uuid.UUID | None = None,
    now: datetime,
    settings: Settings | None = None,
) -> CartDetailResponse:
    """Remove a single dish from the user's active cart (preserves cart restaurant)."""
    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)
    try:
        user_repo.lock_user_for_update(user_id)
        cart = cart_repo.get_active_for_user_for_update(user_id)
        if cart is None:
            raise CartItemNotFoundError("Cart item not found.")

        removed = cart_repo.remove_item(cart=cart, dish_id=dish_id)
        if not removed:
            raise CartItemNotFoundError("Cart item not found.")
        session.commit()
    except CartItemNotFoundError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CartConflictError("Concurrent cart update conflicted; please retry.") from exc

    session.expire_all()
    refreshed = cart_repo.get_active_for_user(user_id)
    return _build_cart_response(
        session,
        user_id=user_id,
        cart=refreshed,
        address_id=address_id,
        now=now,
        settings=settings,
    )


def clear_cart(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None = None,
    now: datetime,
    settings: Settings | None = None,
) -> CartDetailResponse:
    """Remove all items from the user's active cart without deactivating it."""
    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)
    try:
        user_repo.lock_user_for_update(user_id)
        cart = cart_repo.get_active_for_user_for_update(user_id)
        if cart is not None:
            cart_repo.clear_items(cart=cart)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise CartConflictError("Concurrent cart update conflicted; please retry.") from exc

    session.expire_all()
    refreshed = cart_repo.get_active_for_user(user_id)
    return _build_cart_response(
        session,
        user_id=user_id,
        cart=refreshed,
        address_id=address_id,
        now=now,
        settings=settings,
    )
