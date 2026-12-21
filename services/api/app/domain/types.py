"""Shared validated types used across Twiggy Genie domain models and schemas."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, Field, SecretStr

from app.domain.enums import Allergen

_OPEN_HOURS_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")
_EMAIL_LABEL_RE = re.compile(r"^[A-Za-z0-9-]+$")


def _validate_open_hours(value: str) -> str:
    """Validate HH:MM-HH:MM opening-hours strings, allowing overnight windows."""
    match = _OPEN_HOURS_RE.fullmatch(value)
    if match is None:
        raise ValueError("open_hours must use 'HH:MM-HH:MM' 24-hour format.")
    start_hour, start_min, end_hour, end_min = (int(group) for group in match.groups())
    if not (0 <= start_hour <= 23 and 0 <= end_hour <= 23):
        raise ValueError("open_hours hour values must be between 00 and 23.")
    if not (0 <= start_min <= 59 and 0 <= end_min <= 59):
        raise ValueError("open_hours minute values must be between 00 and 59.")
    return value


def _validate_email(value: str) -> str:
    """Validate basic email structure strictly without adding email-validator yet."""
    if value != value.strip() or any(ch.isspace() for ch in value):
        raise ValueError("Email address must not contain whitespace.")
    if len(value) > 254:
        raise ValueError("Email address must not exceed 254 characters.")
    if value.count("@") != 1:
        raise ValueError("Email address must contain exactly one '@'.")

    local, domain = value.split("@")
    if not local or len(local) > 64:
        raise ValueError("Email local part must be between 1 and 64 characters.")
    if not domain or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Email domain must contain a valid dot-separated hostname.")
    labels = domain.split(".")
    if any(not label or not _EMAIL_LABEL_RE.fullmatch(label) for label in labels):
        raise ValueError("Email domain contains invalid characters.")
    if labels[-1].isdigit() or len(labels[-1]) < 2:
        raise ValueError("Email domain must end with a valid top-level domain.")
    return value


def _validate_timezone_aware(value: datetime) -> datetime:
    """Reject naive datetimes so all persisted and exchanged timestamps are unambiguous."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (include UTC offset or 'Z').")
    return value


def _reject_bool(value: Any) -> Any:
    """Reject Python/JSON booleans before numeric coercion (bool subclasses int)."""
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields.")
    return value


def _validate_non_blank(value: str) -> str:
    """Reject empty or whitespace-only strings without modifying the input."""
    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only.")
    return value


def _validate_non_blank_secret(value: SecretStr) -> SecretStr:
    """Reject whitespace-only passwords without trimming or echoing the secret."""
    if not value.get_secret_value().strip():
        raise ValueError("Password must not be empty or whitespace-only.")
    return value


def _validate_unique_allergens(values: list[Allergen]) -> list[Allergen]:
    """Reject duplicate allergen entries within a single list."""
    if len(values) != len(set(values)):
        raise ValueError("Allergen list must not contain duplicates.")
    return values


# Identifiers — confirmation IDs use a distinct prefix so they cannot be
# confused with ordinary order IDs.
RestaurantId = Annotated[str, Field(pattern=r"^R\d{3,}$", max_length=32)]
DishId = Annotated[str, Field(pattern=r"^D\d{4,}$", max_length=32)]
UserId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
CartId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
OrderId = Annotated[str, Field(pattern=r"^ORD-[A-Za-z0-9_-]{6,64}$")]
ConfirmationId = Annotated[str, Field(pattern=r"^CNF-[A-Za-z0-9_-]{8,64}$")]

# Monetary amounts — use Decimal to prevent IEEE-754 floating-point rounding drift.
MoneyAmount = Annotated[
    Decimal,
    Field(ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False),
]
PositiveMoneyAmount = Annotated[
    Decimal,
    Field(gt=0, max_digits=12, decimal_places=2, allow_inf_nan=False),
]

# Catalog and geographic constraints derived from the actual v1 dataset.
# BeforeValidator(_reject_bool) prevents True/False from coercing to 1/0.
Latitude = Annotated[
    float,
    BeforeValidator(_reject_bool),
    Field(ge=-90.0, le=90.0, allow_inf_nan=False),
]
Longitude = Annotated[
    float,
    BeforeValidator(_reject_bool),
    Field(ge=-180.0, le=180.0, allow_inf_nan=False),
]
Rating = Annotated[
    float,
    BeforeValidator(_reject_bool),
    Field(ge=0.0, le=5.0, allow_inf_nan=False),
]
# Actual v1 restaurants contain price bands 1..3 (README claimed 1..4).
PriceBand = Annotated[int, BeforeValidator(_reject_bool), Field(ge=1, le=3)]
# Actual v1 dishes contain spice levels 0..5 (README claimed 1..5).
SpiceLevel = Annotated[int, BeforeValidator(_reject_bool), Field(ge=0, le=5)]
PrepMinutes = Annotated[int, BeforeValidator(_reject_bool), Field(ge=1, le=240)]
DurationMinutes = Annotated[int, BeforeValidator(_reject_bool), Field(ge=0, le=360)]
Quantity = Annotated[int, BeforeValidator(_reject_bool), Field(ge=1, le=100)]
IndianPincode = Annotated[str, Field(pattern=r"^[1-9]\d{5}$")]

NonBlankStr = Annotated[str, AfterValidator(_validate_non_blank)]
NonBlankSecret = Annotated[SecretStr, AfterValidator(_validate_non_blank_secret)]
OpenHours = Annotated[str, AfterValidator(_validate_open_hours)]
EmailAddress = Annotated[str, AfterValidator(_validate_email)]
AwareDatetime = Annotated[datetime, AfterValidator(_validate_timezone_aware)]
AllergenList = Annotated[list[Allergen], AfterValidator(_validate_unique_allergens)]
