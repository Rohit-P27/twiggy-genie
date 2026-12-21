# Twiggy Genie — Phase 03 Report

## Database Architecture & Implementation

- **Branch:** `main`
- **Starting checkpoint:** `8f53db2` (Phase 02.5 Final Audit)
- **Verified commit (pre-doc update):** `1a30b5b` (one local commit ahead of `origin/main`)
- **Scope:** PostgreSQL 16-compatible persistence layer, typed SQLAlchemy 2.x ORM, Alembic migrations, modular repositories, transactional dataset importer, tests, and documentation.

---

## 1. Summary

Phase 03 establishes the complete database foundation for Twiggy Genie without adding auth APIs, commerce endpoints, MCP tools, agent logic, or frontend changes. All existing Phase 01 and Phase 02 checks remain intact.

## 2. Dependencies Added

Pinned in `services/api/pyproject.toml` and installed in `services/api/.venv`:

- `sqlalchemy==2.0.59`
- `alembic==1.20.1`
- `psycopg[binary]==3.3.10`

Supporting transitive installs: `Mako-1.4.3`, `MarkupSafe-3.0.4`, `greenlet-3.5.6`, `psycopg-3.3.10`, `tzdata-2026.6`.  
Added pytest marker `postgres` for live PostgreSQL integration tests.

## 3. Deliverables Implemented

### Core Database & Config
- `services/api/app/core/config.py`: optional `database_url`, pool settings (`db_pool_size`, `db_max_overflow`, `db_pool_timeout`, `db_pool_recycle`, `db_echo`).
- `services/api/app/main.py`: FastAPI `lifespan` disposing cached DB engine on shutdown.
- `services/api/app/db/base.py`: `NAMING_CONVENTION`, `Base`, `TimestampMixin`, `utc_now()`.
- `services/api/app/db/types.py`: `JsonStringList` (`JSONB` on PostgreSQL / `JSON` on SQLite), `MoneyNumeric` (`NUMERIC(12, 2)`).
- `services/api/app/db/session.py`: `DatabaseConfigurationError`, `create_db_engine`, `create_session_factory`, `get_engine`, `get_session_factory`, `dispose_default_engine`, `get_db_session`.
- `.env.example` and `services/api/.env.example`: placeholder database and `TEST_POSTGRES_URL` variables only (no secrets).

### ORM Models (11 Tables)
- `app/db/models/user.py`: `UserModel` (`users`), `AddressModel` (`addresses`), `UserProfileModel` (`user_profiles`).
- `app/db/models/catalog.py`: `RestaurantModel` (`restaurants`), `DishModel` (`dishes`).
- `app/db/models/cart.py`: `CartModel` (`carts`), `CartItemModel` (`cart_items`).
- `app/db/models/order.py`: `OrderConfirmationModel` (`order_confirmations`), `OrderModel` (`orders`), `OrderItemModel` (`order_items`), `DeliveryModel` (`deliveries`).
- `app/db/models/__init__.py`: registers all 11 models on `Base.metadata`.

### Repositories
- `app/repositories/user.py`: `UserRepository` (normalized email lookup, profile upsert, user-scoped addresses, safe default swap).
- `app/repositories/catalog.py`: `UpsertCounts`, `RestaurantRepository`, `DishRepository`.
- `app/repositories/cart.py`: `CrossRestaurantCartError`, `CartRepository` (single active cart, repeated-dish increment, optimistic `version` bump).
- `app/repositories/order.py`: `OrderConfirmationRepository` (`consume_atomically` conditional `UPDATE`), `OrderRepository`, `DeliveryRepository`.

### Alembic Migrations
- `services/api/alembic.ini` (`path_separator = os`, eliminating all Alembic deprecation warnings).
- `services/api/alembic/env.py` (offline + online, `render_as_batch=is_sqlite`, `-x url=...` override support).
- `services/api/alembic/script.py.mako`.
- `services/api/alembic/versions/0001_initial_schema.py` (all 11 tables, constraints, indexes, full `upgrade()` and `downgrade()`).

