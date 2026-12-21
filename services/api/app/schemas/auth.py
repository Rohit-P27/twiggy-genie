"""Pydantic schemas for authentication endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from app.domain.types import AwareDatetime, NonBlankSecret, NonBlankStr, _validate_email

if TYPE_CHECKING:
    from app.db.models import UserModel


def _normalize_email(value: Any) -> Any:
    """Trim surrounding whitespace and lowercase string email inputs before validation."""
    if isinstance(value, str):
        return value.strip().lower()
    return value


NormalizedEmail = Annotated[
    str,
    BeforeValidator(_normalize_email),
    AfterValidator(_validate_email),
]


class AuthRegisterRequest(BaseModel):
    """Public registration request; rejects privileged or unknown fields."""

    # hide_input_in_errors prevents raw passwords from leaking into 422 responses.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: NonBlankStr = Field(min_length=1, max_length=120)
    email: NormalizedEmail
    password: NonBlankSecret = Field(min_length=12, max_length=128)


class AuthLoginRequest(BaseModel):
    """Login request normalizing email consistently with registration."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    email: NormalizedEmail
    password: NonBlankSecret = Field(min_length=1, max_length=128)


class AuthUserResponse(BaseModel):
    """Safe public representation of an authenticated user (never includes password hashes)."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    name: NonBlankStr = Field(min_length=1, max_length=120)
    email: str
    is_active: bool
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @classmethod
    def from_orm_user(cls, user: UserModel) -> AuthUserResponse:
        """Build response from a persisted UserModel, restoring UTC tzinfo on SQLite reads."""
        created_at = _ensure_utc(user.created_at)
        updated_at = _ensure_utc(user.updated_at)
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            is_active=user.is_active,
            created_at=created_at,
            updated_at=updated_at,
        )


def _ensure_utc(value: datetime) -> datetime:
    """Attach UTC tzinfo when SQLite returns naive timestamps for DateTime(timezone=True)."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value


class TokenResponse(BaseModel):
    """Bearer access-token response returned on successful registration or login."""

    model_config = ConfigDict(extra="forbid")

    access_token: str = Field(min_length=1)
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(gt=0)
    user: AuthUserResponse
