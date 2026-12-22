"""Centralized, deterministic, backend-enforced Safety Engine.

Enforces dietary restrictions, allergen exclusions, fail-closed handling of
unknown allergen declarations, user budgets, and the INR 2,000 additional-
confirmation threshold purely from authoritative backend code and persisted
database records. Catalog descriptions and client inputs are never trusted.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.models import DishModel
from app.domain.enums import Allergen, DietaryPreference, VegType
from app.repositories import UserRepository
from app.schemas.safety import SafetyDecision, SafetyViolation

# Separate from user budget: orders strictly exceeding INR 2,000 require
# additional confirmation (enforced in Phase 15; cannot be bypassed here).
ADDITIONAL_CONFIRMATION_THRESHOLD = Decimal("2000.00")

_VALID_DIETS: frozenset[str] = frozenset(item.value for item in DietaryPreference)
_VALID_ALLERGENS: frozenset[str] = frozenset(item.value for item in Allergen)
_CROSS_CONTAMINATION_NOTE = (
    "Safety checks use structured catalog declarations only and cannot guarantee "
    "absence of kitchen cross-contamination."
)


class SafetyViolationError(ValueError):
    """Raised when a dish, cart, or order fails mandatory backend safety rules."""

    def __init__(self, decision: SafetyDecision, message: str | None = None) -> None:
        self.decision = decision
        if message is None:
            summary = "; ".join(v.message for v in decision.violations) or "Safety policy rejected."
            message = summary
        super().__init__(message)


class AdditionalConfirmationRequiredError(SafetyViolationError):
    """Raised when an order exceeds the INR 2,000 additional-confirmation threshold."""


def _normalize_allergen_list(raw_allergens: Sequence[str]) -> tuple[list[str], list[str]]:
    """Return `(valid_sorted_unique, invalid_entries)` normalized to lowercase."""
    valid: set[str] = set()
    invalid: set[str] = set()
    for entry in raw_allergens:
        if not isinstance(entry, str):
            invalid.add(repr(entry))
            continue
        norm = entry.strip().lower()
        if not norm or norm not in _VALID_ALLERGENS:
            invalid.add(norm or "<empty>")
        else:
            valid.add(norm)
    return sorted(valid), sorted(invalid)


def get_effective_safety_profile(
    session: Session,
    user_id: uuid.UUID,
) -> tuple[str, list[str], Decimal | None]:
    """Read authoritative profile restrictions; fail closed to `veg` if profile absent."""
    profile = UserRepository(session).get_profile(user_id)
    if profile is None:
        return DietaryPreference.VEG.value, [], None
    budget = Decimal(str(profile.default_budget)) if profile.default_budget is not None else None
    return profile.dietary_preference, list(profile.allergens or []), budget


def _check_dish_rules(
    *,
    dish: DishModel,
    diet: str,
    excluded_allergens: list[str],
    invalid_exclusions: list[str],
) -> tuple[list[SafetyViolation], bool, bool]:
    violations: list[SafetyViolation] = []
    incomplete = False
    has_unknown_allergen = False

    norm_diet = diet.strip().lower() if isinstance(diet, str) else ""
    if norm_diet not in _VALID_DIETS:
        violations.append(
            SafetyViolation(
                code="UNKNOWN_DIETARY_POLICY",
                policy="dietary",
                message=f"Unsupported dietary preference '{diet}'; failing closed.",
                dish_id=dish.id,
                dish_name=dish.name,
            )
        )
    else:
        veg_type = dish.veg_type
        if norm_diet == DietaryPreference.VEG.value and veg_type != VegType.VEG.value:
            violations.append(
                SafetyViolation(
                    code="DIETARY_VIOLATION",
                    policy="dietary",
                    message=f"Dish '{dish.name}' ({veg_type}) violates 'veg' dietary preference.",
                    dish_id=dish.id,
                    dish_name=dish.name,
                )
            )
        elif norm_diet == DietaryPreference.EGGETARIAN.value and veg_type == VegType.NONVEG.value:
            violations.append(
                SafetyViolation(
                    code="DIETARY_VIOLATION",
                    policy="dietary",
                    message=(
                        f"Dish '{dish.name}' ({veg_type}) violates 'eggetarian' dietary preference."
                    ),
                    dish_id=dish.id,
                    dish_name=dish.name,
                )
            )
        elif norm_diet == DietaryPreference.JAIN.value and (
            veg_type != VegType.VEG.value or not dish.jain_friendly
        ):
            violations.append(
                SafetyViolation(
                    code="DIETARY_VIOLATION",
                    policy="dietary",
                    message=(
                        f"Dish '{dish.name}' is not explicitly marked Jain-friendly vegetarian."
                    ),
                    dish_id=dish.id,
                    dish_name=dish.name,
                )
            )

    if invalid_exclusions:
        violations.append(
            SafetyViolation(
                code="UNKNOWN_ALLERGEN_POLICY",
                policy="allergen",
                message=(
                    f"Unsupported allergen restriction(s) {invalid_exclusions}; failing closed."
                ),
                dish_id=dish.id,
                dish_name=dish.name,
            )
        )

    dish_allergens, invalid_dish_allergens = _normalize_allergen_list(dish.allergens or [])
    if invalid_dish_allergens:
        incomplete = True
        has_unknown_allergen = True
        violations.append(
            SafetyViolation(
                code="UNKNOWN_ALLERGEN_INFORMATION",
                policy="allergen",
                message=(
                    f"Dish '{dish.name}' has unrecognized allergen metadata "
                    f"{invalid_dish_allergens}; cannot verify safety."
                ),
                dish_id=dish.id,
                dish_name=dish.name,
            )
        )
    elif not dish_allergens:
        has_unknown_allergen = True
        if excluded_allergens:
            incomplete = True
            violations.append(
                SafetyViolation(
                    code="UNKNOWN_ALLERGEN_INFORMATION",
                    policy="allergen",
                    message=(
                        f"Dish '{dish.name}' has no declared allergen information and cannot be "
                        "verified against your allergen exclusions."
                    ),
                    dish_id=dish.id,
                    dish_name=dish.name,
                )
            )
    else:
        matched = sorted(set(dish_allergens) & set(excluded_allergens))
        for allergen in matched:
            violations.append(
                SafetyViolation(
                    code="ALLERGEN_VIOLATION",
                    policy="allergen",
                    message=(f"Dish '{dish.name}' declares excluded allergen '{allergen}'."),
                    dish_id=dish.id,
                    dish_name=dish.name,
                    allergen=allergen,
                )
            )

    return violations, incomplete, has_unknown_allergen


def evaluate_dish_safety(
    *,
    dish: DishModel,
    diet: str,
    excluded_allergens: Sequence[str],
) -> SafetyDecision:
    """Evaluate a single dish against authoritative dietary and allergen rules."""
    valid_excluded, invalid_excluded = _normalize_allergen_list(excluded_allergens)
    violations, incomplete, has_unknown = _check_dish_rules(
        dish=dish,
        diet=diet,
        excluded_allergens=valid_excluded,
        invalid_exclusions=invalid_excluded,
    )
    notes = [_CROSS_CONTAMINATION_NOTE]
    if has_unknown and not incomplete:
        notes.append(
            f"Dish '{dish.name}' has no declared allergens in source data (unknown, not verified "
            "allergen-free)."
        )
    return SafetyDecision(
        eligible=not violations,
        policy="dish",
        violations=violations,
        rejected_due_to_incomplete_info=incomplete,
        has_unknown_allergen_items=has_unknown,
        notes=notes,
    )


def evaluate_budget_eligibility(
    *,
    amount: Decimal,
    default_budget: Decimal | None,
) -> SafetyDecision:
    """Evaluate user budget limit independently from the INR 2,000 confirmation threshold."""
    violations: list[SafetyViolation] = []
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount < Decimal("0.00"):
        violations.append(
            SafetyViolation(
                code="INVALID_PRICE",
                policy="budget",
                message="Order amount must be a finite non-negative Decimal.",
            )
        )
        return SafetyDecision(eligible=False, policy="budget", violations=violations)

    normalized_budget: Decimal | None = None
    if default_budget is not None:
        if (
            not isinstance(default_budget, Decimal)
            or not default_budget.is_finite()
            or default_budget < Decimal("0.00")
        ):
            violations.append(
                SafetyViolation(
                    code="INVALID_PRICE",
                    policy="budget",
                    message="Configured user budget is invalid; failing closed.",
                )
            )
        else:
            normalized_budget = default_budget
            if amount > default_budget:
                violations.append(
                    SafetyViolation(
                        code="BUDGET_EXCEEDED",
                        policy="budget",
                        message=(
                            f"Amount INR {amount:.2f} exceeds configured budget "
                            f"INR {default_budget:.2f}."
                        ),
                        actual_amount=amount,
                        permitted_amount=default_budget,
                    )
                )

    requires_extra_confirm = amount > ADDITIONAL_CONFIRMATION_THRESHOLD
    notes = []
    if requires_extra_confirm:
        notes.append(
            f"Amount INR {amount:.2f} exceeds INR {ADDITIONAL_CONFIRMATION_THRESHOLD:.2f} and "
            "requires additional confirmation."
        )

    return SafetyDecision(
        eligible=not violations,
        policy="budget",
        violations=violations,
        requires_additional_confirmation=requires_extra_confirm,
        applicable_amount=amount,
        budget_limit=normalized_budget,
        additional_confirmation_threshold=ADDITIONAL_CONFIRMATION_THRESHOLD,
        notes=notes,
    )


def evaluate_cart_safety(
    *,
    dishes_and_quantities: Sequence[tuple[DishModel, int]],
    diet: str,
    excluded_allergens: Sequence[str],
    default_budget: Decimal | None,
    delivery_fee: Decimal = Decimal("0.00"),
    tax_amount: Decimal = Decimal("0.00"),
    is_order_attempt: bool = False,
) -> SafetyDecision:
    """Evaluate every cart item, persisted Decimal subtotal, budget, and confirmation threshold."""
    violations: list[SafetyViolation] = []
    incomplete = False
    has_unknown = False

    if not dishes_and_quantities:
        violations.append(
            SafetyViolation(
                code="EMPTY_SELECTION",
                policy="integrity",
                message="Cart contains no items to evaluate.",
            )
        )
        return SafetyDecision(
            eligible=False,
            policy="order" if is_order_attempt else "cart",
            violations=violations,
            additional_confirmation_threshold=ADDITIONAL_CONFIRMATION_THRESHOLD,
        )

    valid_excluded, invalid_excluded = _normalize_allergen_list(excluded_allergens)
    subtotal = Decimal("0.00")

    for dish, quantity in dishes_and_quantities:
        dish_violations, dish_incomplete, dish_unknown = _check_dish_rules(
            dish=dish,
            diet=diet,
            excluded_allergens=valid_excluded,
            invalid_exclusions=invalid_excluded,
        )
        violations.extend(dish_violations)
        incomplete = incomplete or dish_incomplete
        has_unknown = has_unknown or dish_unknown

        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            violations.append(
                SafetyViolation(
                    code="INVALID_QUANTITY",
                    policy="integrity",
                    message=f"Invalid quantity {quantity!r} for dish '{dish.name}'.",
                    dish_id=dish.id,
                    dish_name=dish.name,
                )
            )
            continue

        unit_price = Decimal(str(dish.price))
        if not unit_price.is_finite() or unit_price <= Decimal("0.00"):
            violations.append(
                SafetyViolation(
                    code="INVALID_PRICE",
                    policy="integrity",
                    message=f"Dish '{dish.name}' has an invalid persisted price.",
                    dish_id=dish.id,
                    dish_name=dish.name,
                )
            )
            continue

        subtotal += unit_price * quantity

    applicable_amount = subtotal + delivery_fee + tax_amount
    budget_decision = evaluate_budget_eligibility(
        amount=applicable_amount,
        default_budget=default_budget,
    )
    violations.extend(budget_decision.violations)

    requires_extra_confirm = budget_decision.requires_additional_confirmation
    notes = [_CROSS_CONTAMINATION_NOTE, *budget_decision.notes]
    if has_unknown and not incomplete:
        notes.append(
            "One or more dishes have no declared allergen information (unknown, not verified "
            "allergen-free)."
        )

    if is_order_attempt and requires_extra_confirm:
        violations.append(
            SafetyViolation(
                code="ADDITIONAL_CONFIRMATION_REQUIRED",
                policy="confirmation",
                message=(
                    f"Order total INR {applicable_amount:.2f} exceeds "
                    f"INR {ADDITIONAL_CONFIRMATION_THRESHOLD:.2f} and requires additional "
                    "confirmation (Phase 15 workflow not yet active)."
                ),
                actual_amount=applicable_amount,
                permitted_amount=ADDITIONAL_CONFIRMATION_THRESHOLD,
            )
        )

    return SafetyDecision(
        eligible=not violations,
        policy="order" if is_order_attempt else "cart",
        violations=violations,
        requires_additional_confirmation=requires_extra_confirm,
        rejected_due_to_incomplete_info=incomplete,
        applicable_amount=applicable_amount,
        budget_limit=default_budget,
        additional_confirmation_threshold=ADDITIONAL_CONFIRMATION_THRESHOLD,
        has_unknown_allergen_items=has_unknown,
        notes=notes,
    )


def evaluate_order_safety(
    session: Session,
    *,
    user_id: uuid.UUID,
    dishes_and_quantities: Sequence[tuple[DishModel, int]],
    delivery_fee: Decimal = Decimal("0.00"),
    tax_amount: Decimal = Decimal("0.00"),
) -> SafetyDecision:
    """Re-read the authoritative user profile and enforce full pre-order safety."""
    diet, excluded_allergens, default_budget = get_effective_safety_profile(session, user_id)
    return evaluate_cart_safety(
        dishes_and_quantities=dishes_and_quantities,
        diet=diet,
        excluded_allergens=excluded_allergens,
        default_budget=default_budget,
        delivery_fee=delivery_fee,
        tax_amount=tax_amount,
        is_order_attempt=True,
    )
