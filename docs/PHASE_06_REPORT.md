# Twiggy Genie — Phase 06 Report

## Production-Quality Restaurant Discovery Service

- **Branch:** `main`
- **Scope:** Public restaurant discovery API (`GET /api/restaurants`, `GET /api/restaurants/cities`, `GET /api/restaurants/cuisines`, `GET /api/restaurants/{restaurant_id}`), parameterized SQLAlchemy search/filter/sort/pagination, deterministic `Asia/Kolkata` opening-hours engine handling normal and overnight schedules, and comprehensive tests.
- **No database migration required:** Existing `restaurants` table (`0003_add_address_country (head)`) already contains all columns, constraints (`price_band 1..3`, `rating 0..5`), and indexes (`ix_restaurants_city_cuisine_is_open`, `ix_restaurants_city_is_open`).
- **No Phase 07+ scope introduced:** No dish/menu endpoints, dietary/allergen dish filtering, cart, order, delivery ETA, MCP, agent, payment, or frontend code added.

---

## 1. Implemented Capabilities

- **Composable discovery filters:** `city`, `cuisine` (case-insensitive exact match), `search` (case-insensitive substring match with SQL LIKE wildcard escaping for `\`, `%`, `_`), `min_rating` (`0..5`, finite check), `max_price_band` (`1..3`), `operational_only`, and `open_now`.
- **Deterministic sorting & pagination:** `sort_by` allowlist (`rating`, `name`, `price_band`) with `sort_order` (`asc`/`desc`; defaults to `desc` for rating, `asc` for name/price_band) and secondary tie-breaker `id ASC`. Bounded `page_size` (`1..100`) with real SQL `COUNT(*)`, `LIMIT`, and `OFFSET` returning `page`, `page_size`, `total`, `total_pages`, `has_next`, and `has_previous`.
- **Opening-hours engine (`Asia/Kolkata`):** Parses `HH:MM-HH:MM` safely with half-open `[start, end)` semantics for both normal (`10:00-23:00`) and overnight (`18:00-02:00`) windows. Zero-length or malformed schedules return `schedule_valid=False`, `is_within_hours=None`, and `is_available_now=False` without crashing discovery.
- **Availability distinction:**
  - `is_open`: operational availability flag preserved from the dataset (`111` true / `9` false in v1).
  - `is_within_hours`: schedule-based opening status evaluated in `Asia/Kolkata` (`None` if malformed).
  - `is_available_now`: `True` only when **both** `is_open` and `is_within_hours` are `True`.
- **DB-backed `open_now` filtering:** Queries distinct `open_hours` strings (only `2` distinct values in v1), evaluates them with the single-source-of-truth opening-hours engine, and passes the matching strings as a parameterized SQL `IN` clause alongside `is_open IS TRUE` — zero full-table Python loads and identical behavior on PostgreSQL 16 and SQLite.
- **Prompt-injection safety:** All restaurant descriptions (including the 8 known prompt-injection records such as `R007`) are stored and returned verbatim as untrusted external data and never influence filtering, authorization, pricing, or availability.

## 2. Exact Files Created & Modified

### Created
- `services/api/app/services/opening_hours.py`
- `services/api/app/services/restaurant_service.py`
- `services/api/app/api/routes/restaurants.py`
- `services/api/tests/test_restaurants.py`
- `docs/PHASE_06_REPORT.md` (this report)

### Modified
- `services/api/app/repositories/catalog.py` — added `_escape_like()`, `list_distinct_cities()`, `list_distinct_cuisines()`, `list_distinct_open_hours()`, and `search_restaurants()`.
- `services/api/app/schemas/restaurant.py` — added `RestaurantSortField`, `SortOrder`, `RestaurantDiscoveryItem`, `RestaurantDetailResponse`, `PaginationMeta`, `AppliedRestaurantFilters`, `RestaurantListResponse` (existing `RestaurantSource`/`RestaurantSummary`/`RestaurantResponse` unchanged).
- `services/api/app/schemas/__init__.py` — exported new discovery schemas.
- `services/api/app/services/__init__.py` — exported opening-hours and restaurant service symbols.
- `services/api/app/api/dependencies.py` — added injectable `get_current_time()` UTC clock dependency.
- `services/api/app/api/__init__.py` — exported `get_current_time`.
- `services/api/app/api/routes/__init__.py` — exported `restaurants_router`.
- `services/api/app/main.py` — registered `restaurants_router`.
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_restaurant_discovery_and_ilike`.

## 3. API Endpoints & Judge-Demo Examples

All restaurant discovery endpoints are publicly readable (no authentication required):

- `GET /api/restaurants` — search, filter, sort, paginate restaurants.
- `GET /api/restaurants/cities` — distinct sorted cities from DB (`["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]` for v1).
- `GET /api/restaurants/cuisines` — distinct sorted cuisines from DB (`["Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food"]` for v1).
- `GET /api/restaurants/{restaurant_id}` — full restaurant detail with availability breakdown (`404` if missing).

Example requests:

```bash
# Composable filter example
curl "http://127.0.0.1:8000/api/restaurants?city=Pune&cuisine=South%20Indian&min_rating=4.0&max_price_band=2&open_now=true"

# Case-insensitive name search with deterministic pagination
curl "http://127.0.0.1:8000/api/restaurants?search=spice&sort_by=rating&sort_order=desc&page=1&page_size=10"

# Supported cities and cuisines derived from DB
curl "http://127.0.0.1:8000/api/restaurants/cities"
curl "http://127.0.0.1:8000/api/restaurants/cuisines"

# Single restaurant detail (includes is_open, is_within_hours, is_available_now, evaluated_at)
curl "http://127.0.0.1:8000/api/restaurants/R001"
```

## 4. Database Queries, Indexes & Dataset Compatibility

- **Queries:** SQLAlchemy 2.x parameterized expressions only; `COUNT(*)` subquery + `LIMIT`/`OFFSET` inside DB; no N+1 queries.
- **Indexes reused:** `ix_restaurants_city_cuisine_is_open` and `ix_restaurants_city_is_open`. No new migration needed.
- **Dataset verified:** All `120` restaurants import cleanly and idempotently via `RestaurantRepository.upsert_many()` (`120` inserted on first run; `0` inserted, `0` updated, `120` unchanged on re-run); `6` cities, `8` cuisines, `price_band` `1..3`, `111` operationally open / `9` disabled, `R007` prompt-injection description preserved verbatim.

## 5. Verification & Quality-Gate Results

- **Pytest (`services/api/.venv/Scripts/pytest.exe -v services/api/tests`):** **`232 passed, 7 skipped in 115.89s`**, **0 warnings**.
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
  - `test_postgres_integration.py`: **5 skipped** (`TEST_POSTGRES_URL` unset in this shell)
- **Ruff (`services/api/`):** `All checks passed!`, `61 files already formatted` (line length 100).
- **`pip check`:** `No broken requirements found.`
- **Alembic heads:** `0003_add_address_country (head)`.
- **Dataset integrity (`scripts/extract_dataset.py --verify-only`):** `OK: twiggy_genie_v1 | files=6/6 | archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`.
- **Live `GET http://127.0.0.1:8000/health`:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.

## 6. PostgreSQL Integration Status

- Added `test_postgres_restaurant_discovery_and_ilike` to `services/api/tests/test_postgres_integration.py` covering PostgreSQL `ILIKE` with literal `%` escaping, `DISTINCT` city/cuisine endpoints, and `open_now` SQL `IN` filtering.
- **Skipped (5/5)** in this session because `TEST_POSTGRES_URL` is unset. Re-run `pytest -v -m postgres services/api/tests` when PostgreSQL 16 is running with `TEST_POSTGRES_URL` configured.

## 7. Known Limitations

- Live PostgreSQL 16 execution of `test_postgres_integration.py` remains pending until `TEST_POSTGRES_URL` is configured.
- Name search uses `ILIKE '%term%'` (sequential scan on 120 rows is instantaneous; full-text/trigram GIN index would be appropriate if catalog grows to tens of thousands of rows).
- Zero-length schedules (e.g., `10:00-10:00`) are conservatively treated as malformed (`schedule_valid=False`, `is_available_now=False`) rather than assumed 24/7.

## 8. Running Locally

```powershell
# Import dataset (from repo root, after running migrations)
services/api/.venv/Scripts/python.exe scripts/import_dataset.py --database-url "<sqlalchemy-url>"

# Start API server (from services/api/)
.venv/Scripts/uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000

# Run full test suite (from repo root)
services/api/.venv/Scripts/pytest.exe -v services/api/tests
```
