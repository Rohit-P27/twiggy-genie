"""Transactional, single-use, snapshot-bound order confirmation engine (Phase 15).

Establishes the security boundary between previewing a cart and placing an order:
- ``preview_order()`` validates the cart, dishes, prices, restaurant availability,
  delivery address, ETA estimate, and Phase 11 safety rules, then issues a
  cryptographically unpredictable single-use confirmation bound to a canonical
  SHA-256 snapshot hash and timezone-aware UTC expiration.
- Standard preview NEVER silently authorizes orders strictly exceeding INR 2,000;
  it returns ``requires_additional_confirmation=True`` with ``confirmation_id=None``.
- ``confirm_and_place_order()`` locks the user, cart, and confirmation rows,
  re-validates every snapshot field and safety rule from persisted DB rows, and
  atomically consumes the confirmation while creating the order and delivery in
  one database transaction via ``create_order_from_cart()``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.base import utc_now
from app.db.models import AddressModel, DishModel, RestaurantModel
from app.repositories import (
    CartRepository,
    DishRepository,
    OrderConfirmationRepository,
    RestaurantRepository,
    UserRepository,
)
from app.schemas.auth import _ensure_utc
from app.schemas.cart import CartAddressSummary, CartRestaurantSummary
from app.schemas.order import (
    OrderDetailApiResponse,
    OrderDishSnapshotResponse,
    OrderPreviewApiResponse,
)
from app.services.cart_service import RestaurantUnavailableError
from app.services.delivery_service import (
    CrossRestaurantDishError,
    DeliveryEstimateError,
    InvalidCoordinatesError,
    MissingCoordinatesError,
    estimate_delivery,
)
from app.services.order_service import (
    EmptyCartError,
    OrderConflictError,
    OrderValidationError,
    create_order_from_cart,
)
from app.services.profile_service import AddressNotFoundError
from app.services.safety_service import (
    ADDITIONAL_CONFIRMATION_THRESHOLD,
    AdditionalConfirmationRequiredError,
    SafetyViolationError,
    evaluate_order_safety,
    get_effective_safety_profile,
)

DEFAULT_CONFIRMATION_TTL_MINUTES = 5
_ADDITIONAL_CONFIRMATION_REASON = (
    f"Orders strictly exceeding INR {ADDITIONAL_CONFIRMATION_THRESHOLD} require a separate "
    "explicit user confirmation step; standard preview does not authorize placement."
)


class ConfirmationError(ValueError):
    """Base error for rejected or invalid order confirmations."""


class ConfirmationNotFoundError(ConfirmationError):
    """Raised when a confirmation does not exist or does not belong to the caller."""


class ConfirmationExpiredError(ConfirmationError):
    """Raised when a confirmation's expiration timestamp has passed."""


class ConfirmationAlreadyConsumedError(ConfirmationError):
    """Raised when attempting to reuse an already-consumed confirmation."""


class ConfirmationMismatchError(ConfirmationError):
    """Raised when cart version, contents, prices, address, or safety state changed."""


def generate_confirmation_id() -> str:
    """Generate a cryptographically unpredictable confirmation ID (144 bits entropy)."""
    return f"CNF-{secrets.token_urlsafe(18)}"


def _validate_non_negative_decimal(value: Decimal, field_name: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < Decimal("0.00"):
        raise OrderValidationError(f"{field_name} must be a finite non-negative Decimal.")
    return value


def _normalize_money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def _resolve_preview_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None,
) -> AddressModel:
    user_repo = UserRepository(session)
    if address_id is not None:
        addr = user_repo.get_address_for_user(user_id=user_id, address_id=address_id)
        if addr is None:
            raise AddressNotFoundError("Address not found.")
        return addr

    profile = user_repo.get_profile(user_id)
    if profile is None or profile.default_address_id is None:
        raise AddressNotFoundError("Address not found.")
    addr = user_repo.get_address_for_user(user_id=user_id, address_id=profile.default_address_id)
    if addr is None:
        raise AddressNotFoundError("Address not found.")
    return addr


