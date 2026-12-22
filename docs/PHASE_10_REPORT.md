# Twiggy Genie — Phase 10 Report

## Order Engine

- **Branch:** `main`
- **Scope:** Transactional internal order-creation service (`create_order_from_cart`), immutable dish/address snapshots, authenticated order retrieval (`GET /api/orders`, `GET /api/orders/{order_id}`), eligible cancellation (`POST /api/orders/{order_id}/cancel`), centralized order-state machine, and deterministic CLI/service order-status simulator (`scripts/simulate_orders.py`).
- **No database migration required:** Alembic head remains `0003_add_address_country (head)`. Existing `orders`, `order_items`, `deliveries`, `order_confirmations`, and `carts` tables and composite constraints satisfy Phase 10 directly.
- **Confirmation boundary preserved:** **No** public unrestricted `POST /api/orders` placement endpoint is exposed; `create_order_from_cart()` is an internal service interface ready for Phase 15 confirmation validation and Phase 16 MCP tools.

---

## 1. Files Created & Modified

### Created
- `services/api/app/services/order_service.py` — `EmptyCartError`, `OrderNotFoundError`, `OrderConflictError`, `OrderValidationError`, internal `create_order_from_cart()`, `list_user_orders()`, `get_user_order()`, `cancel_user_order()`.
- `services/api/app/services/order_simulator.py` — `SimulationStepResult`, `advance_order_once()`, `advance_all_active_orders()`.
- `services/api/app/api/routes/orders.py` — `GET /api/orders`, `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/cancel` (no public `POST /api/orders`).
- `scripts/simulate_orders.py` — local deterministic CLI wrapper (`--database-url`, `--order-id`, `--steps`).
- `services/api/tests/test_orders.py` — 5 focused test suites covering public boundary, snapshots/ETA/conversion, full rollback on failures, ownership/cancellation, and deterministic simulator progression/idempotency.
- `docs/PHASE_10_REPORT.md` — this report.

### Modified
- `services/api/app/repositories/order.py` — added `get_by_id_for_user_for_update()` and `get_by_id_for_update()` (both scoped via `with_for_update(of=OrderModel)` to avoid outer-join errors on PostgreSQL), `list_active_order_ids()`, `list_for_user_paginated()`, and `OrderModel.id.desc()` tie-breaking in `list_for_user()`.
- `services/api/app/services/order_lifecycle.py` — added `USER_CANCELLABLE_STATUSES = frozenset({"PLACED"})`, `TERMINAL_ORDER_STATUSES`, `NEXT_SIMULATED_STATUS`, and `ACTIVE_ORDER_STATUSES`.
- `services/api/app/schemas/order.py` — added `OrderAddressSnapshotResponse`, `OrderDishSnapshotResponse`, `OrderDeliverySnapshotResponse`, `OrderDetailApiResponse`, `OrderListApiResponse` (existing Phase 02.2 order schemas preserved unchanged).
- `services/api/app/schemas/__init__.py` — exported new order API schemas.
- `services/api/app/services/__init__.py` — exported order service, simulator, and lifecycle constants.
- `services/api/app/api/routes/__init__.py` — exported `orders_router`.
- `services/api/app/main.py` — registered `orders_router`.
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_order_create_cancel_simulator_and_concurrency`.

## 2. Order Creation Flow (Internal Service)

`create_order_from_cart()` executes inside a single atomic transaction:
1. Validates non-negative finite `Decimal` fee/tax parameters and timezone-aware timestamp.
2. Locks user row (`FOR UPDATE`) and active cart row (`FOR UPDATE OF carts`) on PostgreSQL.
3. Verifies active cart exists and contains ≥1 item (`EmptyCartError`).
4. Verifies `confirmation_id` exists, belongs to `user_id`, and targets `cart.id` (`OrderValidationError`).
5. Verifies restaurant exists and is operationally open (`RestaurantUnavailableError`).
6. Verifies delivery address belongs to `user_id` (`AddressNotFoundError`).
7. Re-reads authoritative persisted `DishModel` rows (`DishRepository.get_by_ids()`); verifies existence and single-restaurant membership (`CrossRestaurantDishError`).
8. Reuses Phase 08 `estimate_delivery()` (validates both coordinate pairs and computes straight-line Haversine ETA with `max(prep_minutes)`).
9. Builds immutable `OrderItemModel` snapshots from authoritative DB `dish.name` / `dish.price` (never stale cart prices or client totals) and immutable `orders.delivery_*` address snapshots.
10. Inserts `OrderModel`, `OrderItemModel[]`, and 1:1 `DeliveryModel` (`status="PLACED"`).
11. Transitions cart to `status="CONVERTED"` and bumps `cart.version`.
12. Commits atomically; rolls back everything on any error (`IntegrityError` → `OrderConflictError`).

## 3. State Machine, Cancellation & Simulator

- **Normal lifecycle:** `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (terminal).
- **User cancellation (`POST /api/orders/{order_id}/cancel`):** Allowed **strictly** from `PLACED` (`USER_CANCELLABLE_STATUSES = {"PLACED"}`). Locks the `orders` row (`FOR UPDATE OF orders`), rejects unowned/missing orders (`404`), rejects already-cancelled, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, and `DELIVERED` orders (`409`). Updates both `orders.status` and `deliveries.status` atomically via `ON UPDATE CASCADE` and records `cancelled_at` and optional `cancellation_reason`. No refund is claimed or implemented.
- **Deterministic simulator (`scripts/simulate_orders.py` / `order_simulator.py`):** Advances only persisted non-terminal orders one step at a time using `transition_order_status()`. Never creates fake orders, never represents real restaurant/courier acceptance, and is idempotent on `DELIVERED`/`CANCELLED` orders.

