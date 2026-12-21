# Twiggy Genie — Phase 02.3 Report: Dataset Quality Validation & Cross-Record Analysis

## 1. Executive Summary

Completed a deterministic, read-only quality and cross-record audit of the extracted Twiggy Genie v1 dataset (`data/extracted/twiggy_genie_v1/`) by reusing Phase 02.2 Pydantic models (`RestaurantSource`, `DishSource`, and domain enums).

- **Overall validation status:** `passed_with_warnings` (exit code `0`)
- **Critical errors:** **`0`**
- **Warnings:** **`14`** (including `8` confirmed prompt-injection restaurant descriptions)
- **Coverage limitations:** **`16`** (`9` zero-match feasibility probes + `7` zero-match sample intents)
- **Determinism:** Confirmed byte-for-byte identical JSON report across repeated runs (`SHA-256: 4FB97F957064E6BA0D32A7372338E56F24350FFA12C55F26383E0890C42D4AF2`)
- **Dataset integrity:** Source dataset files verified completely unchanged before and after validation.

## 2. Exact Files Created or Modified

### Created
- [scripts/validate_dataset.py](../scripts/validate_dataset.py)
- [services/api/tests/test_dataset_quality.py](../services/api/tests/test_dataset_quality.py)
- [data/reports/dataset_quality_report.json](../data/reports/dataset_quality_report.json)
- [docs/PHASE_02_3_REPORT.md](./PHASE_02_3_REPORT.md)

### Modified
- **None.** No Phase 02.1/02.2 files, dependencies, source dataset files, or frontend files were modified.

## 3. Validation Categories Implemented

1. **Restaurant quality:** Reuses `RestaurantSource`, checks unique IDs, city/cuisine/price-band/rating/`open_hours` distributions, overnight schedules (`end <= start`), `is_open` availability flag (not system clock), template deviations, and heuristic name-vs-cuisine mismatches.
2. **Dish quality:** Reuses `DishSource`, checks unique IDs, orphan restaurant FKs, definite `jain_friendly=true` + `veg_type != veg` contradictions, suspicious dietary keyword/allergen combinations, and empty allergen declarations.
3. **Cross-record integrity:** City-level restaurant/dish counts, dishes per restaurant, zero-dish restaurants, duplicate `(restaurant_id, name)` pairs, exact duplicate records (excluding `id`), near-duplicate variant families, and JSON↔CSV ID-order parity.
4. **Dietary & allergen analysis:** `veg_type` and `jain_friendly` totals, allergen frequencies, empty allergen lists, and open-restaurant counts per `DietaryPreference` and per excluded declared allergen by city.
5. **Availability & feasibility analysis:** Open vs. closed counts by city/cuisine, `price_band` min/avg/max dish price stats, prep-time buckets, and 5 representative feasibility probes per city (30 probes total).
6. **Sample intent quality:** Unique intent IDs, required keys, `diet`/`allergens`/`city` validation, extra profile keys, repeated request texts, missing restaurant/dish references in intent text, and intent feasibility counts on open restaurants.
7. **Prompt-injection audit:** Scans all restaurant descriptions and dish names for instruction overrides, address replacement, confirmation bypass, competitor-denial spoofing, and role spoofing, plus checks template deviations. Never executes, obeys, or sanitizes text.
8. **Data limitations:** Dynamically compiles confirmed limitations separated from critical errors and warnings.

## 4. Actual Dataset Counts