### Dataset Importer
- `scripts/import_dataset.py`: validates records with Phase 02.2 `RestaurantSource` / `DishSource`, checks orphan dish references before writes, imports restaurants before dishes inside one transaction, supports `--dry-run`, `--dataset-dir`, `--database-url`, preserves all descriptions verbatim, reports `inserted / updated / unchanged` counts.

### Documentation
- `docs/DATABASE_ARCHITECTURE.md`
- `docs/DATABASE_ERD.md`
- `docs/PHASE_03_REPORT.md` (this file)
- `services/api/README.md`
- `scripts/README.md` (updated with `import_dataset.py` and `validate_dataset.py`)

## 4. Security & Data-Integrity Decisions

1. **Order confirmations:** Store only unique SHA-256 `token_hash` (never plaintext tokens), bound to `user_id`, `cart_id`, `cart_version`, snapshot totals, and expiration. `consume_atomically()` prevents double-use, expired replay, wrong-user, wrong-hash, and stale-cart-version placement.
2. **User-scoped queries:** Cart, address, confirmation, and order repositories enforce explicit `user_id` scoping.
3. **Historical snapshots:** `orders` snapshots flattened delivery address columns; `order_items` snapshots `dish_name`, `unit_price`, and `item_subtotal` with `dish_id ON DELETE SET NULL`.
4. **Prompt-injection isolation:** All 8 prompt-injection restaurant descriptions (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) are stored verbatim as untrusted external text.
5. **Exact v1 dataset parity:** `price_band 1..3`, `spice_level 0..5` (430 zeros), no `UNIQUE(restaurant_id, name)` on `dishes` (739 repeated names), empty `allergens` documented as undeclared (not allergen-free), `intents.json` excluded from production commerce tables.
6. **Monetary precision:** `NUMERIC(12, 2)` / `Decimal` everywhere with DB CHECK constraints for subtotal and total arithmetic.

## 5. Issues Found & Fixed During Phase 03

1. Fixed `_active_engines` tracking bug and removed deprecated `future=True` in `app/db/session.py`.
2. Removed redundant `ix_deliveries_order_id` unique index (already enforced by `uq_deliveries_order_id`) from `app/db/models/order.py` and `0001_initial_schema.py`.
3. Added `path_separator = os` in `services/api/alembic.ini`, reducing pytest warnings from 12 to **0**.
4. Fixed Ruff lint/formatting errors (import sorting, line wraps on SQL CHECK strings and repository signatures).

## 6. Verification Results (Pre-PostgreSQL Baseline)

- **Backend pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** `167 passed, 4 skipped in 9.63s` (0 warnings).
  - `test_database.py`: 17 passed (includes cross-user composite FK tests, cross-restaurant cart item DB tests, concurrent confirmation race test, order/delivery lifecycle sync & transition tests, snapshot/deletion retention tests, and `0001 -> 0002` backfill migration test)
  - `test_dataset_importer.py`: 2 passed
  - `test_dataset_compatibility.py`: 2 passed
  - `test_dataset_quality.py`: 24 passed
  - `test_dataset_extraction.py`: 27 passed, 2 skipped (Windows symlink privilege limitation)
  - `test_health.py`: 6 passed
  - `test_models.py`: 89 passed
  - `test_postgres_integration.py`: 2 skipped (prior to live PostgreSQL setup; `TEST_POSTGRES_URL` was unset — subsequently verified in Section 6B)
- **Ruff check & format:** `All checks passed!`; all files formatted cleanly (line length 100).
- **Alembic PostgreSQL 16 offline SQL:** full `upgrade head --sql` (`0001` + `0002`) and `downgrade head:base --sql` both exited `0`, emitting all 11 tables, `JSONB`, `NUMERIC(12, 2)`, `TIMESTAMP WITH TIME ZONE`, `UUID`, partial unique indexes (`WHERE is_default = true`, `WHERE status = 'ACTIVE'`), composite FKs (including `ON DELETE SET NULL (default_address_id)` and `ON UPDATE CASCADE`), and no redundant `ix_deliveries_order_id`.

