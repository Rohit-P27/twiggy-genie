# Twiggy Genie — Phase 05 Report

## User Profile & Address Management

- **Branch:** `main`
- **Scope:** Authenticated user profile (`GET/PUT /api/profile`) and saved delivery address CRUD + atomic default selection (`POST/GET /api/addresses`, `GET/PUT/DELETE /api/addresses/{address_id}`, `PUT /api/addresses/{address_id}/default`), reusing Phase 03 ORM/constraints and Phase 04 JWT bearer authentication.
- **No Phase 06+ scope introduced:** No restaurant, menu, cart, order, checkout, delivery-tracking, MCP, agent, payment, notification, or frontend code added. No changes made to Phase 04 authentication logic.

---

## 1. Implemented Features

### Profile Management (`/api/profile`)
- Lazy idempotent initialization of one profile per authenticated user (`diet="veg"`, `allergens=[]`, `default_budget=None`, `default_address_id=None`) with savepoint + `IntegrityError` recovery for concurrent first-time initialization.
- Partial-update semantics on `PUT /api/profile` using `model_fields_set`: omitting a field preserves its existing value; explicitly setting `default_budget: null` or `default_address_id: null` clears it; explicitly setting `diet: null` or `allergens: null` returns `422`.
- Keeps `user_profiles.default_address_id` and `addresses.is_default` synchronized within the same transaction.

### Address Management (`/api/addresses`)
- Full authenticated CRUD: create (`201`), list current user's addresses (`200`, default first), get single (`200`), update with preserved omitted fields (`200`), delete (`204`), and atomic set-default (`200`).
- Strict per-user isolation: unowned or nonexistent `address_id` always returns `404 Not Found` (`"Address not found."`) without disclosing whether another user's address exists.
- Concurrent default-address changes serialized via PostgreSQL `SELECT ... FROM users WHERE id = :uid FOR UPDATE` row lock plus existing partial unique index `uq_addresses_user_default`. On uniqueness conflict, transactions roll back and return `409 Conflict`.
- Deleting the default address clears `user_profiles.default_address_id` cleanly inside the same transaction via `UserRepository.delete_address_for_user()`.

## 2. Exact Files Created & Modified

### Created
- `services/api/alembic/versions/0003_add_address_country.py`
- `services/api/app/schemas/profile.py`
- `services/api/app/services/profile_service.py`
- `services/api/app/api/routes/profile.py`
- `services/api/app/api/routes/addresses.py`
- `services/api/tests/test_profile_addresses.py`
- `docs/PHASE_05_REPORT.md` (this report)

