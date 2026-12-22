"""Transactional order creation (internal), retrieval, and cancellation service.

NOTE ON CONFIRMATION BOUNDARY:
`create_order_from_cart()` is strictly an INTERNAL reusable operation for the
future Phase 15 confirmation engine and Phase 16 MCP order tools. No public
unrestricted order-placement endpoint is exposed in Phase 10.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import utc_now
from app.db.models import DeliveryModel, OrderItemModel, OrderModel
from app.domain.enums import OrderStatus
from app.repositories import (
    CartRepository,
    DeliveryRepository,
    DishRepository,
    InvalidOrderTransitionError,
    OrderConfirmationRepository,
    OrderRepository,
    RestaurantRepository,
    UserRepository,
)
from app.schemas.auth import _ensure_utc
from app.schemas.order import (
    OrderAddressSnapshotResponse,
    OrderDeliverySnapshotResponse,
    OrderDetailApiResponse,
    OrderDishSnapshotResponse,
    OrderListApiResponse,
)
from app.schemas.restaurant import PaginationMeta
from app.services.cart_service import RestaurantUnavailableError
from app.services.delivery_service import CrossRestaurantDishError, estimate_delivery
from app.services.order_lifecycle import USER_CANCELLABLE_STATUSES, transition_order_status
from app.services.profile_service import AddressNotFoundError
from app.services.safety_service import (
    AdditionalConfirmationRequiredError,
    SafetyViolationError,
    evaluate_order_safety,
)


class EmptyCartError(ValueError):
    """Raised when attempting to create an order from a missing or empty active cart."""


class OrderNotFoundError(LookupError):
    """Raised when an order does not exist or does not belong to the authenticated user."""


class OrderConflictError(RuntimeError):
    """Raised when concurrent order creation or cancellation conflicts."""


class OrderValidationError(ValueError):
    """Raised when order creation violates pricing, dish, or confirmation invariants."""


def _ensure_opt_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return _ensure_utc(value)


def _to_order_detail(order: OrderModel) -> OrderDetailApiResponse:
    sorted_items = sorted(
        order.items,
        key=lambda row: (row.dish_id or "", row.dish_name, str(row.id)),
    )
    items = [
        OrderDishSnapshotResponse(
            dish_id=item.dish_id,
            dish_name=item.dish_name,
            quantity=item.quantity,
            unit_price=item.unit_price,
            item_subtotal=item.item_subtotal,
        )
        for item in sorted_items
    ]
    address = OrderAddressSnapshotResponse(
        label=order.delivery_label,
        recipient_name=order.delivery_recipient_name,
        phone=order.delivery_phone,
        line1=order.delivery_line1,
        line2=order.delivery_line2,
        landmark=order.delivery_landmark,
        city=order.delivery_city,
        state=order.delivery_state,
        pincode=order.delivery_pincode,
        lat=order.delivery_lat,
        lng=order.delivery_lng,
    )
    delivery: OrderDeliverySnapshotResponse | None = None
    if order.delivery is not None:
        d = order.delivery
        delivery = OrderDeliverySnapshotResponse(
            status=OrderStatus(d.status),
            prep_minutes=d.prep_minutes,
            travel_minutes=d.travel_minutes,
            total_minutes=d.total_minutes,
            estimated_delivery_at=_ensure_opt_utc(d.estimated_delivery_at),
            accepted_at=_ensure_opt_utc(d.accepted_at),
            preparing_at=_ensure_opt_utc(d.preparing_at),
            out_for_delivery_at=_ensure_opt_utc(d.out_for_delivery_at),
            delivered_at=_ensure_opt_utc(d.delivered_at),
            cancelled_at=_ensure_opt_utc(d.cancelled_at),
            note=d.note,
        )

    return OrderDetailApiResponse(
        id=order.id,
        user_id=order.user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        confirmation_id=order.confirmation_id,
        status=OrderStatus(order.status),
        items=items,
        subtotal=order.subtotal,
        delivery_fee=order.delivery_fee,
        tax_amount=order.tax_amount,
        total_amount=order.total_amount,
        delivery_address=address,
        delivery=delivery,
        cancellation_reason=order.cancellation_reason,
        created_at=_ensure_utc(order.created_at),
        updated_at=_ensure_utc(order.updated_at),
    )


def create_order_from_cart(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID,
    confirmation_id: str,
    delivery_fee: Decimal = Decimal("0.00"),
    tax_amount: Decimal = Decimal("0.00"),
    expected_token_hash: str | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> OrderDetailApiResponse:
    """Atomically convert an authenticated user's ACTIVE cart into an Order + Delivery.

    This is an INTERNAL service method; callers (Phase 15 confirmation engine /
    Phase 16 MCP tools) must validate and consume the confirmation before or
    within this flow. When ``expected_token_hash`` is provided, the confirmation
    is atomically consumed in the exact same database transaction.
    No client-supplied prices or totals are accepted.
    """
    if (
        not isinstance(delivery_fee, Decimal)
        or not delivery_fee.is_finite()
        or delivery_fee < Decimal("0.00")
    ):
        raise OrderValidationError("delivery_fee must be a finite non-negative Decimal.")
    if (
        not isinstance(tax_amount, Decimal)
        or not tax_amount.is_finite()
        or tax_amount < Decimal("0.00")
    ):
        raise OrderValidationError("tax_amount must be a finite non-negative Decimal.")

    ts = (now or utc_now()).astimezone(UTC)
    if (now is not None) and (now.tzinfo is None or now.utcoffset() is None):
        raise OrderValidationError("Reference timestamp must be timezone-aware.")

    user_repo = UserRepository(session)
    cart_repo = CartRepository(session)
    conf_repo = OrderConfirmationRepository(session)
    rest_repo = RestaurantRepository(session)
    dish_repo = DishRepository(session)
    order_repo = OrderRepository(session)
    delivery_repo = DeliveryRepository(session)

    try:
        # Lock user and active cart rows to prevent duplicate orders under concurrency.
        user_repo.lock_user_for_update(user_id)
        cart = cart_repo.get_active_for_user_for_update(user_id)
        if cart is None or not cart.items:
            raise EmptyCartError("Active cart is missing or contains no items.")

        confirmation = conf_repo.get_by_id_for_user(
            user_id=user_id,
            confirmation_id=confirmation_id,
        )
        if confirmation is None or confirmation.cart_id != cart.id:
            raise OrderValidationError(
                "Valid confirmation belonging to the authenticated user's active cart is required."
            )

        restaurant = rest_repo.get_by_id(cart.restaurant_id)
        if restaurant is None or not restaurant.is_open:
            raise RestaurantUnavailableError(
                "Restaurant is currently unavailable to accept orders."
            )

        address = user_repo.get_address_for_user(user_id=user_id, address_id=address_id)
        if address is None:
            raise AddressNotFoundError("Address not found.")

        # Re-read authoritative dishes from DB; never trust stale cart prices or names.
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

        # Enforce authoritative pre-order safety policy (diet, allergen, unknown allergen,
        # user budget, and INR 2,000 additional-confirmation threshold).
        safety_pairs = [
            (dish_map[item.dish_id], item.quantity)
            for item in sorted(cart.items, key=lambda row: row.dish_id)
        ]
        safety_decision = evaluate_order_safety(
            session,
            user_id=user_id,
            dishes_and_quantities=safety_pairs,
            delivery_fee=delivery_fee,
            tax_amount=tax_amount,
        )
        if not safety_decision.eligible:
            only_confirmation = all(
                v.code == "ADDITIONAL_CONFIRMATION_REQUIRED" for v in safety_decision.violations
            )
            if only_confirmation:
                raise AdditionalConfirmationRequiredError(safety_decision)
            raise SafetyViolationError(safety_decision)

        # Reuse Phase 08 Delivery Engine (validates both endpoint coordinates).
        eta_estimate = estimate_delivery(
            session,
            restaurant_id=restaurant.id,
            address_id=address.id,
            dish_ids=cart_dish_ids,
            user_id=user_id,
            settings=settings,
            calculated_at=ts,
        )

        # Build immutable order-item snapshots from authoritative persisted dish records.
        order_items: list[OrderItemModel] = []
        subtotal = Decimal("0.00")
        for cart_item in sorted(cart.items, key=lambda row: row.dish_id):
            auth_dish = dish_map[cart_item.dish_id]
            unit_price = Decimal(str(auth_dish.price))
            if not unit_price.is_finite() or unit_price <= Decimal("0.00"):
                raise OrderValidationError(f"Dish '{auth_dish.id}' has an invalid price.")
            line_subtotal = unit_price * cart_item.quantity
            subtotal += line_subtotal
            order_items.append(
                OrderItemModel(
                    dish_id=auth_dish.id,
                    dish_name=auth_dish.name,
                    quantity=cart_item.quantity,
                    unit_price=unit_price,
                    item_subtotal=line_subtotal,
                )
            )

        total_amount = subtotal + delivery_fee + tax_amount
        order_id = f"ORD-{uuid.uuid4().hex[:12].upper()}"

        order = OrderModel(
            id=order_id,
            user_id=user_id,
            restaurant_id=restaurant.id,
            confirmation_id=confirmation_id,
            status="PLACED",
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            tax_amount=tax_amount,
            total_amount=total_amount,
            delivery_label=address.label,
            delivery_recipient_name=address.recipient_name,
            delivery_phone=address.phone,
            delivery_line1=address.line1,
            delivery_line2=address.line2,
            delivery_landmark=address.landmark,
            delivery_city=address.city,
            delivery_state=address.state,
            delivery_pincode=address.pincode,
            delivery_lat=address.lat,
            delivery_lng=address.lng,
            created_at=ts,
            updated_at=ts,
        )
        order_repo.create(order=order, items=order_items)

        delivery = DeliveryModel(
            order_id=order.id,
            status="PLACED",
            prep_minutes=eta_estimate.prep_minutes,
            travel_minutes=eta_estimate.travel_minutes,
            total_minutes=eta_estimate.total_eta_minutes,
            estimated_delivery_at=eta_estimate.estimated_delivery_at,
            created_at=ts,
            updated_at=ts,
        )
        delivery_repo.create(delivery)

        # Atomically consume the confirmation inside the same transaction when
        # called through the Phase 15 confirmation engine.
        if expected_token_hash is not None:
            consumed = conf_repo.consume_atomically(
                confirmation_id=confirmation_id,
                user_id=user_id,
                cart_id=cart.id,
                cart_version=cart.version,
                token_hash=expected_token_hash,
                now=ts,
            )
            if not consumed:
                raise OrderValidationError(
                    "Confirmation is expired, already consumed, or no longer matches the cart."
                )

        # Transition cart atomically in the same transaction; never leave converted without order.
        cart.status = "CONVERTED"
        cart.version += 1
        cart.updated_at = ts

        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise OrderConflictError("Order creation conflicted with a concurrent update.") from exc
    except Exception:
        session.rollback()
        raise

    session.expire_all()
    persisted = order_repo.get_by_id_for_user(user_id=user_id, order_id=order_id)
    assert persisted is not None
    return _to_order_detail(persisted)


def list_user_orders(
    session: Session,
    *,
    user_id: uuid.UUID,
    page: int = 1,
    page_size: int = 20,
) -> OrderListApiResponse:
    """Return deterministically ordered newest-first paginated orders for one user."""
    offset = (page - 1) * page_size
    rows, total = OrderRepository(session).list_for_user_paginated(
        user_id,
        limit=page_size,
        offset=offset,
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return OrderListApiResponse(
        items=[_to_order_detail(row) for row in rows],
        pagination=PaginationMeta(
            page=page,
            page_size=page_size,
            total=total,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_previous=page > 1 and total_pages > 0,
        ),
    )


def get_user_order(
    session: Session,
    *,
    user_id: uuid.UUID,
    order_id: str,
) -> OrderDetailApiResponse:
    """Retrieve a single order owned by the authenticated user."""
    order = OrderRepository(session).get_by_id_for_user(user_id=user_id, order_id=order_id)
    if order is None:
        raise OrderNotFoundError("Order not found.")
    return _to_order_detail(order)


def cancel_user_order(
    session: Session,
    *,
    user_id: uuid.UUID,
    order_id: str,
    reason: str | None = None,
    now: datetime | None = None,
) -> OrderDetailApiResponse:
    """Cancel an eligible PLACED order owned by `user_id` atomically."""
    repo = OrderRepository(session)
    try:
        order = repo.get_by_id_for_user_for_update(user_id=user_id, order_id=order_id)
        if order is None:
            session.rollback()
            raise OrderNotFoundError("Order not found.")

        if order.status == "CANCELLED":
            raise InvalidOrderTransitionError("Order is already cancelled.")
        if order.status not in USER_CANCELLABLE_STATUSES:
            raise InvalidOrderTransitionError(
                f"Order in status '{order.status}' cannot be cancelled."
            )

        updated = transition_order_status(
            session,
            order_id=order_id,
            user_id=user_id,
            target_status="CANCELLED",
            cancellation_reason=reason,
            now=now or utc_now(),
        )
        session.commit()
    except (OrderNotFoundError, InvalidOrderTransitionError):
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise OrderConflictError("Order cancellation conflicted with a concurrent update.") from exc

    return _to_order_detail(updated)
