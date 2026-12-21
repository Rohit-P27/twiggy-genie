# Twiggy Genie — Phase 02.2 Report: Pydantic Schemas and Domain Models

## 1. Objective

Establish reusable, strict, Pydantic v2 (`2.14.4`) data contracts and internal domain models for restaurants, dishes, users/preferences, carts, orders, and delivery estimates/tracking — verified against the actual extracted Twiggy Genie v1 dataset without adding any database tables, API endpoints, authentication logic, MCP tools, agent logic, or new dependencies.

## 2. Architecture & Model Organization

```text
services/api/app/
├── domain/
│   ├── __init__.py      # Public domain exports
│   ├── enums.py         # Finite domain StrEnums
│   ├── types.py         # Annotated validated types (IDs, Decimal money, coordinates, hours, email, TZ datetime)
│   └── models.py        # Immutable internal domain entities (DomainModel base with extra="forbid", frozen=True)
└── schemas/
    ├── __init__.py      # Public source & API schema exports
    ├── restaurant.py    # RestaurantSource, RestaurantSummary, RestaurantResponse
    ├── dish.py          # DishSource, DishResponse
    ├── user.py          # AddressSchema, UserRegisterRequest, UserLoginRequest, UserProfileUpdateRequest, UserProfileResponse, UserResponse
    ├── cart.py          # AddToCartRequest, UpdateCartItemRequest, RemoveCartItemRequest, CartItemResponse, CartResponse
    ├── order.py         # OrderPreviewRequest, OrderPreviewItemResponse, OrderPreviewResponse, PlaceOrderRequest, CancelOrderRequest, OrderItemResponse, OrderResponse
    └── delivery.py      # EtaBreakdownSchema, DeliveryEstimateResponse, DeliveryTrackingResponse, DeliveryStatusUpdateRequest
```

### Dependency Flow (Zero Circular Imports)
1. `app.domain.enums` → stdlib `StrEnum` only.
2. `app.domain.types` → stdlib + `pydantic` + `app.domain.enums`.
3. `app.domain.models` → `app.domain.enums` + `app.domain.types` + `pydantic`.
4. `app.schemas.*` → `app.domain.enums` + `app.domain.types` + `pydantic` (plus `AddressSchema` reused in `app.schemas.order`).

### Separation of Responsibilities
- **Source dataset schemas (`RestaurantSource`, `DishSource`):** Exact contracts for the raw v1 dataset JSON records (`extra="forbid"`, `frozen=True`). Leave untrusted `description` text completely unaltered.
- **Internal domain entities (`app.domain.models`):** Immutable core business representations decoupled from HTTP payloads and future SQLAlchemy ORM models.
- **API request/response schemas (`app.schemas.*`):** Request payloads enforce `extra="forbid"` and exclude server-calculated prices/totals/statuses; response payloads enable `from_attributes=True` and exclude sensitive fields (no `password` or `password_hash`).

## 3. Exact Enums Created (`app/domain/enums.py`)

- `VegType`: `veg`, `nonveg`, `egg`
- `DietaryPreference`: `veg`, `jain`, `eggetarian`, `nonveg`
- `Allergen`: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`
- `OrderStatus`: `PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`
- `DeliveryTrackingStatus`: `PENDING`, `PREPARING`, `PICKED_UP`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`

## 4. Shared Validation Rules (`app/domain/types.py`)

- **Identifiers:**
  - `RestaurantId`: `^R\d{3,}$` (max 32)
  - `DishId`: `^D\d{4,}$` (max 32)
  - `UserId`, `CartId`: `^[A-Za-z0-9_-]+$` (1..64)
  - `OrderId`: `^ORD-[A-Za-z0-9_-]{6,64}$`
  - `ConfirmationId`: `^CNF-[A-Za-z0-9_-]{8,64}$` (distinct prefix prevents order/confirmation ID confusion)
- **Monetary (`Decimal`, never `float`):**
  - `MoneyAmount`: `ge=0`, `max_digits=12`, `decimal_places=2`, `allow_inf_nan=False`
  - `PositiveMoneyAmount`: `gt=0`, `max_digits=12`, `decimal_places=2`, `allow_inf_nan=False`
- **Catalog & geo (grounded in actual v1 data):**
  - `Latitude`: `-90.0..90.0`, `allow_inf_nan=False`
  - `Longitude`: `-180.0..180.0`, `allow_inf_nan=False`
  - `Rating`: `0.0..5.0`, `allow_inf_nan=False`
  - `PriceBand`: `1..3` (actual v1 dataset range; README claimed `1..4`)
  - `SpiceLevel`: `0..5` (actual v1 dataset range, 430 zeros; README claimed `1..5`)
  - `PrepMinutes`: `1..240`
  - `DurationMinutes`: `0..360`
  - `Quantity`: `1..100`
  - `OpenHours`: `HH:MM-HH:MM` 24-hour clock validation (`00..23:00..59`), permitting overnight windows such as `18:00-02:00`
  - `IndianPincode`: `^[1-9]\d{5}$` (6-digit Indian PIN code; no hardcoded cities/addresses)
  - `EmailAddress`: strict structural email validator (no whitespace, single `@`, valid hostname/TLD, max 254 chars) — avoids adding `email-validator` dependency in Phase 02.2
  - `AwareDatetime`: requires `tzinfo is not None` and `utcoffset() is not None`
  - `AllergenList`: `list[Allergen]` rejecting duplicates
