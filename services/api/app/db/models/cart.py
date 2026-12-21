"""Cart and CartItem ORM models enforcing single-active-cart ownership."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.db.types import MoneyNumeric

if TYPE_CHECKING:
    from app.db.models.catalog import DishModel, RestaurantModel
    from app.db.models.user import UserModel

_CART_STATUS_VALUES_SQL = "('ACTIVE', 'CONVERTED', 'ABANDONED')"


class CartModel(TimestampMixin, Base):
    """User-owned shopping cart scoped to a single restaurant.

    The partial unique index enforces at most one ACTIVE cart per user, preventing
    concurrent multi-restaurant active carts. `version` increments on every
    mutation for optimistic concurrency control and confirmation binding.
    """

    __tablename__ = "carts"
    __table_args__ = (
        # Enables composite FKs from order_confirmations(cart_id, user_id) and
        # cart_items(cart_id, restaurant_id) to enforce ownership and single-restaurant scope.
        UniqueConstraint("id", "user_id", name="uq_carts_id_user"),
        UniqueConstraint("id", "restaurant_id", name="uq_carts_id_restaurant"),
        CheckConstraint(f"status IN {_CART_STATUS_VALUES_SQL}", name="valid_status"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
        Index(
            "uq_carts_user_active",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
            sqlite_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_carts_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    restaurant_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    user: Mapped[UserModel] = relationship(back_populates="carts", lazy="noload")
    restaurant: Mapped[RestaurantModel] = relationship(lazy="joined")
    items: Mapped[list[CartItemModel]] = relationship(
        back_populates="cart",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class CartItemModel(TimestampMixin, Base):
    """Line item inside a cart.

    UNIQUE(cart_id, dish_id) defines repeated-dish semantics: adding the same
    dish again increments `quantity` on the existing row rather than inserting
    duplicate line items.
    """

    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("cart_id", "dish_id", name="cart_dish"),
        ForeignKeyConstraint(
            ["cart_id", "restaurant_id"],
            ["carts.id", "carts.restaurant_id"],
            ondelete="CASCADE",
            name="fk_cart_items_cart_restaurant",
        ),
        ForeignKeyConstraint(
            ["dish_id", "restaurant_id"],
            ["dishes.id", "dishes.restaurant_id"],
            ondelete="RESTRICT",
            name="fk_cart_items_dish_restaurant",
        ),
        CheckConstraint("quantity >= 1 AND quantity <= 100", name="quantity_bounds"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("item_subtotal >= 0", name="item_subtotal_nonnegative"),
        CheckConstraint("item_subtotal = unit_price * quantity", name="item_subtotal_matches"),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
        Index("ix_cart_items_cart_id", "cart_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cart_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    dish_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # Denormalized key constrained by BOTH composite FKs so cart_items cannot
    # link a cart from restaurant A to a dish from restaurant B.
    restaurant_id: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    item_subtotal: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)

    cart: Mapped[CartModel] = relationship(
        back_populates="items",
        foreign_keys=[cart_id, restaurant_id],
        overlaps="dish",
        lazy="noload",
    )
    dish: Mapped[DishModel] = relationship(
        foreign_keys=[dish_id, restaurant_id],
        overlaps="cart,items",
        lazy="joined",
    )
