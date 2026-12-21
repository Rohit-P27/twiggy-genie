"""API request and response schemas for users, auth inputs, and preferences."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import DietaryPreference
from app.domain.types import (
    AllergenList,
    AwareDatetime,
    EmailAddress,
    IndianPincode,
    Latitude,
    Longitude,
    MoneyAmount,
    NonBlankSecret,
    NonBlankStr,
    UserId,
)


class AddressSchema(BaseModel):
    """Structured Indian food-delivery address payload."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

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
    def validate_coordinates_pair(self) -> AddressSchema:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must either both be provided or both be omitted.")
        return self


class UserRegisterRequest(BaseModel):
    """Registration payload accepting a SecretStr password (never echoed back)."""

    # hide_input_in_errors prevents Pydantic from echoing raw passwords in ValidationError.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: NonBlankStr = Field(min_length=1, max_length=120)
    email: EmailAddress
    password: NonBlankSecret = Field(min_length=8, max_length=128)
    dietary_preference: DietaryPreference = DietaryPreference.VEG
    allergens: AllergenList = Field(default_factory=list)
    default_budget: MoneyAmount | None = None
    default_address: AddressSchema | None = None


class UserLoginRequest(BaseModel):
    """Login credentials payload."""

    # hide_input_in_errors prevents Pydantic from echoing raw passwords in ValidationError.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    email: EmailAddress
    password: NonBlankSecret = Field(min_length=1, max_length=128)


class UserProfileUpdateRequest(BaseModel):
    """Partial update payload for user profile and food preferences."""

    model_config = ConfigDict(extra="forbid")

    name: NonBlankStr | None = Field(default=None, min_length=1, max_length=120)
    dietary_preference: DietaryPreference | None = None
    allergens: AllergenList | None = None
    default_budget: MoneyAmount | None = None
    default_address: AddressSchema | None = None


class UserProfileResponse(BaseModel):
    """Public user dietary preference and delivery profile."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    dietary_preference: DietaryPreference
    allergens: AllergenList = Field(default_factory=list)
    default_budget: MoneyAmount | None = None
    default_address: AddressSchema | None = None


class UserResponse(BaseModel):
    """Public user response intentionally free of password or hash fields."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UserId
    name: NonBlankStr = Field(min_length=1, max_length=120)
    email: EmailAddress
    profile: UserProfileResponse
    created_at: AwareDatetime
    updated_at: AwareDatetime
