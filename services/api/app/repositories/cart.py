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
        if existing is None:
            unit_price = Decimal(str(dish.price))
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
            existing.quantity += quantity
            existing.item_subtotal = existing.unit_price * existing.quantity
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
        stmt = select(CartItemModel).where(
            CartItemModel.cart_id == cart.id,
            CartItemModel.dish_id == dish_id,
        )
        item = self._session.scalar(stmt)
        if item is None:
            return None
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
