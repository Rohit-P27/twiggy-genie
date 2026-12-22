"""API schemas for delivery estimates, ETA breakdowns, and tracking."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import DeliveryTrackingStatus
from app.domain.types import AwareDatetime, DurationMinutes, NonBlankStr, OrderId, RestaurantId


class EtaBreakdownSchema(BaseModel):
    """Separate preparation, travel, and total ETA durations in minutes."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    prep_minutes: DurationMinutes
    travel_minutes: DurationMinutes
    total_minutes: DurationMinutes

    @model_validator(mode="after")
    def validate_total_minutes(self) -> EtaBreakdownSchema:
        expected = self.prep_minutes + self.travel_minutes
        if self.total_minutes != expected:
            raise ValueError(
                f"total_minutes ({self.total_minutes}) must equal "
                f"prep_minutes + travel_minutes ({expected})."
            )
        return self


class DeliveryEstimateResponse(BaseModel):
    """Delivery estimate response separating prep, travel, and total ETA."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    restaurant_id: RestaurantId
    eta: EtaBreakdownSchema
    calculated_at: AwareDatetime
    estimated_delivery_at: AwareDatetime

    @model_validator(mode="after")
    def validate_estimated_delivery(self) -> DeliveryEstimateResponse:
        expected = self.calculated_at + timedelta(minutes=self.eta.total_minutes)
        if self.estimated_delivery_at != expected:
            raise ValueError(
                "estimated_delivery_at must equal "
                "calculated_at + timedelta(minutes=eta.total_minutes)."
            )
        return self


class DeliveryTrackingResponse(BaseModel):
    """Current delivery tracking state returned for an order."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    order_id: OrderId
    status: DeliveryTrackingStatus
    eta: EtaBreakdownSchema | None = None
    note: NonBlankStr | None = Field(default=None, min_length=1, max_length=300)
    updated_at: AwareDatetime


class DeliveryStatusUpdateRequest(BaseModel):
    """Request payload representing a delivery tracking status update."""

    model_config = ConfigDict(extra="forbid")

    status: DeliveryTrackingStatus
    eta: EtaBreakdownSchema | None = None
    note: NonBlankStr | None = Field(default=None, min_length=1, max_length=300)
    updated_at: AwareDatetime


DEFAULT_DELIVERY_ESTIMATE_NOTE = (
    "Estimated straight-line (Haversine) distance; actual road distance, traffic, "
    "weather, and courier availability are not modeled. Not a guaranteed delivery time."
)


class DetailedDeliveryEstimateResponse(BaseModel):
    """Typed output of the deterministic Haversine delivery estimation engine."""

    model_config = ConfigDict(extra="forbid")

    restaurant_id: RestaurantId
    address_id: UUID
    distance_km: Decimal = Field(ge=0, max_digits=10, decimal_places=3, allow_inf_nan=False)
    distance_method: Literal["haversine_straight_line"] = "haversine_straight_line"
    average_speed_kmh: Decimal = Field(gt=0, max_digits=6, decimal_places=2, allow_inf_nan=False)
    prep_minutes: DurationMinutes
    travel_minutes: DurationMinutes
    total_eta_minutes: DurationMinutes
    is_estimate: Literal[True] = True
    estimate_note: str = DEFAULT_DELIVERY_ESTIMATE_NOTE
    calculated_at: AwareDatetime | None = None
    estimated_delivery_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_invariants(self) -> DetailedDeliveryEstimateResponse:
        expected_total = self.prep_minutes + self.travel_minutes
        if self.total_eta_minutes != expected_total:
            raise ValueError(
                f"total_eta_minutes ({self.total_eta_minutes}) must equal "
                f"prep_minutes + travel_minutes ({expected_total})."
            )
        if (self.calculated_at is None) != (self.estimated_delivery_at is None):
            raise ValueError(
                "calculated_at and estimated_delivery_at must both be set or both omitted."
            )
        if self.calculated_at is not None and self.estimated_delivery_at is not None:
            expected_eta = self.calculated_at + timedelta(minutes=self.total_eta_minutes)
            if self.estimated_delivery_at != expected_eta:
                raise ValueError(
                    "estimated_delivery_at must equal "
                    "calculated_at + timedelta(minutes=total_eta_minutes)."
                )
        return self
