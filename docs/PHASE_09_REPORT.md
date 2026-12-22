# Twiggy Genie — Phase 09 Report

## Production-Grade Persistent Cart Engine

- **Branch:** `main`
- **Scope:** Authenticated persistent shopping cart API (`GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}`, `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`) with strict user ownership, single-restaurant enforcement, Decimal-safe pricing, cart versioning, PostgreSQL row-level locking, and Phase 08 Delivery Engine ETA integration.
- **No database migration required:** Alembic head remains `0003_add_address_country (head)`. Existing `carts` / `cart_items` schema, partial unique index `uq_carts_user_active`, `UNIQUE(cart_id, dish_id)`, and dual composite FKs enforce ownership and single-restaurant consistency without modification.
- **No Phase 10+ scope introduced:** No order placement, order confirmations, order lifecycle transitions, MCP tools, agent logic, payment processing, coupons/discounts, or frontend changes added.

---

## 1. Files Created & Modified

### Created
- `services/api/app/services/cart_service.py` — `DishNotFoundError`, `CartItemNotFoundError`, `RestaurantUnavailableError`, `CartConflictError`, `CartValidationError`, `get_cart()`, `add_cart_item()`, `update_cart_item()`, `remove_cart_item()`, `clear_cart()`.
- `services/api/app/api/routes/cart.py` — 5 authenticated `/api/cart` endpoints.
- `services/api/tests/test_cart.py` — 5 comprehensive tests covering full cart lifecycle, Decimal math, versioning/no-ops, restaurant isolation, closed-restaurant rejection, price refresh, cross-user isolation, rejected client fields, Delivery Engine integration, and concurrent same-dish adds.
- `docs/PHASE_09_REPORT.md` — this report.

