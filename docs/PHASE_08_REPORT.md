# Twiggy Genie — Phase 08 Report

## Production-Grade Delivery Engine

- **Branch:** `main`
- **Scope:** Deterministic, read-only, database-backed Haversine distance and ETA estimation engine reusable by future Cart and Order services without HTTP dependencies.
- **No database migration required:** Alembic head remains `0003_add_address_country (head)`. Existing `DeliveryModel` and `order_lifecycle.py` remain unchanged and fully compatible.
- **No unnecessary HTTP endpoint or Phase 09+ scope introduced:** No cart, order placement/confirmation, MCP, agent, frontend tracking, courier simulation, or external routing APIs added.

---

## 1. Files Created & Modified

### Created
- `services/api/app/services/delivery_service.py` — `EARTH_RADIUS_KM`, domain exceptions, `validate_coordinates()`, `calculate_haversine_distance_km()`, `validate_delivery_speed_kmh()`, `calculate_travel_minutes()`, `calculate_prep_minutes()`, and `estimate_delivery()`.
- `services/api/tests/test_delivery_engine.py` — 15 focused tests covering distance, travel rounding, speed validation, max-vs-sum prep time, determinism, injected clock, ownership, missing/invalid coordinates, cross-restaurant dishes, and read-only DB guarantee.
- `docs/PHASE_08_REPORT.md` — this report.

### Modified
- `services/api/app/core/config.py` — added `delivery_avg_speed_kmh: float = Field(default=25.0, gt=0.0, le=120.0)` and finite-positive validation.
- `services/api/.env.example` — documented `DELIVERY_AVG_SPEED_KMH=25.0`.
- `services/api/app/repositories/catalog.py` — added `DishRepository.get_by_ids()`.
- `services/api/app/schemas/delivery.py` — added `DEFAULT_DELIVERY_ESTIMATE_NOTE` and `DetailedDeliveryEstimateResponse` (existing delivery schemas preserved unchanged).
- `services/api/app/schemas/__init__.py` — exported `DetailedDeliveryEstimateResponse`.
- `services/api/app/services/__init__.py` — exported delivery service functions, constant, and exceptions.
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_delivery_estimate_real_entities`.

## 2. Distance, Travel, Preparation & ETA Calculations

### A. Distance (`calculate_haversine_distance_km`)
- Uses the Haversine formula with IUGG mean Earth radius **`EARTH_RADIUS_KM = 6371.0088`** km.
- Straight-line geographic distance rounded to `0.001 km` (1 meter) via `Decimal` `ROUND_HALF_UP`.
- Identical coordinates return `Decimal("0.000")`.
- Clamps `a` to `[0.0, 1.0]` to avoid floating-point `asin` domain errors on antipodal points.
- **Limitation:** Straight-line (Haversine) distance only — actual road distance, traffic, weather, and courier availability are **not** modeled.

### B. Travel Time (`calculate_travel_minutes`)
- Uses configurable `DELIVERY_AVG_SPEED_KMH` (default **`25.0`** km/h; validated finite, `> 0`, `<= 120`, non-boolean).
- Returns `0` minutes when unrounded distance is exactly `0.0`.
- For any nonzero distance, computes `max(1, math.ceil((distance_km / speed_kmh) * 60))` using the **unrounded** straight-line distance so very short nonzero distances never collapse to `0` minutes.

### C. Preparation Time (`calculate_prep_minutes`)
- Uses actual persisted `dishes.prep_minutes` values from the database.
- Multi-dish orders use **`max(prep_minutes)`** (parallel kitchen preparation), never the sum.

### D. Total ETA (`estimate_delivery`)
- `total_eta_minutes = prep_minutes + travel_minutes` (no unexplained buffers or random delays).
- When `calculated_at` is supplied (must be timezone-aware), normalizes to UTC and computes `estimated_delivery_at = calculated_at + timedelta(minutes=total_eta_minutes)`.
- Response explicitly sets `is_estimate=True`, `distance_method="haversine_straight_line"`, and an explicit non-guarantee `estimate_note`.

### Worked Examples (Verified Against Engine)
| Route | Straight-Line Distance | Speed | Travel Time | Prep Time | Total ETA |
|---|---|---|---|---|---|
| Bengaluru MG Road `(12.9716, 77.5946)` → Indiranagar `(12.9784, 77.6408)` | `5.063 km` | `25.0 km/h` | `13 min` | `20 min` (`max(12, 20)`) | `33 min` |
| Identical coordinates | `0.000 km` | `25.0 km/h` | `0 min` | `12 min` | `12 min` |
| Mumbai `(19.0760, 72.8777)` → Delhi `(28.6139, 77.2090)` | `1148.096 km` | `25.0 km/h` | `2756 min` | — | — |

## 3. Validation, Ownership & Lifecycle Compatibility

- Enforces restaurant existence (`RestaurantNotFoundError`), address existence and user ownership when `user_id` is passed (`AddressNotFoundError` — avoids leaking existence), non-null/finite/in-bounds coordinates on both endpoints (`MissingCoordinatesError`, `InvalidCoordinatesError`), non-empty valid dish IDs (`InvalidDishSelectionError`), single-restaurant dish membership (`CrossRestaurantDishError`), and valid positive speed (`InvalidDeliverySpeedError`).
- Strictly read-only: creates **0** `deliveries` rows and never mutates orders.
- Preserves existing `DeliveryModel` and `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` / `CANCELLED` lifecycle in `order_lifecycle.py` untouched.

## 4. Verification & Quality-Gate Results

- **Pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** **`254 passed, 9 skipped in 119.11s`**, **0 warnings**.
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
  - `test_postgres_integration.py`: **7 skipped** (`TEST_POSTGRES_URL` unset in this shell)
- **Ruff (`services/api/`):** `All checks passed!`, `65 files already formatted` (`lint=0 fmt=0`).
- **`pip check`:** `No broken requirements found.`
- **Alembic heads:** `0003_add_address_country (head)` (unchanged).
- **Dataset integrity (`scripts/extract_dataset.py --verify-only`):** `OK: twiggy_genie_v1 | files=6/6 | archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`.
- **Dataset quality validation (`scripts/validate_dataset.py` to scratch output):** `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`.
- **Live `GET http://127.0.0.1:8000/health`:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.
- **`git diff --check`:** exited `0`.

## 5. Known Limitations

- **Live PostgreSQL 16 tests skipped (7/7):** `TEST_POSTGRES_URL` is unset in this shell; re-run `pytest -v -m postgres services/api/tests` when PostgreSQL 16 is configured.
- Straight-line Haversine distance only; road network routing, live traffic, weather, and courier dispatch/availability are not modeled.
- No HTTP endpoint is exposed in Phase 08; future Cart and Order services call `estimate_delivery()` directly.