Local CLI usage:
```powershell
# Advance all active persisted orders by one step
services/api/.venv/Scripts/python.exe scripts/simulate_orders.py --database-url "<sqlalchemy-url>" --steps 1

# Advance one specific order by two steps
services/api/.venv/Scripts/python.exe scripts/simulate_orders.py --database-url "<sqlalchemy-url>" --order-id ORD-XXXXXXXXXXXX --steps 2
```

## 4. API Endpoints

All endpoints require `Authorization: Bearer <access_token>` (`401` otherwise):
- `GET /api/orders?page=1&page_size=20` → `200` (`OrderListApiResponse`, deterministic `created_at DESC, id DESC`, eager-loaded relations avoiding N+1).
- `GET /api/orders/{order_id}` → `200` (`OrderDetailApiResponse` with dish snapshots, address snapshot, and delivery tracking) or `404`.
- `POST /api/orders/{order_id}/cancel` → `200` (`OrderDetailApiResponse`, optional `{ "reason": "..." }`), `404` unowned/missing, `409` ineligible/already-cancelled/conflict.
- `POST /api/orders` → **intentionally not exposed** in Phase 10 (`404`/`405`).

## 5. Verification & Quality-Gate Results

- **Pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** **`264 passed, 11 skipped in 45.30s`**, **0 warnings**.
  - `test_orders.py`: **5 passed**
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
  - `test_postgres_integration.py`: **9 skipped** (`TEST_POSTGRES_URL` unset in this shell)
- **PostgreSQL compiled SQL check:** verified `FOR UPDATE OF orders` on both `get_by_id_for_user_for_update()` and `get_by_id_for_update()`.
- **Ruff (`services/api/` + `scripts/simulate_orders.py`):** `All checks passed!`, `72 files already formatted` + `1 file already formatted` (`lint=0 fmt=0 slint=0 sfmt=0`).
- **`pip check`:** `No broken requirements found.`
- **`alembic heads`:** `0003_add_address_country (head)` (unchanged).
- **`scripts/simulate_orders.py --help`:** exited `0`.
- **Live `GET http://127.0.0.1:8000/health`:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.

## 6. Known Limitations & Deferred Scope

- **Live PostgreSQL 16 integration tests skipped (9/9):** `TEST_POSTGRES_URL` is unset in this agent shell; run `pytest -v services/api/tests/test_postgres_integration.py` against PostgreSQL 16 to execute `test_postgres_order_create_cancel_simulator_and_concurrency`.
- **Explicit advancement simulator:** No background scheduler or timer-based auto-progression is included; advancement is invoked explicitly via service function or `scripts/simulate_orders.py`.
- **Deferred to later phases:** Order confirmation generation/token verification/consumption orchestration (Phase 15), public order placement via MCP tools (Phase 16), payment processing, refunds, and frontend order UI.