### Modified
- `services/api/app/repositories/cart.py` — added `get_active_for_user_for_update()` (PostgreSQL `FOR UPDATE`), `clear_items()`, no-op quantity guard preserving `cart.version`, persisted-price refresh and `<= 100` cap on `add_or_increment_item()`.
- `services/api/app/schemas/cart.py` — added `CartAddItemApiRequest`, `CartUpdateQuantityApiRequest`, `CartRestaurantSummary`, `CartAddressSummary`, `CartDishItemResponse`, `CartDisplayStatus`, `CartDetailResponse` (existing Phase 02.2 cart schemas preserved unchanged).
- `services/api/app/schemas/__init__.py` — exported new cart API schemas.
- `services/api/app/services/__init__.py` — exported cart service functions and exceptions.
- `services/api/app/api/routes/__init__.py` — exported `cart_router`.
- `services/api/app/main.py` — registered `cart_router`; narrowly added `"PATCH"` to CORS `allow_methods` (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`; no wildcards; `allow_credentials=False`).
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_cart_concurrency_and_eta`.

## 2. API Endpoints & Behavior

All endpoints require `Authorization: Bearer <access_token>` (`get_current_user`, returning `401` when unauthenticated) and accept optional `?address_id=<uuid>` for delivery address resolution (falling back to the user's saved default address from `user_profiles.default_address_id`):

- **`GET /api/cart`** (`200`) — returns the active cart, or an explicit `status="EMPTY"`, `version=0`, `items=[]`, `subtotal="0.00"`, `delivery_estimate=null` response when no active cart exists (avoids fabricating a fake restaurant since `carts.restaurant_id` is `NOT NULL`).
- **`POST /api/cart/items`** (`200`) — `{ "dish_id": "D0001", "quantity": 2 }`. Verifies dish existence (`404`), operational restaurant availability (`restaurant.is_open`, else `409`), active cart restaurant match (`409` on cross-restaurant), and `quantity` `1..100` (rejects booleans/zero/negatives/extra fields with `422`). Increments existing row instead of duplicating; uses current persisted dish price.
- **`PATCH /api/cart/items/{dish_id}`** (`200`) — `{ "quantity": 3 }`. Updates quantity for owned active cart (`404` if missing, `409` if non-ACTIVE). No-op update with identical quantity leaves `version` unchanged.
- **`DELETE /api/cart/items/{dish_id}`** (`200`) — removes one dish (`404` if missing). Removing the last item preserves the `ACTIVE` cart and its `restaurant_id`.
- **`DELETE /api/cart`** (`200`) — clears all items while keeping the cart `ACTIVE` and preserving `restaurant_id`. Clearing an already-empty cart is a no-op (`version` unchanged).

## 3. Ownership, Restaurant Isolation & Decimal Pricing

- User identity comes strictly from the verified JWT `sub` claim; `user_id`, `restaurant_id`, and client-supplied prices are rejected by `extra="forbid"`.
- Cross-user cart access/mutation returns `404` / empty own cart without revealing another user's cart; selecting another user's `address_id` returns `404`.
- Single-restaurant enforcement is backed by both service checks (`CrossRestaurantCartError` -> `409`) and existing dual composite FKs (`cart_items(cart_id, restaurant_id) -> carts`, `cart_items(dish_id, restaurant_id) -> dishes`).
- All arithmetic uses `Decimal` (`NUMERIC(12, 2)`): `item_subtotal = unit_price * quantity`, `subtotal = sum(item_subtotal)`. No taxes, platform fees, discounts, or delivery fees are added.

## 4. Versioning, Concurrency & Delivery Integration

- Every successful mutation increments `cart.version` exactly once (`1 -> 2` when first item is added to a newly created cart; unchanged on failed requests or no-op updates/clears).
- On PostgreSQL, mutations acquire `SELECT ... FROM users WHERE id = :uid FOR UPDATE` and `SELECT ... FROM carts ... FOR UPDATE` inside a single transaction; `IntegrityError` conflicts roll back cleanly and return `409 Conflict`.
- Delivery estimates call Phase 08's `estimate_delivery()` using persisted restaurant coordinates, resolved owned address coordinates, and cart dish IDs (`max(prep_minutes)`). Missing/invalid address coordinates return `delivery_estimate=null` plus an explicit `delivery_estimate_unavailable_reason` (never a fake `0`-min estimate). Empty carts never produce an estimate. Zero `DeliveryModel` rows are created.

## 5. Verification & Quality-Gate Results

- **Pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** **`259 passed, 10 skipped in 43.49s`**, **0 warnings**.
  - `test_cart.py`: **5 passed**
  - `test_delivery_engine.py`: **15 passed**
  - `test_menu.py`: **7 passed**
  - `test_restaurants.py`: **8 passed**
  - `test_profile_addresses.py`: **32 passed**
  - `test_auth.py`: **25 passed**
  - `test_database.py`: **17 passed**
  - `test_dataset_compatibility.py`: **2 passed**
  - `test_dataset_extraction.py`: **27 passed, 2 skipped** (Windows symlink/junction privilege limits)
  - `test_dataset_importer.py`: **2 passed**
  - `test_dataset_quality.py`: **24 passed**
  - `test_health.py`: **6 passed**
  - `test_models.py`: **89 passed**
  - `test_postgres_integration.py`: **8 skipped** (`TEST_POSTGRES_URL` unset in this shell)
- **Ruff (`services/api/`):** `All checks passed!`, `68 files already formatted` (`lint=0 fmt=0`).
- **`pip check`:** `No broken requirements found.`
- **Alembic heads:** `0003_add_address_country (head)` (unchanged).
- **Dataset integrity (`scripts/extract_dataset.py --verify-only`):** `OK: twiggy_genie_v1 | files=6/6 | archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`.
- **Dataset quality validation (`scripts/validate_dataset.py` to scratch output):** `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`.
- **Live `GET http://127.0.0.1:8000/health`:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.

## 6. Known Limitations

- **Live PostgreSQL 16 tests skipped (8/8):** `TEST_POSTGRES_URL` is unset in this shell, so PostgreSQL row-level locking (`FOR UPDATE`) in `test_postgres_cart_concurrency_and_eta` has not yet been executed against a live PostgreSQL 16 server.
- Delivery address selection is resolved per request (`?address_id=` or saved default address) rather than persisted on a `carts.delivery_address_id` column (no schema migration added in Phase 09).
- Clearing an empty active cart preserves `carts.restaurant_id`; switching restaurants after clearing is deferred until a dedicated restaurant-switch/checkout policy is introduced in Phase 10.