## 6A. Phase 03 Database Integrity Review Additions

- Added migration `services/api/alembic/versions/0002_integrity_hardening.py`:
  - `uq_addresses_id_user` + `fk_user_profiles_default_address_user` (PG16 `ON DELETE SET NULL (default_address_id)`, SQLite `NO ACTION`).
  - `uq_carts_id_user` + `fk_order_confirmations_cart_user` (`ON DELETE RESTRICT`).
  - `uq_order_confirmations_id_user` + `fk_orders_confirmation_user` (`ON DELETE RESTRICT`).
  - `cart_items.restaurant_id` (backfilled, `NOT NULL`) + `uq_dishes_id_restaurant` + `uq_carts_id_restaurant` + `fk_cart_items_cart_restaurant` (`CASCADE`) + `fk_cart_items_dish_restaurant` (`RESTRICT`).
  - `uq_orders_id_status` + `fk_deliveries_order_status` (`ON DELETE CASCADE ON UPDATE CASCADE`).
- Added `services/api/app/repositories/exceptions.py` (`OwnershipIntegrityError`, `CartNotActiveError`, `InvalidOrderTransitionError`) and hardened write checks in `UserRepository`, `CartRepository`, `OrderConfirmationRepository`, `OrderRepository`, and `DeliveryRepository`.
- Added `services/api/app/services/order_lifecycle.py` (`ALLOWED_ORDER_TRANSITIONS`, `transition_order_status()`).
- Added `UserRepository.delete_address_for_user()` for safe cross-dialect default address deletion.

## 6B. Live PostgreSQL 16.16 Verification & Final Quality Gates

### Verified Environment
- **PostgreSQL Docker image:** PostgreSQL 16
- **Actual server version:** PostgreSQL 16.16
- **Test database:** `twiggy_test`
- **Host port:** `55432`
- **Python + Psycopg connectivity:** successful

### Final Quality-Gate Results
- **`pytest -v tests/test_postgres_integration.py`:** **2 passed.**
  - Verified live PostgreSQL 16.16 Alembic migration upgrade/downgrade roundtrip (`0001_initial_schema` and `0002_integrity_hardening`).
  - Verified composite foreign keys, column-scoped `ON DELETE SET NULL (default_address_id)`, `ON UPDATE CASCADE` order-to-delivery status synchronization, and multi-connection concurrent confirmation consumption.
- **`pytest -v tests`:** **169 passed, 2 skipped** (`171` collected).
  - Both PostgreSQL integration tests ran and passed.
  - The 2 skipped tests are Windows symlink/junction-related limitations (not passed).
- **`ruff check app tests ..\..\scripts`:** `All checks passed.`
- **`ruff format --check app tests ..\..\scripts`:** `44 files already formatted.`
- **`pip check`:** `No broken requirements found.`
- **Git state (before this documentation update):** branch `main`, HEAD `1a30b5b`, working tree clean, one local commit ahead of `origin/main`.

## 7. Known Limitations

- **Verified against live PostgreSQL 16.16:** Alembic migrations (`0001` and `0002`), composite foreign keys, `ON DELETE SET NULL`, `ON UPDATE CASCADE`, and concurrent confirmation consumption have been executed and verified against a live PostgreSQL 16.16 instance (`twiggy_test` on host port `55432`).
- **Windows symlink/junction test skips:** 2 tests in `test_dataset_extraction.py` remain skipped due to Windows symlink/junction privilege limitations; they are not counted as passing.
- **No Phase 04+ functionality:** Auth, JWT, REST catalog/cart/order routes, MCP tools, LLM agent logic, and frontend updates are intentionally deferred.
