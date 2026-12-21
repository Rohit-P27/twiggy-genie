"""API schemas for delivery estimates, ETA breakdowns, and tracking."""

from __future__ import annotations

from datetime import timedelta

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
