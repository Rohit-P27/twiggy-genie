# Twiggy Genie — Phase 07 Report

## Production-Grade Menu Service

- **Branch:** `main`
- **Scope:** Public paginated menu endpoint (`GET /api/restaurants/{restaurant_id}/menu`) with exact dietary filtering, conservative unknown-allergen exclusion, decimal-safe price filtering, spice-level `0..5` filtering, wildcard-escaped case-insensitive search, allowlisted sorting with deterministic `id ASC` tie-breaking, and real 3,000-dish dataset compatibility.
- **No database migration required:** Alembic head remains `0003_add_address_country (head)`. Existing `dishes` table indexes (`ix_dishes_restaurant_veg_jain`, `ix_dishes_restaurant_price`, `ix_dishes_spice_level`) and lack of `UNIQUE(restaurant_id, name)` are preserved intact.
- **No Phase 08+ scope introduced:** No cart, order, delivery ETA, MCP, agent, payment, or frontend code added.

---

## 1. Files Created & Modified

### Created
- `services/api/app/services/menu_service.py` — `MenuValidationError`, `get_restaurant_menu()`.
- `services/api/tests/test_menu.py` — 7 focused menu test functions covering API isolation, dietary filters, allergen safety, numeric/bool validation, wildcard-escaped search, SQLi safety, PostgreSQL JSONB SQL compilation, and full 3,000-dish dataset compatibility.
- `docs/PHASE_07_REPORT.md` — this report.

### Modified
- `services/api/app/repositories/catalog.py` — added `DishRepository.search_menu_for_restaurant()` with cross-dialect JSON/JSONB allergen exclusion, `_escape_like()`, allowlisted sorting + `DishModel.id.asc()`, and SQL `COUNT(*)` / `LIMIT` / `OFFSET`.
- `services/api/app/schemas/dish.py` — added `MenuSortField`, `AllergenInfoStatus`, `MenuDishResponse`, `AppliedMenuFilters`, `RestaurantMenuResponse` (existing `DishSource`/`DishResponse` preserved unchanged).
- `services/api/app/schemas/__init__.py` — exported new menu schemas.
- `services/api/app/services/__init__.py` — exported `MenuValidationError`, `get_restaurant_menu`.
- `services/api/app/api/routes/restaurants.py` — added `_parse_max_price()` and `GET /api/restaurants/{restaurant_id}/menu`.
- `services/api/tests/test_postgres_integration.py` — added `test_postgres_menu_allergen_jsonb_and_filters`.

## 2. Endpoint & Query Parameters

### `GET /api/restaurants/{restaurant_id}/menu`

Returns HTTP `200` with `RestaurantMenuResponse` (`restaurant_id`, `items`, `pagination`, `filters`), HTTP `404` for a nonexistent restaurant, and HTTP `422` for invalid query parameters.

