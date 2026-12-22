"""API request and response schemas for order previews, placement, and cancellation."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import OrderStatus
from app.domain.types import (
    AwareDatetime,
    CartId,
    ConfirmationId,
    DishId,
    MoneyAmount,
    NonBlankStr,
    OrderId,
    PositiveMoneyAmount,
    Quantity,
    RestaurantId,
    UserId,
)
from app.schemas.restaurant import PaginationMeta
from app.schemas.user import AddressSchema


class OrderPreviewRequest(BaseModel):
    """Request to preview server-calculated totals before confirmation."""

    model_config = ConfigDict(extra="forbid")

    cart_id: CartId
    delivery_address: AddressSchema


class OrderPreviewItemResponse(BaseModel):
    """Server-priced item summary inside an order preview."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    dish_id: DishId
    dish_name: NonBlankStr = Field(min_length=1, max_length=200)
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> OrderPreviewItemResponse:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


class OrderPreviewResponse(BaseModel):
    """Preview returned with a distinct confirmation ID prior to order placement."""

    model_config = ConfigDict(extra="forbid")

    confirmation_id: ConfirmationId
    cart_id: CartId
    restaurant_id: RestaurantId
    items: list[OrderPreviewItemResponse] = Field(min_length=1)
    subtotal: MoneyAmount
    delivery_fee: MoneyAmount
    tax_amount: MoneyAmount
    total_amount: MoneyAmount
    delivery_address: AddressSchema
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def validate_amounts(self) -> OrderPreviewResponse:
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


class PlaceOrderRequest(BaseModel):
    """Request to place an order referencing an explicit confirmation ID."""

    model_config = ConfigDict(extra="forbid")

    cart_id: CartId
    confirmation_id: ConfirmationId


class CancelOrderRequest(BaseModel):
    """Request to cancel an eligible order with an optional reason."""

    model_config = ConfigDict(extra="forbid")

    reason: NonBlankStr | None = Field(default=None, min_length=1, max_length=500)


class OrderItemResponse(BaseModel):
    """Order line item exposed in order responses."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    dish_id: DishId
    dish_name: NonBlankStr = Field(min_length=1, max_length=200)
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> OrderItemResponse:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


class OrderResponse(BaseModel):
    """Public order representation returned after placement or lookup."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: OrderId
    user_id: UserId
    restaurant_id: RestaurantId
    confirmation_id: ConfirmationId
    status: OrderStatus
    items: list[OrderItemResponse] = Field(min_length=1)
    subtotal: MoneyAmount
    delivery_fee: MoneyAmount
    tax_amount: MoneyAmount
    total_amount: MoneyAmount
    delivery_address: AddressSchema
    cancellation_reason: NonBlankStr | None = Field(default=None, min_length=1, max_length=500)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_order_invariants(self) -> OrderResponse:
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


class OrderAddressSnapshotResponse(BaseModel):
    """Immutable delivery address snapshot stored on an order."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = None
    recipient_name: str | None = None
    phone: str | None = None
    line1: str
    line2: str | None = None
    landmark: str | None = None
    city: str
    state: str
    pincode: str
    lat: float | None = None
    lng: float | None = None


class OrderDishSnapshotResponse(BaseModel):
    """Immutable dish snapshot captured at purchase time (`dish_id` may become null later)."""

    model_config = ConfigDict(extra="forbid")

    dish_id: str | None = None
    dish_name: str
    quantity: Quantity
    unit_price: PositiveMoneyAmount
    item_subtotal: MoneyAmount

    @model_validator(mode="after")
    def validate_item_subtotal(self) -> OrderDishSnapshotResponse:
        expected = self.unit_price * self.quantity
        if self.item_subtotal != expected:
            raise ValueError(
                f"item_subtotal ({self.item_subtotal}) must equal "
                f"unit_price * quantity ({expected})."
            )
        return self


class OrderDeliverySnapshotResponse(BaseModel):
    """Delivery fulfillment status, ETA breakdown, and lifecycle timestamps."""

    model_config = ConfigDict(extra="forbid")

    status: OrderStatus
    prep_minutes: int | None = None
    travel_minutes: int | None = None
    total_minutes: int | None = None
    estimated_delivery_at: AwareDatetime | None = None
    accepted_at: AwareDatetime | None = None
    preparing_at: AwareDatetime | None = None
    out_for_delivery_at: AwareDatetime | None = None
    delivered_at: AwareDatetime | None = None
    cancelled_at: AwareDatetime | None = None
    note: str | None = None


class OrderDetailApiResponse(BaseModel):
    """Authenticated order detail response including snapshots and delivery tracking."""

    model_config = ConfigDict(extra="forbid")

    id: OrderId
    user_id: UUID
    restaurant_id: RestaurantId
    restaurant_name: str
    confirmation_id: ConfirmationId
    status: OrderStatus
    items: list[OrderDishSnapshotResponse] = Field(min_length=1)
    subtotal: MoneyAmount
    delivery_fee: MoneyAmount
    tax_amount: MoneyAmount
    total_amount: MoneyAmount
    delivery_address: OrderAddressSnapshotResponse
    delivery: OrderDeliverySnapshotResponse | None = None
    cancellation_reason: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class OrderListApiResponse(BaseModel):
    """Paginated list of orders owned by the authenticated user."""

    model_config = ConfigDict(extra="forbid")

    items: list[OrderDetailApiResponse]
    pagination: PaginationMeta
