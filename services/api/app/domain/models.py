"""Internal domain entities for the Twiggy Genie food commerce platform.

These models define core domain state independently from API request/response
payloads and future database persistence models.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import (
    DeliveryTrackingStatus,
    DietaryPreference,
    OrderStatus,
    VegType,
)
from app.domain.types import (
    AllergenList,
    AwareDatetime,
    CartId,
    ConfirmationId,
    DishId,
    DurationMinutes,
    EmailAddress,
    IndianPincode,
    Latitude,
    Longitude,
    MoneyAmount,
    NonBlankStr,
    OpenHours,
    OrderId,
    PositiveMoneyAmount,
    PrepMinutes,
    PriceBand,
    Quantity,
    Rating,
    RestaurantId,
    SpiceLevel,
    UserId,
)


class DomainModel(BaseModel):
    """Base class for immutable, strictly validated domain models."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Address(DomainModel):
    """Structured Indian food-delivery address without hardcoded locations."""

    label: NonBlankStr | None = Field(default=None, min_length=1, max_length=50)
    line1: NonBlankStr = Field(min_length=1, max_length=200)
    line2: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    landmark: NonBlankStr | None = Field(default=None, min_length=1, max_length=150)
    city: NonBlankStr = Field(min_length=1, max_length=100)
    state: NonBlankStr = Field(min_length=1, max_length=100)
    pincode: IndianPincode
    lat: Latitude | None = None
    lng: Longitude | None = None

    @model_validator(mode="after")
    def validate_coordinates_pair(self) -> Address:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must either both be provided or both be omitted.")
        return self


class Restaurant(DomainModel):
    """Restaurant catalog entity. `description` is untrusted external text."""

    id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    city: NonBlankStr = Field(min_length=1, max_length=100)
    cuisine: NonBlankStr = Field(min_length=1, max_length=100)
    description: str = Field(max_length=2000)
    lat: Latitude
    lng: Longitude
    rating: Rating
    open_hours: OpenHours
    is_open: bool
    price_band: PriceBand


class Dish(DomainModel):
    """Menu dish entity belonging to a restaurant."""

    id: DishId
    restaurant_id: RestaurantId
    name: NonBlankStr = Field(min_length=1, max_length=200)
    veg_type: VegType
    jain_friendly: bool
    spice_level: SpiceLevel
    allergens: AllergenList = Field(default_factory=list)
    price: PositiveMoneyAmount
    prep_minutes: PrepMinutes
    rating: Rating


class UserProfile(DomainModel):
    """User dietary preferences, allergen constraints, and delivery defaults."""

    dietary_preference: DietaryPreference = DietaryPreference.VEG
    allergens: AllergenList = Field(default_factory=list)
    default_budget: MoneyAmount | None = None
    default_address: Address | None = None


class User(DomainModel):
    """Core user entity intentionally excluding password credentials."""

    id: UserId
    name: NonBlankStr = Field(min_length=1, max_length=120)
    email: EmailAddress
    profile: UserProfile = Field(default_factory=UserProfile)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_timestamps(self) -> User:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not be earlier than created_at.")
        return self


class CartItem(DomainModel):
    """Single item inside a user's shopping cart."""

    dish_id: DishId
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> CartItem:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


class Cart(DomainModel):
    """Shopping cart scoped to a single user and single restaurant."""

    id: CartId
    user_id: UserId
    restaurant_id: RestaurantId
    items: list[CartItem] = Field(default_factory=list)
    subtotal: MoneyAmount
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_subtotal(self) -> Cart:
        expected = sum((item.item_subtotal for item in self.items), Decimal("0.00"))
        if self.subtotal != expected:
            raise ValueError(
                f"subtotal ({self.subtotal}) must equal sum of item subtotals ({expected})."
            )
        return self


class OrderItem(DomainModel):
    """Snapshot of a dish ordered inside a customer order."""

    dish_id: DishId
    dish_name: NonBlankStr = Field(min_length=1, max_length=200)
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> OrderItem:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


class Order(DomainModel):
    """Customer order entity with distinct confirmation identifier."""

    id: OrderId
    user_id: UserId
    restaurant_id: RestaurantId
    confirmation_id: ConfirmationId
    status: OrderStatus
    items: list[OrderItem] = Field(min_length=1)
    subtotal: MoneyAmount
    delivery_fee: MoneyAmount
    tax_amount: MoneyAmount
    total_amount: MoneyAmount
    delivery_address: Address
    cancellation_reason: NonBlankStr | None = Field(default=None, min_length=1, max_length=500)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_order_invariants(self) -> Order:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not be earlier than created_at.")
        if self.cancellation_reason is not None and self.status != OrderStatus.CANCELLED:
            raise ValueError("cancellation_reason is only allowed when status is CANCELLED.")
        expected_subtotal = sum((item.item_subtotal for item in self.items), Decimal("0.00"))
        if self.subtotal != expected_subtotal:
            raise ValueError(
                f"subtotal ({self.subtotal}) must equal "
                f"sum of item subtotals ({expected_subtotal})."
            )
        expected_total = self.subtotal + self.delivery_fee + self.tax_amount
        if self.total_amount != expected_total:
            raise ValueError(
                f"total_amount ({self.total_amount}) must equal "
                f"subtotal + delivery_fee + tax_amount ({expected_total})."
            )
        return self


class EtaBreakdown(DomainModel):
    """Separate preparation, travel, and total ETA durations in minutes."""

    prep_minutes: DurationMinutes
    travel_minutes: DurationMinutes
    total_minutes: DurationMinutes

    @model_validator(mode="after")
    def validate_total_minutes(self) -> EtaBreakdown:
        expected = self.prep_minutes + self.travel_minutes
        if self.total_minutes != expected:
            raise ValueError(
                f"total_minutes ({self.total_minutes}) must equal "
                f"prep_minutes + travel_minutes ({expected})."
            )
        return self


class DeliveryEstimate(DomainModel):
    """Estimated delivery time breakdown produced by future routing services."""

    restaurant_id: RestaurantId
    eta: EtaBreakdown
    calculated_at: AwareDatetime
    estimated_delivery_at: AwareDatetime

    @model_validator(mode="after")
    def validate_estimated_delivery(self) -> DeliveryEstimate:
        expected = self.calculated_at + timedelta(minutes=self.eta.total_minutes)
        if self.estimated_delivery_at != expected:
            raise ValueError(
                "estimated_delivery_at must equal "
                "calculated_at + timedelta(minutes=eta.total_minutes)."
            )
        return self


class DeliveryTracking(DomainModel):
    """Current delivery tracking state for an order."""

    order_id: OrderId
    status: DeliveryTrackingStatus
    eta: EtaBreakdown | None = None
    note: NonBlankStr | None = Field(default=None, min_length=1, max_length=300)
    updated_at: AwareDatetime
