"""User-scoped Order, Delivery, and OrderConfirmation repositories."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import (
    CartModel,
    DeliveryModel,
    DishModel,
    OrderConfirmationModel,
    OrderItemModel,
    OrderModel,
)
from app.repositories.exceptions import CartNotActiveError, OwnershipIntegrityError


class OrderConfirmationRepository:
    """Data-access operations for single-use, expiring order confirmations."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        confirmation_id: str,
        user_id: uuid.UUID,
        cart_id: uuid.UUID,
        cart_version: int,
        token_hash: str,
        snapshot_subtotal: Decimal,
        snapshot_delivery_fee: Decimal,
        snapshot_tax_amount: Decimal,
        snapshot_total_amount: Decimal,
        expires_at: datetime,
        created_at: datetime | None = None,
    ) -> OrderConfirmationModel:
        cart = self._session.get(CartModel, cart_id)
        if cart is None or cart.user_id != user_id:
            raise OwnershipIntegrityError(f"Cart '{cart_id}' does not belong to user '{user_id}'.")
        if cart.status != "ACTIVE":
            raise CartNotActiveError(
                f"Cannot confirm cart '{cart_id}' in status '{cart.status}'; expected 'ACTIVE'."
            )
        if cart.version != cart_version:
            raise ValueError(
                f"Stale cart version {cart_version}; current cart version is {cart.version}."
            )
        expected_total = snapshot_subtotal + snapshot_delivery_fee + snapshot_tax_amount
        if snapshot_total_amount != expected_total:
            raise ValueError(
                f"Confirmation total {snapshot_total_amount} does not match "
                f"subtotal + delivery_fee + tax_amount ({expected_total})."
            )

        kwargs: dict[str, object] = {}
        if created_at is not None:
            kwargs["created_at"] = created_at
        record = OrderConfirmationModel(
            id=confirmation_id,
            user_id=user_id,
            cart_id=cart_id,
            cart_version=cart_version,
            token_hash=token_hash,
            snapshot_subtotal=snapshot_subtotal,
            snapshot_delivery_fee=snapshot_delivery_fee,
            snapshot_tax_amount=snapshot_tax_amount,
            snapshot_total_amount=snapshot_total_amount,
            expires_at=expires_at,
            **kwargs,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def get_by_id_for_user(
        self,
        *,
        user_id: uuid.UUID,
        confirmation_id: str,
    ) -> OrderConfirmationModel | None:
        stmt = select(OrderConfirmationModel).where(
            OrderConfirmationModel.id == confirmation_id,
            OrderConfirmationModel.user_id == user_id,
        )
        return self._session.scalar(stmt)

    def get_by_id_for_user_for_update(
        self,
        *,
        user_id: uuid.UUID,
        confirmation_id: str,
    ) -> OrderConfirmationModel | None:
        """Fetch an owned confirmation row with a PostgreSQL FOR UPDATE row lock."""
        stmt = select(OrderConfirmationModel).where(
            OrderConfirmationModel.id == confirmation_id,
            OrderConfirmationModel.user_id == user_id,
        )
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update()
        return self._session.scalar(stmt)

    def consume_atomically(
        self,
        *,
        confirmation_id: str,
        user_id: uuid.UUID,
        cart_id: uuid.UUID,
        cart_version: int,
        token_hash: str,
        now: datetime,
    ) -> bool:
        """Atomically consume a valid, unconsumed, unexpired confirmation.

        Executes a single conditional UPDATE so concurrent requests cannot
        consume the same confirmation record twice.
        """
        stmt = (
            update(OrderConfirmationModel)
            .where(
                OrderConfirmationModel.id == confirmation_id,
                OrderConfirmationModel.user_id == user_id,
                OrderConfirmationModel.cart_id == cart_id,
                OrderConfirmationModel.cart_version == cart_version,
                OrderConfirmationModel.token_hash == token_hash,
                OrderConfirmationModel.consumed_at.is_(None),
                OrderConfirmationModel.expires_at > now,
            )
            .values(consumed_at=now)
            .execution_options(synchronize_session="fetch")
        )
        result = self._session.execute(stmt)
        self._session.flush()
        return result.rowcount == 1


class OrderRepository:
    """User-scoped persistence for historical orders and snapshot items."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id_for_user(self, *, user_id: uuid.UUID, order_id: str) -> OrderModel | None:
        stmt = select(OrderModel).where(
            OrderModel.id == order_id,
            OrderModel.user_id == user_id,
        )
        return self._session.scalar(stmt)

    def get_by_id_for_user_for_update(
        self,
        *,
        user_id: uuid.UUID,
        order_id: str,
    ) -> OrderModel | None:
        """Fetch an owned order locking only the orders row on PostgreSQL."""
        stmt = select(OrderModel).where(
            OrderModel.id == order_id,
            OrderModel.user_id == user_id,
        )
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            # Scope FOR UPDATE to OrderModel because OrderModel.restaurant uses lazy="joined".
            stmt = stmt.with_for_update(of=OrderModel)
        return self._session.scalar(stmt)

    def get_by_id_for_update(self, order_id: str) -> OrderModel | None:
        """Fetch an order by ID locking only the orders row on PostgreSQL (internal use)."""
        stmt = select(OrderModel).where(OrderModel.id == order_id)
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(of=OrderModel)
        return self._session.scalar(stmt)

    def list_active_order_ids(self, statuses: tuple[str, ...]) -> list[str]:
        """Return non-terminal order IDs in deterministic FIFO creation order."""
        stmt = (
            select(OrderModel.id)
            .where(OrderModel.status.in_(statuses))
            .order_by(OrderModel.created_at.asc(), OrderModel.id.asc())
        )
        return list(self._session.scalars(stmt).all())

    def list_for_user(
        self,
        user_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OrderModel]:
        stmt = (
            select(OrderModel)
            .where(OrderModel.user_id == user_id)
            .order_by(OrderModel.created_at.desc(), OrderModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(stmt).all())

    def list_for_user_paginated(
        self,
        user_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[OrderModel], int]:
        """Return deterministic newest-first orders and total count for a single user."""
        base_stmt = select(OrderModel).where(OrderModel.user_id == user_id)
        total = int(
            self._session.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
        )
        if total == 0:
            return [], 0
        paged_stmt = (
            base_stmt.order_by(OrderModel.created_at.desc(), OrderModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(paged_stmt).all()), total

    def create(self, *, order: OrderModel, items: list[OrderItemModel]) -> OrderModel:
        if not items:
            raise ValueError("An order must contain at least one item.")

        confirmation = self._session.get(OrderConfirmationModel, order.confirmation_id)
        if confirmation is None or confirmation.user_id != order.user_id:
            raise OwnershipIntegrityError(
                f"Confirmation '{order.confirmation_id}' does not belong to user '{order.user_id}'."
            )

        cart = self._session.get(CartModel, confirmation.cart_id)
        if cart is not None and cart.restaurant_id != order.restaurant_id:
            raise OwnershipIntegrityError(
                f"Order restaurant '{order.restaurant_id}' does not match "
                f"confirmed cart restaurant '{cart.restaurant_id}'."
            )

        subtotal = Decimal("0.00")
        for item in items:
            expected_item_subtotal = item.unit_price * item.quantity
            if item.item_subtotal != expected_item_subtotal:
                raise ValueError(
                    f"Order item '{item.dish_name}' subtotal {item.item_subtotal} does not match "
                    f"unit_price * quantity ({expected_item_subtotal})."
                )
            if item.dish_id is not None:
                dish = self._session.get(DishModel, item.dish_id)
                if dish is None:
                    raise ValueError(f"Dish '{item.dish_id}' does not exist.")
                if dish.restaurant_id != order.restaurant_id:
                    raise OwnershipIntegrityError(
                        f"Dish '{dish.id}' belongs to '{dish.restaurant_id}', "
                        f"not order restaurant '{order.restaurant_id}'."
                    )
            subtotal += item.item_subtotal

        if order.subtotal != subtotal:
            raise ValueError(
                f"Order subtotal {order.subtotal} does not match "
                f"sum of item subtotals ({subtotal})."
            )
        expected_total = order.subtotal + order.delivery_fee + order.tax_amount
        if order.total_amount != expected_total:
            raise ValueError(
                f"Order total {order.total_amount} does not match "
                f"subtotal + delivery_fee + tax_amount ({expected_total})."
            )

        order.items = items
        self._session.add(order)
        self._session.flush()
        return order


class DeliveryRepository:
    """Persistence helpers for one-to-one order delivery records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_order_id_for_user(
        self,
        *,
        user_id: uuid.UUID,
        order_id: str,
    ) -> DeliveryModel | None:
        stmt = (
            select(DeliveryModel)
            .join(OrderModel, DeliveryModel.order_id == OrderModel.id)
            .where(
                DeliveryModel.order_id == order_id,
                OrderModel.user_id == user_id,
            )
        )
        return self._session.scalar(stmt)

    def create(self, delivery: DeliveryModel) -> DeliveryModel:
        order = self._session.get(OrderModel, delivery.order_id)
        if order is None:
            raise ValueError(f"Order '{delivery.order_id}' does not exist.")
        if delivery.status != order.status:
            raise ValueError(
                f"Delivery status '{delivery.status}' must match authoritative "
                f"order status '{order.status}'."
            )
        self._session.add(delivery)
        self._session.flush()
        return delivery