def compute_confirmation_snapshot_hash(
    *,
    confirmation_id: str,
    user_id: uuid.UUID,
    cart_id: uuid.UUID,
    cart_version: int,
    restaurant: RestaurantModel,
    address: AddressModel,
    items: list[tuple[DishModel, int, Decimal, Decimal]],
    subtotal: Decimal,
    delivery_fee: Decimal,
    tax_amount: Decimal,
    total_amount: Decimal,
    diet: str,
    excluded_allergens: list[str],
    requires_additional_confirmation: bool,
) -> str:
    """Compute a deterministic SHA-256 hash over every order-authorizing field."""
    canonical_payload: dict[str, Any] = {
        "confirmation_id": confirmation_id,
        "user_id": str(user_id),
        "cart_id": str(cart_id),
        "cart_version": cart_version,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "address": {
            "id": str(address.id),
            "label": address.label,
            "recipient_name": address.recipient_name,
            "phone": address.phone,
            "line1": address.line1,
            "line2": address.line2,
            "landmark": address.landmark,
            "city": address.city,
            "state": address.state,
            "pincode": address.pincode,
            "country": address.country,
            "lat": address.lat,
            "lng": address.lng,
        },
        "items": [
            {
                "dish_id": dish.id,
                "dish_name": dish.name,
                "quantity": qty,
                "unit_price": _normalize_money(unit_price),
                "item_subtotal": _normalize_money(line_subtotal),
            }
            for dish, qty, unit_price, line_subtotal in sorted(items, key=lambda row: row[0].id)
        ],
        "amounts": {
            "subtotal": _normalize_money(subtotal),
            "delivery_fee": _normalize_money(delivery_fee),
            "tax_amount": _normalize_money(tax_amount),
            "total_amount": _normalize_money(total_amount),
        },
        "safety": {
            "diet": diet.strip().lower(),
            "excluded_allergens": sorted(set(excluded_allergens)),
            "requires_additional_confirmation": requires_additional_confirmation,
        },
    }
    serialized = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _resolve_reference_time(now: datetime | None) -> datetime:
    if now is not None and (now.tzinfo is None or now.utcoffset() is None):
        raise OrderValidationError("Reference timestamp must be timezone-aware.")
    return (now or utc_now()).astimezone(UTC)


