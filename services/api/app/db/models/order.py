"""OrderConfirmation, Order, OrderItem, and Delivery ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utc_now
from app.db.types import MoneyNumeric

if TYPE_CHECKING:
    from app.db.models.cart import CartModel
    from app.db.models.catalog import DishModel, RestaurantModel
    from app.db.models.user import UserModel

_ORDER_STATUS_VALUES_SQL = (
    "('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')"
)


class OrderConfirmationModel(Base):
    """Single-use, expiring confirmation record bound to a user and cart version.

    Stores only a SHA-256 `token_hash`, never a reusable plaintext confirmation
    token. Future order placement must consume this atomically inside a DB
    transaction via conditional UPDATE (`consumed_at IS NULL AND expires_at > now`).
    """

    __tablename__ = "order_confirmations"
    __table_args__ = (
        # Enables composite FK from orders(confirmation_id, user_id) to enforce
        # that an order cannot reference another user's confirmation.
        UniqueConstraint("id", "user_id", name="uq_order_confirmations_id_user"),
        # Composite FK enforces that the confirmation's cart belongs to the same user_id.
        ForeignKeyConstraint(
            ["cart_id", "user_id"],
            ["carts.id", "carts.user_id"],
            ondelete="RESTRICT",
            name="fk_order_confirmations_cart_user",
        ),
        CheckConstraint("cart_version >= 1", name="cart_version_positive"),
        CheckConstraint("length(trim(token_hash)) >= 32", name="token_hash_nonempty"),
        CheckConstraint("snapshot_subtotal >= 0", name="subtotal_nonnegative"),
        CheckConstraint("snapshot_delivery_fee >= 0", name="delivery_fee_nonnegative"),
        CheckConstraint("snapshot_tax_amount >= 0", name="tax_nonnegative"),
        CheckConstraint(
            "snapshot_total_amount = snapshot_subtotal + snapshot_delivery_fee "
            "+ snapshot_tax_amount",
            name="total_matches",
        ),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        Index("ix_order_confirmations_user_expires", "user_id", "expires_at"),
        Index("ix_order_confirmations_token_hash", "token_hash", unique=True),
    )

    id: Mapped[str] = mapped_column(String(68), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    cart_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    cart_version: Mapped[int] = mapped_column(Integer, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    snapshot_subtotal: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    snapshot_delivery_fee: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    snapshot_tax_amount: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    snapshot_total_amount: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[UserModel] = relationship(
        back_populates="confirmations",
        foreign_keys=[user_id],
        overlaps="cart",
        lazy="noload",
    )
    cart: Mapped[CartModel] = relationship(
        foreign_keys=[cart_id, user_id],
        overlaps="confirmations,user",
        lazy="noload",
    )


class OrderModel(TimestampMixin, Base):
    """Historical customer order with immutable address and monetary snapshots."""

    __tablename__ = "orders"
    __table_args__ = (
        # Enables composite FK from deliveries(order_id, status) with ON UPDATE CASCADE
        # so orders.status is the single authoritative lifecycle status.
        UniqueConstraint("id", "status", name="uq_orders_id_status"),
        # Composite FK enforces that an order cannot consume another user's confirmation.
        ForeignKeyConstraint(
            ["confirmation_id", "user_id"],
            ["order_confirmations.id", "order_confirmations.user_id"],
            ondelete="RESTRICT",
            name="fk_orders_confirmation_user",
        ),
        CheckConstraint(f"status IN {_ORDER_STATUS_VALUES_SQL}", name="valid_status"),
        CheckConstraint("subtotal >= 0", name="subtotal_nonnegative"),
        CheckConstraint("delivery_fee >= 0", name="delivery_fee_nonnegative"),
        CheckConstraint("tax_amount >= 0", name="tax_nonnegative"),
        CheckConstraint(
            "total_amount = subtotal + delivery_fee + tax_amount",
            name="total_matches",
        ),
        CheckConstraint(
            "cancellation_reason IS NULL OR status = 'CANCELLED'",
            name="cancellation_reason_only_when_cancelled",
        ),
        CheckConstraint(
            "(delivery_lat IS NULL) = (delivery_lng IS NULL)",
            name="delivery_lat_lng_pair",
        ),
        CheckConstraint(
            "delivery_lat IS NULL OR (delivery_lat >= -90 AND delivery_lat <= 90)",
            name="delivery_lat_bounds",
        ),
        CheckConstraint(
            "delivery_lng IS NULL OR (delivery_lng >= -180 AND delivery_lng <= 180)",
            name="delivery_lng_bounds",
        ),
        CheckConstraint("length(trim(delivery_line1)) > 0", name="delivery_line1_nonblank"),
        CheckConstraint("length(trim(delivery_city)) > 0", name="delivery_city_nonblank"),
        CheckConstraint("length(trim(delivery_state)) > 0", name="delivery_state_nonblank"),
        CheckConstraint("length(delivery_pincode) = 6", name="delivery_pincode_length"),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
        Index("ix_orders_user_created_at", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    restaurant_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    confirmation_id: Mapped[str] = mapped_column(
        String(68),
        nullable=False,
        unique=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PLACED")
    subtotal: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    delivery_fee: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    # Immutable delivery address snapshot decoupled from mutable addresses table.
    delivery_label: Mapped[str | None] = mapped_column(String(50), nullable=True)
    delivery_recipient_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    delivery_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    delivery_line1: Mapped[str] = mapped_column(String(200), nullable=False)
    delivery_line2: Mapped[str | None] = mapped_column(String(200), nullable=True)
    delivery_landmark: Mapped[str | None] = mapped_column(String(150), nullable=True)
    delivery_city: Mapped[str] = mapped_column(String(100), nullable=False)
    delivery_state: Mapped[str] = mapped_column(String(100), nullable=False)
    delivery_pincode: Mapped[str] = mapped_column(String(6), nullable=False)
    delivery_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    user: Mapped[UserModel] = relationship(
        back_populates="orders",
        foreign_keys=[user_id],
        overlaps="confirmation",
        lazy="noload",
    )
    restaurant: Mapped[RestaurantModel] = relationship(lazy="joined")
    confirmation: Mapped[OrderConfirmationModel] = relationship(
        foreign_keys=[confirmation_id, user_id],
        overlaps="orders,user",
        lazy="noload",
    )
    items: Mapped[list[OrderItemModel]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    delivery: Mapped[DeliveryModel | None] = relationship(
        back_populates="order",
        uselist=False,
        cascade="all, delete-orphan",
        foreign_keys="DeliveryModel.order_id",
        primaryjoin="OrderModel.id == DeliveryModel.order_id",
        lazy="selectin",
    )


class OrderItemModel(Base):
    """Immutable dish price/name snapshot captured at order placement time."""

    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "dish_id", name="order_dish"),
        CheckConstraint("length(trim(dish_name)) > 0", name="dish_name_nonblank"),
        CheckConstraint("quantity >= 1 AND quantity <= 100", name="quantity_bounds"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("item_subtotal >= 0", name="item_subtotal_nonnegative"),
        CheckConstraint("item_subtotal = unit_price * quantity", name="item_subtotal_matches"),
        Index("ix_order_items_order_id", "order_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
    )
    # SET NULL preserves historical order line items if a dish is later removed.
    dish_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("dishes.id", ondelete="SET NULL"),
        nullable=True,
    )
    dish_name: Mapped[str] = mapped_column(String(200), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    item_subtotal: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)

    order: Mapped[OrderModel] = relationship(back_populates="items", lazy="noload")
    dish: Mapped[DishModel | None] = relationship(lazy="noload")


class DeliveryModel(TimestampMixin, Base):
    """One-to-one delivery fulfillment record aligned with OrderStatus lifecycle."""

    __tablename__ = "deliveries"
    __table_args__ = (
        # Composite FK locks deliveries.status to authoritative orders.status.
        # Direct status drift is rejected; updating orders.status cascades atomically.
        ForeignKeyConstraint(
            ["order_id", "status"],
            ["orders.id", "orders.status"],
            ondelete="CASCADE",
            onupdate="CASCADE",
            name="fk_deliveries_order_status",
        ),
        CheckConstraint(f"status IN {_ORDER_STATUS_VALUES_SQL}", name="valid_status"),
        CheckConstraint(
            "(prep_minutes IS NULL AND travel_minutes IS NULL AND total_minutes IS NULL) "
            "OR (prep_minutes IS NOT NULL AND travel_minutes IS NOT NULL "
            "AND total_minutes IS NOT NULL AND prep_minutes >= 0 AND travel_minutes >= 0 "
            "AND total_minutes = prep_minutes + travel_minutes)",
            name="eta_minutes_consistent",
        ),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PLACED")
    prep_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    travel_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_delivery_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    preparing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    out_for_delivery_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)

    order: Mapped[OrderModel] = relationship(
        back_populates="delivery",
        foreign_keys=[order_id],
        primaryjoin="DeliveryModel.order_id == OrderModel.id",
        overlaps="delivery",
        lazy="noload",
    )