### Modified
- `services/api/app/db/models/user.py` — added `AddressModel.country` (`VARCHAR(64)`, default `'India'`, `ck_addresses_country_nonblank`).
- `services/api/app/repositories/user.py` — added `country` param to `add_address()`, `lock_user_for_update()`, `get_or_create_profile()`, and `clear_default_address()`.
- `services/api/app/schemas/__init__.py` — exported new profile/address schemas.
- `services/api/app/services/__init__.py` — exported profile/address service functions and exceptions.
- `services/api/app/api/routes/__init__.py` — exported `profile_router` and `addresses_router`.
- `services/api/app/main.py` — registered `profile_router` and `addresses_router`; narrowly widened CORS `allow_methods` to `["GET", "POST", "PUT", "DELETE", "OPTIONS"]` (no wildcards, `allow_credentials=False`).
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_profile_addresses_and_concurrent_defaults`.
- `docs/DATABASE_ARCHITECTURE.md` & `docs/DATABASE_ERD.md` — documented `addresses.country` and migration `0003`.

## 3. API Endpoints & Shapes

### Profile
- `GET /api/profile` → `200 OK`
```json
{
  "user_id": "<uuid>",
  "diet": "veg",
  "allergens": ["dairy"],
  "default_budget": "450.50",
  "default_address_id": "<uuid>|null",
  "created_at": "2026-12-22T00:00:00Z",
  "updated_at": "2026-12-22T00:00:00Z"
}
```
- `PUT /api/profile` → `200 OK` (accepts any subset of `diet`, `allergens`, `default_budget`, `default_address_id`; `404` for unowned `default_address_id`; `422` for invalid values or `null` on `diet`/`allergens`; `409` on concurrent default conflict).

### Addresses
- `POST /api/addresses` → `201 Created` (`AddressResponse`)
  Request fields: `label`, `recipient_name`, `phone`, `line1`, optional `line2`/`landmark`, `city`, `state`, `country` (default `"India"`), `pincode`, optional paired `lat`/`lng`, `is_default` (default `false`).
- `GET /api/addresses` → `200 OK` (`list[AddressResponse]`, ordered default-first)
- `GET /api/addresses/{address_id}` → `200 OK` / `404 Not Found`
- `PUT /api/addresses/{address_id}` → `200 OK` / `404` / `422` / `409`
- `DELETE /api/addresses/{address_id}` → `204 No Content` / `404 Not Found`
- `PUT /api/addresses/{address_id}/default` → `200 OK` / `404` / `409`

All endpoints require `Authorization: Bearer <access_token>` via Phase 04's `get_current_user` dependency (`401` otherwise).

## 4. Database Schema & Migration Changes

- **New migration:** `services/api/alembic/versions/0003_add_address_country.py` (`revises 0002_integrity_hardening`).
  - Adds `addresses.country VARCHAR(64) NOT NULL DEFAULT 'India'`.
  - Adds `ck_addresses_country_nonblank CHECK (length(trim(country)) > 0)`.
  - Existing rows safely receive `'India'`. Symmetric `downgrade()` drops constraint and column.
- **`user_profiles.default_budget` DB constraint decision:** Retained existing `CHECK (default_budget IS NULL OR default_budget >= 0)` so upgrades of any existing DB holding `0.00` never fail; strict positive validation (`> 0`) is enforced at the Phase 05 API schema (`StrictPositiveMoney`).
- **Existing Phase 03 composite constraints preserved intact:** `uq_addresses_id_user`, `fk_user_profiles_default_address_user`, `uq_addresses_user_default`.

## 5. Ownership & Security Guarantees

- `user_id` is never accepted from request bodies or query parameters (`extra="forbid"` on all request schemas).
- Every profile and address query is scoped to `current_user.id` from the verified JWT `sub` claim.
- Unowned address access (read/update/delete/set-default/profile binding) returns generic `404 Not Found`.
- Database-level composite FK prevents cross-user `default_address_id` even outside the API.
- Partial unique index `uq_addresses_user_default` + PostgreSQL row lock prevent multiple defaults under concurrency.
- FastAPI's sanitized `RequestValidationError` handler (Phase 04) continues stripping raw request `input` values from `422` responses.

## 6. Validation Rules

- `diet`: `veg | jain | eggetarian | nonveg` (`DietaryPreference`).
- `allergens`: unique list drawn exclusively from `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish` (`Allergen`).
- `default_budget`: `StrictPositiveMoney` — `Decimal`, `> 0`, `max_digits=12`, `decimal_places=2`, rejects booleans (`True`/`False`), zero, negatives, `NaN`/`Inf`, and >2 decimal places (no silent rounding/truncation).
- `phone`: 10–15 digits, optional leading `+`, digits/spaces/hyphens only, no leading/trailing whitespace.
- `pincode`: 6-digit Indian PIN code matching `^[1-9]\d{5}$` (`IndianPincode`).
- `lat`/`lng`: must both be provided (and in valid bounds, non-boolean) or both omitted; merged coordinates are validated on `PUT /api/addresses/{address_id}`.
- Non-blank checks on all required human-readable fields (`label`, `recipient_name`, `line1`, `city`, `state`, `country`).

## 7. Verification & Quality-Gate Results

- **Pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** **`224 passed, 6 skipped in 240.74s`**, **0 warnings**.
  - `test_profile_addresses.py`: **32 passed**
  - `test_auth.py`: **25 passed**
  - `test_database.py`: **17 passed**
  - `test_dataset_compatibility.py`: **2 passed**
  - `test_dataset_extraction.py`: **27 passed, 2 skipped** (Windows symlink/junction privilege limitations)
  - `test_dataset_importer.py`: **2 passed**
  - `test_dataset_quality.py`: **24 passed**
  - `test_health.py`: **6 passed**
  - `test_models.py`: **89 passed**
  - `test_postgres_integration.py`: **4 skipped** (PostgreSQL test server not reachable / `TEST_POSTGRES_URL` unset)
- **Ruff (`services/api/`):** `All checks passed!`, `57 files already formatted` (line length 100).
- **`pip check`:** `No broken requirements found.`
- **Alembic heads:** `0003_add_address_country (head)`.
- **Alembic PostgreSQL 16 offline SQL (`0002 -> 0003` upgrade & downgrade):** both exited `0`.
- **Live `GET http://127.0.0.1:8000/health`:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.

## 8. PostgreSQL Integration Status

- Added `test_postgres_profile_addresses_and_concurrent_defaults` to `services/api/tests/test_postgres_integration.py`.
- **Skipped (4/4)** in this session because `TEST_POSTGRES_URL` was not set and TCP port `55432` was not listening (`False`).
- Migration `0003` PostgreSQL 16 DDL was verified offline via `alembic upgrade/downgrade --sql` (both exited `0`). Re-run `pytest -v -m postgres services/api/tests` once the PostgreSQL 16 test container is running and `TEST_POSTGRES_URL` is set.

## 9. Known Limitations

- Live PostgreSQL 16 execution of migration `0003` and the new PG integration test remains pending until `TEST_POSTGRES_URL` points to a running PostgreSQL 16 server.
- No upper monetary cap beyond `NUMERIC(12, 2)` is imposed on `default_budget` (consistent with existing Phase 02.2 domain types).
- `user_profiles.default_budget` DB CHECK remains `>= 0` for non-breaking upgrade compatibility while API schema enforces `> 0`.
- `PUT /api/profile` and `PUT /api/addresses/{address_id}` preserve omitted fields (partial-update semantics) as documented above.

## 10. Running Locally

```powershell
# Apply migrations (from services/api/)
.venv/Scripts/python.exe -m alembic -c alembic.ini upgrade head

# Start API server (from services/api/)
.venv/Scripts/uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000

# Run full test suite (from repo root)
services/api/.venv/Scripts/pytest.exe -v services/api/tests

# Run live PostgreSQL integration tests (when TEST_POSTGRES_URL is set)
services/api/.venv/Scripts/pytest.exe -v -m postgres services/api/tests
```
