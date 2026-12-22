"""API request and response schemas for shopping carts.

Request schemas intentionally omit prices and subtotals so clients cannot
supply authoritative monetary amounts.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.types import (
    AwareDatetime,
    CartId,
    DishId,
    MoneyAmount,
    PositiveMoneyAmount,
    Quantity,
    RestaurantId,
    UserId,
)
from app.schemas.delivery import DetailedDeliveryEstimateResponse


class AddToCartRequest(BaseModel):
    """Request to add a dish quantity to the authenticated user's cart."""

    model_config = ConfigDict(extra="forbid")

    restaurant_id: RestaurantId
    dish_id: DishId
    quantity: Quantity


class UpdateCartItemRequest(BaseModel):
    """Request to update the quantity of an existing cart item."""

    model_config = ConfigDict(extra="forbid")

    dish_id: DishId
    quantity: Quantity


class RemoveCartItemRequest(BaseModel):
    """Request to remove a dish from the authenticated user's cart."""

    model_config = ConfigDict(extra="forbid")

    dish_id: DishId


class CartItemResponse(BaseModel):
    """Server-calculated line item inside a cart response."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    dish_id: DishId
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> CartItemResponse:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


class CartResponse(BaseModel):
    """Server-calculated cart response scoped to a user and restaurant."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: CartId
    user_id: UserId
    restaurant_id: RestaurantId
    items: list[CartItemResponse] = Field(default_factory=list)
    subtotal: MoneyAmount
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_subtotal(self) -> CartResponse:
        expected = sum((item.item_subtotal for item in self.items), Decimal("0.00"))
        if self.subtotal != expected:
            raise ValueError(
                f"subtotal ({self.subtotal}) must equal sum of item subtotals ({expected})."
            )
        return self


class CartAddItemApiRequest(BaseModel):
    """POST /api/cart/items payload (never accepts client prices, user_id, or restaurant_id)."""

    model_config = ConfigDict(extra="forbid")

    dish_id: DishId
    quantity: Quantity


class CartUpdateQuantityApiRequest(BaseModel):
    """PATCH /api/cart/items/{dish_id} payload."""

    model_config = ConfigDict(extra="forbid")

    quantity: Quantity


class CartRestaurantSummary(BaseModel):
    """Minimal safe restaurant details embedded in cart responses."""

    model_config = ConfigDict(extra="forbid")

    id: RestaurantId
    name: str
    city: str
    cuisine: str
    is_open: bool
    open_hours: str


class CartAddressSummary(BaseModel):
    """Minimal safe selected delivery address summary for cart responses."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    label: str | None = None
    line1: str
    city: str
    state: str
    country: str
    pincode: str
    has_coordinates: bool


class CartDishItemResponse(BaseModel):
    """Enriched server-calculated cart line item."""

    model_config = ConfigDict(extra="forbid")

    dish_id: DishId
    dish_name: str
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> CartDishItemResponse:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


CartDisplayStatus = Literal["EMPTY", "ACTIVE", "CONVERTED", "ABANDONED"]


class CartDetailResponse(BaseModel):
    """Persistent cart response with Decimal totals and optional delivery ETA estimate."""

    model_config = ConfigDict(extra="forbid")

    cart_id: UUID | None = None
    version: int = Field(ge=0)
    status: CartDisplayStatus
    restaurant_id: RestaurantId | None = None
    restaurant: CartRestaurantSummary | None = None
    items: list[CartDishItemResponse] = Field(default_factory=list)
    subtotal: MoneyAmount
    delivery_address: CartAddressSummary | None = None
    delivery_estimate: DetailedDeliveryEstimateResponse | None = None
    delivery_estimate_unavailable_reason: str | None = None
    updated_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_subtotal(self) -> CartDetailResponse:
        expected = sum((item.item_subtotal for item in self.items), Decimal("0.00"))
        if self.subtotal != expected:
            raise ValueError(
                f"subtotal ({self.subtotal}) must equal sum of item subtotals ({expected})."
            )
        return self
