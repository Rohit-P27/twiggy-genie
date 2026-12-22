"""User, UserProfile, and Address ORM models."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.db.types import JsonStringList, MoneyNumeric

if TYPE_CHECKING:
    from app.db.models.cart import CartModel
    from app.db.models.order import OrderConfirmationModel, OrderModel

_DIET_VALUES_SQL = "('veg', 'jain', 'eggetarian', 'nonveg')"


class UserModel(TimestampMixin, Base):
    """Registered user account. Never stores plaintext passwords."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("length(trim(name)) > 0", name="name_nonblank"),
        CheckConstraint("length(trim(password_hash)) > 0", name="password_hash_nonblank"),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
        Index("ix_users_email", "email", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    profile: Mapped[UserProfileModel | None] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    addresses: Mapped[list[AddressModel]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    carts: Mapped[list[CartModel]] = relationship(back_populates="user", lazy="noload")
    orders: Mapped[list[OrderModel]] = relationship(back_populates="user", lazy="noload")
    confirmations: Mapped[list[OrderConfirmationModel]] = relationship(
        back_populates="user",
        lazy="noload",
    )


class AddressModel(TimestampMixin, Base):
    """Saved delivery address owned by a single user."""

    __tablename__ = "addresses"
    __table_args__ = (
        # Enables composite FK from user_profiles(default_address_id, user_id)
        # so a user cannot bind another user's address as their default.
        UniqueConstraint("id", "user_id", name="uq_addresses_id_user"),
        CheckConstraint("(lat IS NULL) = (lng IS NULL)", name="lat_lng_pair"),
        CheckConstraint("lat IS NULL OR (lat >= -90 AND lat <= 90)", name="lat_bounds"),
        CheckConstraint("lng IS NULL OR (lng >= -180 AND lng <= 180)", name="lng_bounds"),
        CheckConstraint("length(trim(line1)) > 0", name="line1_nonblank"),
        CheckConstraint("length(trim(city)) > 0", name="city_nonblank"),
        CheckConstraint("length(trim(state)) > 0", name="state_nonblank"),
        CheckConstraint("length(trim(country)) > 0", name="country_nonblank"),
        CheckConstraint("length(pincode) = 6", name="pincode_length"),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
        Index("ix_addresses_user_id", "user_id"),
        # Enforces at most one default address per user in PostgreSQL and SQLite.
        Index(
            "uq_addresses_user_default",
            "user_id",
            unique=True,
            postgresql_where=text("is_default = true"),
            sqlite_where=text("is_default = 1"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    label: Mapped[str | None] = mapped_column(String(50), nullable=True)
    recipient_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    line1: Mapped[str] = mapped_column(String(200), nullable=False)
    line2: Mapped[str | None] = mapped_column(String(200), nullable=True)
    landmark: Mapped[str | None] = mapped_column(String(150), nullable=True)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    country: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="India",
        server_default="India",
    )
    pincode: Mapped[str] = mapped_column(String(6), nullable=False)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped[UserModel] = relationship(back_populates="addresses", lazy="joined")


class UserProfileModel(TimestampMixin, Base):
    """One-to-one dietary, allergen, budget, and default-address profile for a user."""

    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint(f"dietary_preference IN {_DIET_VALUES_SQL}", name="valid_diet"),
        CheckConstraint(
            "default_budget IS NULL OR default_budget >= 0",
            name="default_budget_nonnegative",
        ),
        CheckConstraint("updated_at >= created_at", name="timestamps_ordered"),
        # Composite FK enforces that default_address_id belongs to the same user_id.
        # In PostgreSQL 16 (migration 0002), ON DELETE SET NULL (default_address_id)
        # clears only default_address_id; NO ACTION keeps SQLite DDL valid without
        # attempting to null out the NOT NULL user_id column.
        ForeignKeyConstraint(
            ["default_address_id", "user_id"],
            ["addresses.id", "addresses.user_id"],
            ondelete="NO ACTION",
            use_alter=True,
            name="fk_user_profiles_default_address_user",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    dietary_preference: Mapped[str] = mapped_column(String(20), nullable=False, default="veg")
    allergens: Mapped[list[str]] = mapped_column(JsonStringList, nullable=False, default=list)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    default_budget: Mapped[Decimal | None] = mapped_column(MoneyNumeric, nullable=True)
    default_address_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    user: Mapped[UserModel] = relationship(back_populates="profile", lazy="joined")
    default_address: Mapped[AddressModel | None] = relationship(
        primaryjoin=(
            "and_(UserProfileModel.default_address_id == AddressModel.id, "
            "UserProfileModel.user_id == AddressModel.user_id)"
        ),
        foreign_keys=[default_address_id, user_id],
        overlaps="addresses,profile,user",
        lazy="selectin",
    )