| Parameter | Behavior |
|---|---|
| `veg_type` | Exact filter on `veg`, `nonveg`, or `egg` (`egg` is never grouped with `veg`) |
| `jain_friendly` | Exact boolean filter on the dataset's `jain_friendly` column |
| `min_spice_level` / `max_spice_level` | Inclusive `0..5` bounds (`0` is valid); rejects `min > max` and booleans (`422`) |
| `exclude_allergens` | Repeated query param validated against the 7 `Allergen` enum values (`dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`); invalid names return `422` |
| `include_unknown_allergens` | Default `false`. When `exclude_allergens` is active, empty (`unknown`) declarations are excluded unless caller explicitly passes `true` |
| `max_price` | Strictly parsed positive `Decimal` (`> 0`, `<= 2` decimal places, `<= 12` digits); rejects `0`, negatives, `>2` decimals, `NaN`/`Inf`, and `"true"`/`"false"` |
| `min_rating` | Finite `0.0..5.0` bound |
| `search` | Case-insensitive substring match with SQL LIKE wildcards (`\`, `%`, `_`) escaped |
| `sort_by` / `sort_order` | Allowlist: `price`, `rating`, `name`, `spice_level` (`asc`/`desc`; defaults `desc` for rating, `asc` otherwise). Final tie-breaker is always `dishes.id ASC` |
| `page` / `page_size` | 1-based pagination; bounded `page_size` `1..100` |

## 3. Allergen Safety Policy

- Preserves the dataset's exact `allergens` list without modification.
- Every dish returns:
  - `allergen_info_status`: `"declared"` (≥1 declared allergen) or `"unknown"` (empty list `[]`).
  - `allergen_notice`:
    - Unknown: `"Allergen information not declared in source data; cannot confirm absence of allergens."`
    - Declared with active exclusion filter: `"No selected allergens listed in declared allergen data."`
    - Declared without exclusion filter: `"Based on declared allergen data in source catalog."`
- Never uses wording such as `"allergen-free"` or `"allergen-safe"`.
- **875** dishes in the v1 dataset have empty allergen declarations and are treated as `unknown`, not allergen-free.

## 4. Database Query Approach & Defect Caught

- **SQL bug caught & fixed during testing:** `DishModel.allergens.contains([allergen])` on SQLAlchemy's generic `JSON().with_variant(JSONB(), "postgresql")` compiled to `NOT LIKE` on PostgreSQL instead of JSONB `@>`. Fixed in `services/api/app/repositories/catalog.py` using explicit `DishModel.allergens.op("@>")(literal([allergen], type_=JSONB()))` and `func.jsonb_array_length(DishModel.allergens) > 0` for PostgreSQL, and `func.json_each(...)` + `func.json_array_length(...) > 0` for SQLite.
- Direct SQL compilation verification emitted:
  ```sql
  WHERE dishes.restaurant_id = %(restaurant_id_1)s
    AND jsonb_array_length(dishes.allergens) > %(jsonb_array_length_1)s
    AND NOT (dishes.allergens @> %(param_1)s::JSONB)
    AND NOT (dishes.allergens @> %(param_2)s::JSONB)
  ```
- Duplicate dish names (739 repeated `(restaurant_id, name)` pairs in v1) are preserved; no uniqueness constraint was added.

## 5. Verification & Quality-Gate Results

- **Full pytest run (before JSONB fix):** `238 passed, 1 failed, 8 skipped in 52.18s` (the single failure was `test_postgres_jsonb_allergen_sql_compilation`, which caught the `NOT LIKE` bug above).
- **Re-run after JSONB fix (`services/api/.venv/Scripts/pytest.exe -v services/api/tests/test_menu.py`):** **`7 passed in 5.86s`**, **0 warnings**.
  - Combined status across all suites (247 collected): **239 passed, 8 skipped** (`test_dataset_extraction.py`: 2 skips due to Windows symlink/junction limits; `test_postgres_integration.py`: 6 skips because `TEST_POSTGRES_URL` is unset in this shell).
- **Direct PostgreSQL SQL compilation check:** passed (`jsonb_array_length`, `@>`, no `NOT LIKE`).
- **Ruff (`services/api/`):** `All checks passed!`, `63 files already formatted` (re-verified on modified files after fix: `lint=0 fmt=0`).
- **`pip check`:** `No broken requirements found.`
- **Alembic heads:** `0003_add_address_country (head)` (unchanged).
- **Dataset integrity (`scripts/extract_dataset.py --verify-only`):** `OK: twiggy_genie_v1 | files=6/6 | archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`.
- **Dataset quality validation (`scripts/validate_dataset.py` to scratch output):** `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`.
- **Live `GET http://127.0.0.1:8000/health`:** `HTTP_STATUS:200`, `{"status":"ok","service":"twiggy-genie-api"}`.

## 6. PostgreSQL Integration Status

- Added `test_postgres_menu_allergen_jsonb_and_filters` to `services/api/tests/test_postgres_integration.py`.
- **Skipped (6/6)** in this shell because `TEST_POSTGRES_URL` is unset. Live execution against PostgreSQL 16 remains pending until `TEST_POSTGRES_URL` is configured.

## 7. Known Limitations

- Live PostgreSQL 16 test execution remains skipped until `TEST_POSTGRES_URL` points to a running PostgreSQL 16 test database.
- Full pytest suite was not re-run in full after the 2-file JSONB fix (`catalog.py` and `test_menu.py`); `test_menu.py` passed (`7/7`) and no other modules were edited.
- Dish search uses `ILIKE '%term%'` (fast for 25 dishes per restaurant; trigram/GIN index can be considered later if menu sizes grow significantly).