def _load_validated_cart_state(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None,
    delivery_fee: Decimal,
    tax_amount: Decimal,
    ts: datetime,
    settings: Settings,
) -> tuple[
    Any,
    RestaurantModel,
    AddressModel,
    list[tuple[DishModel, int, Decimal, Decimal]],
    Decimal,
    Decimal,
    Any,
    str | None,
    Any,
    str,
    list[str],
]:
    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)
    rest_repo = RestaurantRepository(session)
    dish_repo = DishRepository(session)

    user_repo.lock_user_for_update(user_id)
    cart = cart_repo.get_active_for_user_for_update(user_id)
    if cart is None or not cart.items:
        raise EmptyCartError("Active cart is missing or contains no items.")

    restaurant = rest_repo.get_by_id(cart.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise RestaurantUnavailableError("Restaurant is currently unavailable to accept orders.")

    address = _resolve_preview_address(session, user_id=user_id, address_id=address_id)

    cart_dish_ids = sorted({item.dish_id for item in cart.items})
    dishes = dish_repo.get_by_ids(cart_dish_ids)
    dish_map = {dish.id: dish for dish in dishes}
    missing = sorted(set(cart_dish_ids) - set(dish_map.keys()))
    if missing:
        raise OrderValidationError(f"Dish(es) no longer exist: {', '.join(missing)}.")

    foreign = sorted(d.id for d in dishes if d.restaurant_id != cart.restaurant_id)
    if foreign:
        raise CrossRestaurantDishError(
            f"Dish(es) do not belong to cart restaurant '{cart.restaurant_id}': "
            f"{', '.join(foreign)}."
        )

    line_items: list[tuple[DishModel, int, Decimal, Decimal]] = []
    subtotal = Decimal("0.00")
    safety_pairs: list[tuple[DishModel, int]] = []
    for cart_item in sorted(cart.items, key=lambda row: row.dish_id):
        auth_dish = dish_map[cart_item.dish_id]
        unit_price = Decimal(str(auth_dish.price))
        if not unit_price.is_finite() or unit_price <= Decimal("0.00"):
            raise OrderValidationError(f"Dish '{auth_dish.id}' has an invalid price.")
        line_subtotal = unit_price * cart_item.quantity
        subtotal += line_subtotal
        line_items.append((auth_dish, cart_item.quantity, unit_price, line_subtotal))
        safety_pairs.append((auth_dish, cart_item.quantity))

    total_amount = subtotal + delivery_fee + tax_amount
    diet, excluded_allergens, _budget = get_effective_safety_profile(session, user_id)
    safety_decision = evaluate_order_safety(
        session,
        user_id=user_id,
        dishes_and_quantities=safety_pairs,
        delivery_fee=delivery_fee,
        tax_amount=tax_amount,
    )

    delivery_estimate = None
    unavailable_reason: str | None = None
    try:
        delivery_estimate = estimate_delivery(
            session,
            restaurant_id=restaurant.id,
            address_id=address.id,
            dish_ids=cart_dish_ids,
            user_id=user_id,
            settings=settings,
            calculated_at=ts,
        )
    except (MissingCoordinatesError, InvalidCoordinatesError, DeliveryEstimateError) as exc:
        unavailable_reason = str(exc)

    return (
        cart,
        restaurant,
        address,
        line_items,
        subtotal,
        total_amount,
        delivery_estimate,
        unavailable_reason,
        safety_decision,
        diet,
        excluded_allergens,
    )


def preview_order(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID | None = None,
    delivery_fee: Decimal = Decimal("0.00"),
    tax_amount: Decimal = Decimal("0.00"),
    settings: Settings | None = None,
    now: datetime | None = None,
) -> OrderPreviewApiResponse:
    """Preview an active cart and issue a single-use confirmation if eligible.

    Orders strictly above INR 2,000 return ``requires_additional_confirmation=True``
    with ``confirmation_id=None`` so standard preview never silently authorizes
    a high-value order.
    """
    _validate_non_negative_decimal(delivery_fee, "delivery_fee")
    _validate_non_negative_decimal(tax_amount, "tax_amount")
    resolved_settings = settings or get_settings()
    ts = _resolve_reference_time(now)
    ttl_minutes = resolved_settings.order_confirmation_ttl_minutes

    try:
        (
            cart,
            restaurant,
            address,
            line_items,
            subtotal,
            total_amount,
            delivery_estimate,
            unavailable_reason,
            safety_decision,
            diet,
            excluded_allergens,
        ) = _load_validated_cart_state(
            session,
            user_id=user_id,
            address_id=address_id,
            delivery_fee=delivery_fee,
            tax_amount=tax_amount,
            ts=ts,
            settings=resolved_settings,
        )

        # Reject any real safety violation before issuing a confirmation record.
        if not safety_decision.eligible:
            only_additional = all(
                v.code == "ADDITIONAL_CONFIRMATION_REQUIRED" for v in safety_decision.violations
            )
            if not only_additional:
                raise SafetyViolationError(safety_decision)

        requires_additional = safety_decision.requires_additional_confirmation
        confirmation_id: str | None = None
        expires_at: datetime | None = None

        if not requires_additional:
            confirmation_id = generate_confirmation_id()
            expires_at = ts + timedelta(minutes=ttl_minutes)
            token_hash = compute_confirmation_snapshot_hash(
                confirmation_id=confirmation_id,
                user_id=user_id,
                cart_id=cart.id,
                cart_version=cart.version,
                restaurant=restaurant,
                address=address,
                items=line_items,
                subtotal=subtotal,
                delivery_fee=delivery_fee,
                tax_amount=tax_amount,
                total_amount=total_amount,
                diet=diet,
                excluded_allergens=excluded_allergens,
                requires_additional_confirmation=False,
            )
            OrderConfirmationRepository(session).create(
                confirmation_id=confirmation_id,
                user_id=user_id,
                cart_id=cart.id,
                cart_version=cart.version,
                token_hash=token_hash,
                snapshot_subtotal=subtotal,
                snapshot_delivery_fee=delivery_fee,
                snapshot_tax_amount=tax_amount,
                snapshot_total_amount=total_amount,
                created_at=ts,
                expires_at=expires_at,
            )
            session.commit()
        else:
            session.rollback()
    except IntegrityError as exc:
        session.rollback()
        raise OrderConflictError("Confirmation creation conflicted; please retry.") from exc
    except Exception:
        session.rollback()
        raise

    return OrderPreviewApiResponse(
        order_placed=False,
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        cart_id=cart.id,
        cart_version=cart.version,
        restaurant=CartRestaurantSummary(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            is_open=restaurant.is_open,
            open_hours=restaurant.open_hours,
        ),
        delivery_address=CartAddressSummary(
            id=address.id,
            label=address.label,
            line1=address.line1,
            city=address.city,
            state=address.state,
            country=address.country,
            pincode=address.pincode,
            has_coordinates=(address.lat is not None and address.lng is not None),
        ),
        items=[
            OrderDishSnapshotResponse(
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=qty,
                unit_price=unit_price,
                item_subtotal=line_subtotal,
            )
            for dish, qty, unit_price, line_subtotal in line_items
        ],
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        tax_amount=tax_amount,
        total_amount=total_amount,
        delivery_estimate=delivery_estimate,
        delivery_estimate_unavailable_reason=unavailable_reason,
        safety_decision=safety_decision,
        requires_additional_confirmation=requires_additional,
        additional_confirmation_reason=(
            _ADDITIONAL_CONFIRMATION_REASON if requires_additional else None
        ),
    )


def confirm_and_place_order(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID,
    confirmation_id: str,
    delivery_fee: Decimal = Decimal("0.00"),
    tax_amount: Decimal = Decimal("0.00"),
    settings: Settings | None = None,
    now: datetime | None = None,
) -> OrderDetailApiResponse:
    """Validate, atomically consume a confirmation, and place exactly one order.

    Re-validates the confirmation's ownership, expiration, consumption state,
    cart version, canonical snapshot hash, and backend safety rules under row
    locks before invoking ``create_order_from_cart()`` in the same transaction.
    """
    _validate_non_negative_decimal(delivery_fee, "delivery_fee")
    _validate_non_negative_decimal(tax_amount, "tax_amount")
    resolved_settings = settings or get_settings()
    ts = _resolve_reference_time(now)

    conf_repo = OrderConfirmationRepository(session)
    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)

    try:
        user_repo.lock_user_for_update(user_id)
        confirmation = conf_repo.get_by_id_for_user_for_update(
            user_id=user_id,
            confirmation_id=confirmation_id,
        )
        if confirmation is None:
            raise ConfirmationNotFoundError("Confirmation not found.")

        if confirmation.consumed_at is not None:
            raise ConfirmationAlreadyConsumedError("Confirmation has already been used.")

        expires_at = _ensure_utc(confirmation.expires_at)
        if expires_at <= ts:
            raise ConfirmationExpiredError("Confirmation has expired.")

        cart = cart_repo.get_active_for_user_for_update(user_id)
        if cart is None or not cart.items:
            raise EmptyCartError("Active cart is missing or contains no items.")

        if confirmation.cart_id != cart.id:
            raise ConfirmationMismatchError("Confirmation does not match the active cart.")

        if confirmation.cart_version != cart.version:
            raise ConfirmationMismatchError("Cart has changed since the preview was created.")

        (
            _locked_cart,
            restaurant,
            address,
            line_items,
            subtotal,
            total_amount,
            _delivery_estimate,
            _unavailable_reason,
            safety_decision,
            diet,
            excluded_allergens,
        ) = _load_validated_cart_state(
            session,
            user_id=user_id,
            address_id=address_id,
            delivery_fee=delivery_fee,
            tax_amount=tax_amount,
            ts=ts,
            settings=resolved_settings,
        )

        # Enforce safety & high-value threshold before consuming confirmation.
        if not safety_decision.eligible:
            only_additional = all(
                v.code == "ADDITIONAL_CONFIRMATION_REQUIRED" for v in safety_decision.violations
            )
            if only_additional:
                raise AdditionalConfirmationRequiredError(safety_decision)
            raise SafetyViolationError(safety_decision)

        expected_hash = compute_confirmation_snapshot_hash(
            confirmation_id=confirmation_id,
            user_id=user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            restaurant=restaurant,
            address=address,
            items=line_items,
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            tax_amount=tax_amount,
            total_amount=total_amount,
            diet=diet,
            excluded_allergens=excluded_allergens,
            requires_additional_confirmation=safety_decision.requires_additional_confirmation,
        )
        if not hmac.compare_digest(expected_hash, confirmation.token_hash):
            raise ConfirmationMismatchError(
                "Order details changed since confirmation preview; please preview again."
            )

        # Atomically consume confirmation + create order + create delivery + convert cart.
        return create_order_from_cart(
            session,
            user_id=user_id,
            address_id=address_id,
            confirmation_id=confirmation_id,
            delivery_fee=delivery_fee,
            tax_amount=tax_amount,
            expected_token_hash=confirmation.token_hash,
            settings=resolved_settings,
            now=ts,
        )
    except Exception:
        session.rollback()
        raise
