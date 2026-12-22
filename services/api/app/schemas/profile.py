"""Pydantic schemas for authenticated user profile and address management."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.domain.enums import Allergen, DietaryPreference
from app.domain.types import (
    AllergenList,
    AwareDatetime,
    IndianPincode,
    Latitude,
    Longitude,
    NonBlankStr,
    _reject_bool,
)
from app.schemas.auth import _ensure_utc

if TYPE_CHECKING:
    from app.db.models import AddressModel, UserProfileModel

_PHONE_CHARS_RE = re.compile(r"^\+?[0-9][0-9 -]*[0-9]$")


def _validate_phone(value: str) -> str:
    """Validate phone numbers strictly (10-15 digits, optional leading '+')."""
    if value != value.strip():
        raise ValueError("Phone number must not have leading or trailing whitespace.")
    if not _PHONE_CHARS_RE.fullmatch(value):
        raise ValueError("Phone number may contain only digits, spaces, hyphens, and leading '+'.")
    digits = [ch for ch in value if ch.isdigit()]
    if not (10 <= len(digits) <= 15):
        raise ValueError("Phone number must contain between 10 and 15 digits.")
    return value


def _reject_float_budget(value: object) -> object:
    """Reject booleans and reject NaN/Inf; preserve exact Decimal/int/numeric-string errors."""
    value = _reject_bool(value)
    return value


# Positive INR monetary amount; rejects booleans, zero, negative values, and >2 decimals.
StrictPositiveMoney = Annotated[
    Decimal,
    BeforeValidator(_reject_float_budget),
    Field(gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False),
]
PhoneNumber = Annotated[str, Field(min_length=10, max_length=20), AfterValidator(_validate_phone)]


class ProfileUpdateRequest(BaseModel):
    """Partial/full update payload for the authenticated user's profile.

    Only fields explicitly present in the request body (`model_fields_set`) are
    modified so updating one preference never resets unrelated fields.
    """

    model_config = ConfigDict(extra="forbid")

    diet: DietaryPreference | None = None
    allergens: AllergenList | None = None
    default_budget: StrictPositiveMoney | None = None
    default_address_id: uuid.UUID | None = None


class ProfileResponse(BaseModel):
    """Authenticated user's persisted dietary, allergen, budget, and default-address profile."""

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    diet: DietaryPreference
    allergens: list[Allergen] = Field(default_factory=list)
    default_budget: Decimal | None = None
    default_address_id: uuid.UUID | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @classmethod
    def from_orm_profile(cls, profile: UserProfileModel) -> ProfileResponse:
        return cls(
            user_id=profile.user_id,
            diet=DietaryPreference(profile.dietary_preference),
            allergens=[Allergen(value) for value in profile.allergens],
            default_budget=profile.default_budget,
            default_address_id=profile.default_address_id,
            created_at=_ensure_utc(profile.created_at),
            updated_at=_ensure_utc(profile.updated_at),
        )


class AddressCreateRequest(BaseModel):
    """Payload for creating a new saved delivery address owned by the current user."""

    model_config = ConfigDict(extra="forbid")

    label: NonBlankStr = Field(min_length=1, max_length=50)
    recipient_name: NonBlankStr = Field(min_length=1, max_length=120)
    phone: PhoneNumber
    line1: NonBlankStr = Field(min_length=1, max_length=200)
    line2: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    landmark: NonBlankStr | None = Field(default=None, min_length=1, max_length=150)
    city: NonBlankStr = Field(min_length=1, max_length=100)
    state: NonBlankStr = Field(min_length=1, max_length=100)
    country: NonBlankStr = Field(default="India", min_length=1, max_length=64)
    pincode: IndianPincode
    lat: Latitude | None = None
    lng: Longitude | None = None
    is_default: bool = False

    @model_validator(mode="after")
    def validate_coordinates_pair(self) -> AddressCreateRequest:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must either both be provided or both be omitted.")
        return self


class AddressUpdateRequest(BaseModel):
    """Payload for updating a saved delivery address (preserves omitted fields)."""

    model_config = ConfigDict(extra="forbid")

    label: NonBlankStr | None = Field(default=None, min_length=1, max_length=50)
    recipient_name: NonBlankStr | None = Field(default=None, min_length=1, max_length=120)
    phone: PhoneNumber | None = None
    line1: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    line2: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    landmark: NonBlankStr | None = Field(default=None, min_length=1, max_length=150)
    city: NonBlankStr | None = Field(default=None, min_length=1, max_length=100)
    state: NonBlankStr | None = Field(default=None, min_length=1, max_length=100)
    country: NonBlankStr | None = Field(default=None, min_length=1, max_length=64)
    pincode: IndianPincode | None = None
    lat: Latitude | None = None
    lng: Longitude | None = None
    is_default: bool | None = None


class AddressResponse(BaseModel):
    """Safe public representation of a user-owned saved delivery address."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    label: str | None = None
    recipient_name: str | None = None
    phone: str | None = None
    line1: str
    line2: str | None = None
    landmark: str | None = None
    city: str
    state: str
    country: str
    pincode: str
    lat: float | None = None
    lng: float | None = None
    is_default: bool
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @classmethod
    def from_orm_address(cls, address: AddressModel) -> AddressResponse:
        return cls(
            id=address.id,
            label=address.label,
            recipient_name=address.recipient_name,
            phone=address.phone,
            line1=address.line1,
            line2=address.line2,
            landmark=address.landmark,
            city=address.city,
            state=address.state,
            country=address.country,
            pincode=address.pincode,
            lat=address.lat,
            lng=address.lng,
            is_default=address.is_default,
            created_at=_ensure_utc(address.created_at),
            updated_at=_ensure_utc(address.updated_at),
        )
