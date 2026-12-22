"""User-scoped Cart and CartItem repository."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CartItemModel, CartModel, DishModel
from app.repositories.exceptions import CartNotActiveError


class CrossRestaurantCartError(ValueError):
    """Raised when attempting to add a dish from a different restaurant into a cart."""


class CartRepository:
    """Data-access operations for user-scoped shopping carts."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_active_for_user(self, user_id: uuid.UUID) -> CartModel | None:
        stmt = select(CartModel).where(
            CartModel.user_id == user_id,
            CartModel.status == "ACTIVE",
        )
        return self._session.scalar(stmt)

    def get_active_for_user_for_update(self, user_id: uuid.UUID) -> CartModel | None:
        """Fetch active cart with row-level lock on PostgreSQL."""
        stmt = select(CartModel).where(
            CartModel.user_id == user_id,
            CartModel.status == "ACTIVE",
        )
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            # Scope FOR UPDATE to CartModel because CartModel.restaurant uses lazy="joined",
            # and PostgreSQL rejects unrestricted FOR UPDATE on the nullable side of an outer join.
            stmt = stmt.with_for_update(of=CartModel)
        return self._session.scalar(stmt)

    def get_by_id_for_user(self, *, user_id: uuid.UUID, cart_id: uuid.UUID) -> CartModel | None:
        stmt = select(CartModel).where(
            CartModel.id == cart_id,
            CartModel.user_id == user_id,
        )
        return self._session.scalar(stmt)

    def create_cart(self, *, user_id: uuid.UUID, restaurant_id: str) -> CartModel:
        cart = CartModel(user_id=user_id, restaurant_id=restaurant_id, status="ACTIVE", version=1)
        self._session.add(cart)
        self._session.flush()
        return cart

    def add_or_increment_item(
        self,
        *,
        cart: CartModel,
        dish: DishModel,
        quantity: int,
    ) -> CartItemModel:
        """Add a dish to the cart or increment quantity if it is already present.

        Repeated additions increment the existing row's quantity and bump
        `cart.version` so stale confirmations are invalidated safely.
        """
        if cart.status != "ACTIVE":
            raise CartNotActiveError(
                f"Cannot modify cart '{cart.id}' in status '{cart.status}'; expected 'ACTIVE'."
            )
        if dish.restaurant_id != cart.restaurant_id:
            raise CrossRestaurantCartError(
                f"Dish '{dish.id}' belongs to '{dish.restaurant_id}', "
                f"not cart restaurant '{cart.restaurant_id}'."
            )

        stmt = select(CartItemModel).where(
            CartItemModel.cart_id == cart.id,
            CartItemModel.dish_id == dish.id,
        )
        existing = self._session.scalar(stmt)
        unit_price = Decimal(str(dish.price))
        if not unit_price.is_finite() or unit_price <= 0:
            raise ValueError(f"Dish '{dish.id}' has an invalid persisted price.")

        if existing is None:
            if quantity < 1 or quantity > 100:
                raise ValueError("Cart item quantity must be between 1 and 100.")
            item = CartItemModel(
                cart_id=cart.id,
                dish_id=dish.id,
                restaurant_id=cart.restaurant_id,
                quantity=quantity,
                unit_price=unit_price,
                item_subtotal=unit_price * quantity,
            )
            self._session.add(item)
        else:
            new_qty = existing.quantity + quantity
            if new_qty > 100:
                raise ValueError("Cart item quantity cannot exceed 100.")
            existing.quantity = new_qty
            existing.unit_price = unit_price
            existing.item_subtotal = unit_price * new_qty
            item = existing

        cart.version += 1
        self._session.flush()
        return item

    def update_item_quantity(
        self,
        *,
        cart: CartModel,
        dish_id: str,
        quantity: int,
    ) -> CartItemModel | None:
        if cart.status != "ACTIVE":
            raise CartNotActiveError(
                f"Cannot modify cart '{cart.id}' in status '{cart.status}'; expected 'ACTIVE'."
            )
        if quantity < 1 or quantity > 100:
            raise ValueError("Cart item quantity must be between 1 and 100.")
        stmt = select(CartItemModel).where(
            CartItemModel.cart_id == cart.id,
            CartItemModel.dish_id == dish_id,
        )
        item = self._session.scalar(stmt)
        if item is None:
            return None
        # No-op update: preserve cart.version when quantity does not actually change.
        if item.quantity == quantity:
            return item
        item.quantity = quantity
        item.item_subtotal = item.unit_price * quantity
        cart.version += 1
        self._session.flush()
        return item

    def remove_item(self, *, cart: CartModel, dish_id: str) -> bool:
        if cart.status != "ACTIVE":
            raise CartNotActiveError(
                f"Cannot modify cart '{cart.id}' in status '{cart.status}'; expected 'ACTIVE'."
            )
        stmt = select(CartItemModel).where(
            CartItemModel.cart_id == cart.id,
            CartItemModel.dish_id == dish_id,
        )
        item = self._session.scalar(stmt)
        if item is None:
            return False
        self._session.delete(item)
        cart.version += 1
        self._session.flush()
        return True

    def clear_items(self, *, cart: CartModel) -> bool:
        """Delete all items from an ACTIVE cart; returns True only if items existed."""
        if cart.status != "ACTIVE":
            raise CartNotActiveError(
                f"Cannot modify cart '{cart.id}' in status '{cart.status}'; expected 'ACTIVE'."
            )
        stmt = select(CartItemModel).where(CartItemModel.cart_id == cart.id)
        items = list(self._session.scalars(stmt).all())
        if not items:
            return False
        for item in items:
            self._session.delete(item)
        cart.version += 1
        self._session.flush()
        return True

    def list_items(self, cart_id: uuid.UUID) -> list[CartItemModel]:
        """Return current persisted/flushed items for a cart in deterministic order."""
        stmt = (
            select(CartItemModel)
            .where(CartItemModel.cart_id == cart_id)
            .order_by(CartItemModel.dish_id.asc())
        )
        return list(self._session.scalars(stmt).all())
