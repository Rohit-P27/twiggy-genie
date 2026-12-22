"""Structured Pydantic schemas for deterministic food-safety and policy decisions."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SafetyViolationCode = Literal[
    "DIETARY_VIOLATION",
    "UNKNOWN_DIETARY_POLICY",
    "ALLERGEN_VIOLATION",
    "UNKNOWN_ALLERGEN_INFORMATION",
    "UNKNOWN_ALLERGEN_POLICY",
    "BUDGET_EXCEEDED",
    "INVALID_PRICE",
    "INVALID_QUANTITY",
    "EMPTY_SELECTION",
    "ADDITIONAL_CONFIRMATION_REQUIRED",
]

SafetyPolicyName = Literal["dish", "cart", "budget", "order"]


class SafetyViolation(BaseModel):
    """Actionable rejection or warning item produced by the backend Safety Engine."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: SafetyViolationCode
    policy: Literal["dietary", "allergen", "budget", "confirmation", "integrity"]
    message: str
    dish_id: str | None = None
    dish_name: str | None = None
    allergen: str | None = None
    actual_amount: Decimal | None = None
    permitted_amount: Decimal | None = None


class SafetyDecision(BaseModel):
    """Deterministic backend safety evaluation result (never client-supplied)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    eligible: bool
    policy: SafetyPolicyName
    violations: list[SafetyViolation] = Field(default_factory=list)
    requires_additional_confirmation: bool = False
    rejected_due_to_incomplete_info: bool = False
    applicable_amount: Decimal | None = None
    budget_limit: Decimal | None = None
    additional_confirmation_threshold: Decimal | None = None
    has_unknown_allergen_items: bool = False
    notes: list[str] = Field(default_factory=list)