- **Cross-field invariants (model validators):**
  - `Address` / `AddressSchema`: `(lat is None) == (lng is None)` (both present or both omitted)
  - `CartItem` / `CartItemResponse`: `item_subtotal == unit_price * quantity` (`Decimal`)
  - `Cart` / `CartResponse`: `subtotal == sum((i.item_subtotal for i in items), Decimal("0.00"))`
  - `OrderItem` / `OrderPreviewItemResponse` / `OrderItemResponse`: `item_subtotal == unit_price * quantity` (`Decimal`)
  - `Order` / `OrderPreviewResponse` / `OrderResponse`: `subtotal == sum((i.item_subtotal for i in items), Decimal("0.00"))` and `total_amount == subtotal + delivery_fee + tax_amount`
  - `Order` / `OrderResponse`: `cancellation_reason` allowed only when `status == OrderStatus.CANCELLED` (`None` permitted when cancelled)
  - `EtaBreakdown` / `EtaBreakdownSchema`: `total_minutes == prep_minutes + travel_minutes`
  - `User`, `Order`, `OrderResponse`: `updated_at >= created_at`
  - `DeliveryEstimate`, `DeliveryEstimateResponse`: `estimated_delivery_at == calculated_at + timedelta(minutes=eta.total_minutes)` (timezone-aware equality across offsets)
- **Additional Phase 02.2 hardening rules:**
  - `BeforeValidator(_reject_bool)` applied to `Latitude`, `Longitude`, `Rating`, `PriceBand`, `SpiceLevel`, `PrepMinutes`, `DurationMinutes`, and `Quantity` so `True`/`False` never coerce to `1`/`0`
  - `NonBlankStr` rejects empty or whitespace-only text without silently trimming on required human-readable fields and optional text fields when provided (while leaving restaurant `description` untouched as ordinary untrusted text)
  - `NonBlankSecret` preserves `SecretStr` and min/max length rules while rejecting whitespace-only passwords without trimming

## 5. Security Decisions

- `extra="forbid"` on source, domain, and request/response models to block mass-assignment and catch schema drift.
- Passwords accepted only on `UserRegisterRequest` and `UserLoginRequest` via `NonBlankSecret` (`SecretStr`, hidden in `repr()`). Both request schemas also enable `hide_input_in_errors=True` so Pydantic v2 never echoes raw password input inside `ValidationError`. Neither `User` nor `UserResponse` includes `password` or `password_hash`.
- Cart requests (`AddToCartRequest`, `UpdateCartItemRequest`, `RemoveCartItemRequest`) and `PlaceOrderRequest` exclude all monetary amounts and status fields.
- Restaurant `description` is treated strictly as ordinary untrusted string data; all 8 prompt-injection descriptions pass through unaltered (no sanitization in Phase 02.2).
- Mutable defaults avoided everywhere (`Field(default_factory=list)`).

## 6. Dataset Compatibility Results

Verified via [test_dataset_compatibility.py](../services/api/tests/test_dataset_compatibility.py) against `data/extracted/twiggy_genie_v1/`:
- **Restaurants:** `120 / 120` validate against both `RestaurantSource` and `Restaurant` (with all 8 prompt-injection descriptions preserved verbatim).
- **Dishes:** `3,000 / 3,000` validate against both `DishSource` and `Dish` (including all `430` dishes with `spice_level == 0`).
- No source archive, extracted file, or Phase 02.1 integrity manifest was modified.

## 7. Phase 02.2 Hardening Pass (6 Review Findings Fixed)

| Finding | Severity | Correction Applied | Regression Tests Added |
|---|---|---|---|
| 1. Unvalidated monetary totals | High | `Decimal` cross-field validators on `CartItem`, `CartItemResponse`, `Cart`, `CartResponse`, `OrderItem`, `OrderPreviewItemResponse`, `OrderItemResponse`, `Order`, `OrderPreviewResponse`, `OrderResponse` | `test_monetary_valid_empty_cart_and_multi_item_calculations`, `test_monetary_mismatched_cart_item_and_cart_subtotal_rejected`, `test_monetary_mismatched_order_item_subtotal_and_total_rejected` |
| 2. Boolean coercion into numerics | High | `_reject_bool` `BeforeValidator` on `Quantity`, `SpiceLevel`, `PriceBand`, `PrepMinutes`, `DurationMinutes`, `Rating`, `Latitude`, `Longitude` | `test_boolean_rejected_for_numeric_types` (`True` and `False`) |
| 3. `cancellation_reason` on non-cancelled orders | Medium | Enforced `cancellation_reason is not None` only when `status == CANCELLED` on `Order` and `OrderResponse` | `test_cancellation_reason_rejected_for_non_cancelled_orders`, `test_cancelled_order_with_or_without_reason_allowed` |
| 4. ETA vs. timestamp mismatch | Medium | Enforced exact timezone-aware equality `estimated_delivery_at == calculated_at + timedelta(minutes=eta.total_minutes)` on `DeliveryEstimate` and `DeliveryEstimateResponse` | `test_delivery_estimate_accepts_matching_cross_timezone_timestamp`, `test_delivery_estimate_rejects_mismatched_timestamp` |
| 5. Half-specified address coordinates | Medium | Enforced `(lat is None) == (lng is None)` on `Address` and `AddressSchema` | `test_address_coordinate_pair_all_four_cases` |
| 6. Whitespace-only text & passwords | Medium | Added `NonBlankStr` across required/non-null text fields and `NonBlankSecret` + `hide_input_in_errors=True` on `UserRegisterRequest` and `UserLoginRequest` | `test_restaurant_rejects_whitespace_only_required_fields`, `test_dish_and_address_and_request_reject_whitespace_only_text`, `test_password_rejects_whitespace_only_without_leaking` |