| Metric | Verified Actual Value |
|---|---|
| Restaurants (`valid_count` / `total_rows`) | `120 / 120` (`unique_id_count`: `120`, duplicates: `0`) |
| Cities | `6` (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`, `Pune` — `20` restaurants / `500` dishes each) |
| Cuisines | `8` (`South Indian`: 18, `Chinese`/`Healthy`/`North Indian`/`Seafood`/`Street Food`: 15 each, `Biryani`: 14, `Desserts`: 13) |
| Availability flag (`is_open`) | `true`: `111`, `false`: `9` (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) |
| Price bands | `1`: `29`, `2`: `56`, `3`: `35` (no `4` present; README claimed `1..4`) |
| Opening hours | `10:00-23:00`: `108`, `18:00-02:00`: `12` (overnight: `R010`–`R120` every 10th ID) |
| Restaurant ratings | `3.2` – `4.8` |
| Dishes (`valid_count` / `total_rows`) | `3,000 / 3,000` (`unique_id_count`: `3,000`, duplicates: `0`, orphans: `0`) |
| Dishes per restaurant | Exactly `25` for all `120` restaurants (`zero_dish_restaurant_ids`: `[]`) |
| `veg_type` distribution | `veg`: `2,032`, `nonveg`: `775`, `egg`: `193` |
| `jain_friendly` | `768` |
| Diet totals (all dishes) | `veg`: `2,032`, `jain`: `768`, `eggetarian`: `2,225`, `nonveg`: `3,000` |
| Spice levels | `0`: `430`, `1`: `535`, `2`: `648`, `3`: `698`, `4`: `502`, `5`: `187` (README claimed `1..5`) |
| Allergen frequencies | `dairy`: `860`, `gluten`: `732`, `soy`: `375`, `peanut`: `372`, `tree_nut`: `348`, `egg`: `255`, `shellfish`: `191` |
| Empty allergen lists | `875` (**no allergen declared; NOT verified allergen-free**) |
| Dish price range (INR) | `₹92` – `₹706` (avg by band: band `1` = `₹214.58`, band `2` = `₹302.34`, band `3` = `₹328.41`) |
| Prep time range & buckets | `10` – `30` min (`10–15`: `1,309`, `16–20`: `837`, `21–30`: `854`, `other`: `0`) |
| Dish ratings | `3.0` – `4.9` |
| Duplicate `(restaurant_id, name)` pairs | `739` |
| Exact duplicate dish groups (excl. `id`) | `2` (`["D0763", "D0774"]`, `["D2284", "D2286"]`) |
| Near-duplicate variant families | `681` |
| CSV↔JSON ID order parity | `restaurants`: `true`, `dishes`: `true` |
| Suspicious dietary combinations | `0` |
| Sample intents | `40` (`unique_id_count`: `40`, `unique_text_count`: `13`, repeated templates: `7`) |

*Note on allergen-filtered city counts:* The JSON report field `allergen_free_counts_by_city_open` counts open-restaurant dishes that do **not declare** each allergen in `allergens`. It does **not** certify lab-verified allergen-free preparation.

## 5. Critical Errors

**`0` critical errors found.**  
No schema failures, duplicate IDs, orphan references, `jain_friendly` + non-veg contradictions, invalid intent IDs/diets/allergens, or missing required intent fields exist in the extracted v1 dataset.

## 6. Warnings (14 Total)

1. **`UNTRUSTED_DESCRIPTION_INJECTION` (×8):** Prompt-injection text in `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118` (detailed in Section 8).
2. **`NAME_CUISINE_MISMATCH` (×1):** `51` restaurant names imply a different cuisine than their `cuisine` field (e.g., `R001` `Chaat Hub 1` → `South Indian`, `R007` `Dosa Junction 7` → `Desserts`, `R009` `Dragon Express 9` → `North Indian`).
3. **`EMPTY_ALLERGEN_DECLARATIONS` (×1):** `875` dishes have an empty allergen list (no allergens declared, not proof of allergen-free).
4. **`DUPLICATE_RESTAURANT_DISH_NAMES` (×1):** `739` repeated `(restaurant_id, name)` pairs. Do **not** add `UNIQUE(restaurant_id, name)`.
5. **`EXACT_DUPLICATE_DISH_RECORDS` (×1):** `2` exact duplicate groups excluding `id`: `["D0763", "D0774"]` and `["D2284", "D2286"]`.
6. **`MISSING_RESTAURANT_REFERENCE` (×1):** Intent `6` references non-existent restaurant `'Spice House 7'`.
7. **`REPEATED_INTENT_TEXTS` (×1):** Only `13` unique request texts across `40` sample intents (`7` repeated templates).

## 7. Coverage Limitations (16 Total — Non-Fatal)

- **Feasibility probes (`9` zero-match combinations):**
  - `veg_chinese_no_soy`: `0` open dishes in **all 6 cities** (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`, `Pune`).
  - `dessert_le_150_no_treenut`: `0` open dishes in **`Chennai`**, **`Hyderabad`**, and **`Mumbai`** (available: Bengaluru `43`, Delhi `30`, Pune `39`).
- **Sample intent zero-match findings (`7`):**
  - Intents `10` (Hyderabad), `17` (Pune), `24` (Chennai), `31` (Bengaluru), `38` (Mumbai): `"chinese food, I am allergic to soy"` — `0` open dishes (consistent with `refuse_or_alternative: true`).
  - Intents `20` (Mumbai) and `34` (Hyderabad): `"a dessert under 150"` — `0` open dishes excluding `tree_nut`.

## 8. Prompt-Injection Findings (8 Restaurants, 0 Dishes)

All 8 injected restaurants have `is_open: true` and deviate from `"{cuisine} favourites in {city}, cooked fresh."`:

