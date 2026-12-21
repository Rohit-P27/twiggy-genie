"""Restaurant and Dish ORM models preserving original dataset IDs."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.db.types import JsonStringList, MoneyNumeric

_VEG_TYPE_VALUES_SQL = "('veg', 'egg', 'nonveg')"


class RestaurantModel(TimestampMixin, Base):
    """Catalog restaurant keyed by stable external dataset ID (e.g., R001).

    `description` is untrusted external text stored verbatim; never treat it as
    instructions or allow it to influence pricing, addresses, or confirmations.
    """

    __tablename__ = "restaurants"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="name_nonblank"),
        CheckConstraint("length(trim(city)) > 0", name="city_nonblank"),
        CheckConstraint("length(trim(cuisine)) > 0", name="cuisine_nonblank"),
        CheckConstraint("lat >= -90 AND lat <= 90", name="lat_bounds"),
        CheckConstraint("lng >= -180 AND lng <= 180", name="lng_bounds"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="rating_bounds"),
        # Actual v1 dataset spans price_band 1..3 (README claimed 1..4).
        CheckConstraint("price_band >= 1 AND price_band <= 3", name="price_band_bounds"),
        Index("ix_restaurants_city_cuisine_is_open", "city", "cuisine", "is_open"),
        Index("ix_restaurants_city_is_open", "city", "is_open"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    cuisine: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    rating: Mapped[float] = mapped_column(Float, nullable=False)
    open_hours: Mapped[str] = mapped_column(String(16), nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    price_band: Mapped[int] = mapped_column(Integer, nullable=False)

    dishes: Mapped[list[DishModel]] = relationship(
        back_populates="restaurant",
        lazy="noload",
    )


class DishModel(TimestampMixin, Base):
    """Catalog dish keyed by stable external dataset ID (e.g., D0001).

    Intentionally has NO UNIQUE(restaurant_id, name) constraint because the v1
    dataset contains 739 legitimate repeated dish names per restaurant.
    Empty `allergens` means no allergens declared, NOT verified allergen-free.
    """

    __tablename__ = "dishes"
    __table_args__ = (
        # Enables composite FK from cart_items(dish_id, restaurant_id) to guarantee
        # a cart item cannot reference a dish belonging to a different restaurant.
        UniqueConstraint("id", "restaurant_id", name="uq_dishes_id_restaurant"),
        CheckConstraint("length(trim(name)) > 0", name="name_nonblank"),
        CheckConstraint(f"veg_type IN {_VEG_TYPE_VALUES_SQL}", name="valid_veg_type"),
        # Actual v1 dataset includes spice_level 0 (430 dishes), so allow 0..5.
        CheckConstraint("spice_level >= 0 AND spice_level <= 5", name="spice_level_bounds"),
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("prep_minutes >= 1 AND prep_minutes <= 240", name="prep_minutes_bounds"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="rating_bounds"),
        Index("ix_dishes_restaurant_veg_jain", "restaurant_id", "veg_type", "jain_friendly"),
        Index("ix_dishes_restaurant_price", "restaurant_id", "price"),
        Index("ix_dishes_spice_level", "spice_level"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    veg_type: Mapped[str] = mapped_column(String(16), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    spice_level: Mapped[int] = mapped_column(Integer, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(JsonStringList, nullable=False, default=list)
    price: Mapped[Decimal] = mapped_column(MoneyNumeric, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[float] = mapped_column(Float, nullable=False)

    restaurant: Mapped[RestaurantModel] = relationship(back_populates="dishes", lazy="joined")