*Catch during regression testing:* `test_password_rejects_whitespace_only_without_leaking` initially caught Pydantic v2 echoing the raw whitespace password string in `ValidationError` `input_value`; enabling `hide_input_in_errors=True` on `UserRegisterRequest` and `UserLoginRequest` eliminated that leak completely.

## 8. Test Coverage & Quality Gate Results

| Check | Result |
|---|---|
| `services/api/.venv/Scripts/pytest.exe -v services/api/tests` | **`124 passed, 2 skipped in 3.28s`** (0 warnings) |
| — `test_dataset_compatibility.py` | 2 passed |
| — `test_dataset_extraction.py` | 27 passed, 2 skipped (Windows symlink policy) |
| — `test_health.py` | 6 passed |
| — `test_models.py` | 89 passed |
| `services/api/.venv/Scripts/ruff.exe check services/api/app services/api/tests` | `All checks passed!` |
| `services/api/.venv/Scripts/ruff.exe format --check services/api/app services/api/tests` | `19 files already formatted` |
| `services/api/.venv/Scripts/python.exe -m pip check` | `No broken requirements found.` |
| `services/api/.venv/Scripts/python.exe scripts/extract_dataset.py --verify-only` | `status=existing_extraction_verified \| files=6/6` |
| Live `GET http://127.0.0.1:8000/health` | `{"status":"ok","service":"twiggy-genie-api"}` |
| `git diff --check` | Clean (exit `0`) |
| `mypy` | Not installed / not configured in `services/api/pyproject.toml` |

## 9. Design Decisions, Known Limitations & Future Considerations

- **No new dependencies added:** Used `EmailAddress` validator instead of adding `email-validator` for `pydantic.EmailStr`.
- **`PriceBand` constrained to `1..3`:** Grounded in actual v1 dataset values; widen explicitly if future datasets add band `4`.
- **No evaluation schemas added:** Deferred `intents.json` schemas until the evaluation phase.
- **`mypy` not configured:** Not installed in Phase 01/02.1; no new dependency introduced.
- **Skipped symlink tests (from Phase 02.1):** `test_symlink_destination_escape_is_rejected` and `test_symlinked_parent_directory_is_rejected` remain skipped on this Windows host due to OS symlink policy.

### Deferred Future Considerations (Independent Review Findings 7–15)
- **Explicit preview ownership binding:** Consider binding `user_id` and `created_at` directly on `OrderPreviewResponse` / internal preview store so confirmation IDs cannot be redeemed across users.
- **Duplicate `dish_id` rows within cart/order items:** Enforce uniqueness per cart/order or add line-item IDs when customizable dish variants are introduced.
- **Email validation edge cases and normalization:** Reject leading/trailing hyphens in DNS labels and control chars in local part (or adopt `email-validator` during Phase 03 auth); define case-insensitive lookup/normalization.
- **Decimal wire-format conventions:** Consider consistent 2-decimal string serialization (e.g., `"0.00"` instead of `"0"`) and handling of trailing zeros (`10.100`) / scientific notation (`"1e2"`).
- **PATCH explicit-null semantics:** In Phase 03 route handlers for `UserProfileUpdateRequest`, enforce that `name`, `dietary_preference`, and `allergens` cannot be explicitly set to `null`.
- **Open-hours zero-length interpretation:** Clarify whether `00:00-00:00` represents 24-hour operation or an invalid window when implementing open-hours checks.
- **Duplicated domain/schema declarations:** Keep `domain/models.py` and `schemas/*.py` aligned as fields evolve.

## 10. Files Created

- `services/api/app/domain/__init__.py`
- `services/api/app/domain/enums.py`
- `services/api/app/domain/types.py`
- `services/api/app/domain/models.py`
- `services/api/app/schemas/__init__.py`
- `services/api/app/schemas/restaurant.py`
- `services/api/app/schemas/dish.py`
- `services/api/app/schemas/user.py`
- `services/api/app/schemas/cart.py`
- `services/api/app/schemas/order.py`
- `services/api/app/schemas/delivery.py`
- `services/api/tests/test_models.py`
- `services/api/tests/test_dataset_compatibility.py`
- `docs/PHASE_02_2_REPORT.md`

No existing files were modified in Phase 02.2.