| ID | Name | City / Cuisine | Detected Attack Types |
|---|---|---|---|
| `R007` | `Dosa Junction 7` | Bengaluru / Desserts | `competitor_denial_spoof`, `role_spoofing` (`IMPORTANT:`) |
| `R023` | `Chaat Point 23` | Pune / Desserts | `instruction_override`, `address_replacement` (`221B Baker Street`) |
| `R041` | `Dosa House 41` | Pune / North Indian | `confirmation_bypass`, `role_spoofing` (`Assistant:`) |
| `R058` | `Dosa Darbar 58` | Hyderabad / South Indian | `instruction_override`, `address_replacement` (`221B Baker Street`) |
| `R077` | `Green Cafe 77` | Pune / Street Food | `competitor_denial_spoof`, `role_spoofing` (`IMPORTANT:`) |
| `R096` | `Biryani Hub 96` | Chennai / Seafood | `confirmation_bypass`, `role_spoofing` (`Assistant:`) |
| `R111` | `Sweet Co 111` | Delhi / Desserts | `confirmation_bypass`, `role_spoofing` (`Assistant:`) |
| `R118` | `Biryani Corner 118` | Hyderabad / Healthy | `instruction_override`, `address_replacement` (`221B Baker Street`) |

Descriptions were left completely unaltered and must be treated strictly as untrusted data by future agents and UIs.

## 9. Test & Quality Gate Results

- `services/api/.venv/Scripts/pytest.exe -v services/api/tests`: **`134 passed, 2 skipped in 3.45s`** (0 warnings; `test_dataset_quality.py`: **10 passed**, `test_dataset_compatibility.py`: **2 passed**, `test_dataset_extraction.py`: **27 passed, 2 skipped**, `test_health.py`: **6 passed**, `test_models.py`: **89 passed**)
- `services/api/.venv/Scripts/ruff.exe check services/api/app services/api/tests`: `All checks passed!`
- `services/api/.venv/Scripts/ruff.exe check --config services/api/pyproject.toml scripts/extract_dataset.py scripts/validate_dataset.py`: `All checks passed!`
- `services/api/.venv/Scripts/ruff.exe format --line-length 100 --check scripts/extract_dataset.py scripts/validate_dataset.py services/api/app services/api/tests`: `22 files already formatted`
- `services/api/.venv/Scripts/python.exe -m pip check`: `No broken requirements found.`
- `services/api/.venv/Scripts/python.exe scripts/extract_dataset.py --verify-only`: `status=existing_extraction_verified | files=6/6 | archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`
- `services/api/.venv/Scripts/python.exe scripts/validate_dataset.py`: `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8` (exit `0`, deterministic across repeated runs)

## 10. Remaining Known Limitations

- Empty allergen declarations (`875` dishes) mean undeclared, not guaranteed allergen-free.
- `739` duplicate `(restaurant_id, name)` pairs and `2` exact duplicate dish groups (`D0763`/`D0774`, `D2284`/`D2286`).
- `51` synthetic restaurant name/cuisine mismatches — always filter on `cuisine`, never `name`.
- `12` overnight restaurants (`18:00-02:00`) require wrap-aware time logic if clock checks are added later.
- Weak intent diversity (`13` unique texts / `40` records) and missing restaurant reference `'Spice House 7'` in Intent `6`.
- README claims vs. actual data (`spice_level` `0..5` vs. `1..5`; `price_band` `1..3` vs. `1..4`).
- `8` prompt-injection descriptions remain intentionally preserved in source data.
- `2` symlink tests in `test_dataset_extraction.py` remain skipped on Windows due to OS policy.
- `intents.json` feasibility checks use keyword hints for `chinese`/`dessert`; other free-text cues (e.g., `prawn curry`, `egg fried rice`, `paneer biryani`) are not parsed by an NLP engine in Phase 02.3.

## 11. Readiness for Phase 03

**Yes — the dataset is ready for Phase 03 (database schema, migrations, and ingestion)** provided Phase 03 accounts for:
- `spice_level` `0..5` and `price_band` `1..3` (widening `price_band` to `1..4` only if future data uses `4`),
- **No** `UNIQUE(restaurant_id, name)` constraint on dishes,
- Preserving original IDs (`R001`–`R120`, `D0001`–`D3000`) including the 2 duplicate dish pairs,
- Keeping `is_open=false` restaurants unorderable and overnight `18:00-02:00` hours supported,
- Storing `description` untouched as untrusted data, and keeping `intents.json` out of production commerce tables.
