# Twiggy Genie — Phase 02.5 Final Audit Report

Read-only audit of Phases 02.1–02.4 completed on branch `main` at commit `d9faaf3`. **No application code, tests, dependencies, dataset files, or existing reports were modified.**

---

## 1. Executive Summary

- **Phase 03 Readiness Verdict:** **`READY FOR PHASE 03 (Database Architecture)`**
- **Blockers Found:** **`0`**
- **Quality Gates:** All passed (`148 passed, 2 skipped`, 0 warnings, Ruff lint/format clean, `pip check` clean, extraction `--verify-only` passed, validator byte-for-byte deterministic with `0` critical errors, `git diff --check` clean).
- **Dataset Preservation:** Official ZIP SHA-256 unchanged (`C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`), all 6 extracted files verified, all 8 prompt-injection descriptions preserved untouched as untrusted data.
- **Minor non-blocking doc notes:** `PHASE_02_1_REPORT.md` lives at `data/reports/PHASE_02_1_REPORT.md` (not `docs/PHASE_02_1_REPORT.md`), and `scripts/README.md` does not yet list `scripts/validate_dataset.py`.

---

## 2. Git Checkpoint Verification

| Check | Verified Value |
|---|---|
| Branch | `main` |
| Working tree (prior to this report) | Clean (`git status --short` returned empty) |
| Latest commit (`HEAD`) | `d9faaf3` — `test: harden dataset validation pipeline` |
| Commit history | `d9faaf3` ← `06730e0` ← `4b0fb61` ← `cf5099e` ← `8e38854` |
| Tags present (all 5 verified) | `phase-01-foundation`, `phase-02.1-dataset-integrity`, `phase-02.2-domain-models`, `phase-02.3-dataset-quality`, `phase-02.4-validation-tests` |

No commits, tags, or pushes were created during this audit.

---

## 3. Phase-by-Phase Audit

### Phase 02.1 — Dataset Integrity (`cf5099e` / `phase-02.1-dataset-integrity`)
- **Archive:** `data/raw/twiggy_genie_v1.zip` exists; SHA-256 matches `C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`.
- **Manifest & extraction:** `data/reports/dataset_integrity_manifest.json` valid; `scripts/extract_dataset.py --verify-only` returned `status=existing_extraction_verified | files=6/6` (exit `0`).
- **Safety checks intact:** Flat exception tuples (`(zipfile.BadZipFile, zlib.error)`), ancestor/destination symlink and Windows directory junction validation (`_check_no_symlink_ancestors`, `_is_symlink_or_junction`), exact 6-file allowlist, no `ZipFile.extractall()`, no silent overwrites.

### Phase 02.2 — Domain Models & Schemas (`4b0fb61` / `phase-02.2-domain-models`)
- **Structure:** Clean one-way flow `app.domain.enums` → `app.domain.types` → `app.domain.models` / `app.schemas.*` with zero circular imports and full Pydantic v2 (`2.14.4`) usage.
- **Verified hardening invariants (89 tests passing in `test_models.py`):**
  - `Decimal` monetary arithmetic on `CartItem`, `Cart`, `OrderItem`, `Order`, `CartItemResponse`, `CartResponse`, `OrderPreviewItemResponse`, `OrderPreviewResponse`, `OrderItemResponse`, `OrderResponse`.
  - `_reject_bool` `BeforeValidator` on `Quantity`, `SpiceLevel`, `PriceBand`, `PrepMinutes`, `DurationMinutes`, `Rating`, `Latitude`, `Longitude`.
  - `NonBlankSecret` (`SecretStr`) + `hide_input_in_errors=True` on `UserRegisterRequest` and `UserLoginRequest`; no password/hash fields on `User` or `UserResponse`.
  - `cancellation_reason` permitted only when `status == OrderStatus.CANCELLED`.
  - `DeliveryEstimate` / `DeliveryEstimateResponse` exact timezone-aware equality `estimated_delivery_at == calculated_at + timedelta(minutes=eta.total_minutes)`.
  - `Address` / `AddressSchema` coordinate-pair check `(lat is None) == (lng is None)`.
  - `NonBlankStr` on required and non-null human-readable text fields; restaurant `description` preserved unaltered as untrusted text.
- **Dataset compatibility:** `test_dataset_compatibility.py` passed (`120/120` restaurants, `3,000/3,000` dishes).

### Phase 02.3 — Dataset Quality (`06730e0` / `phase-02.3-dataset-quality`)
- **Validator:** `scripts/validate_dataset.py` ran cleanly to a scratch path (`--output`), producing `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8` (exit `0`).
- **Exact determinism confirmed:** Fresh scratch JSON SHA-256 (`4FB97F957064E6BA0D32A7372338E56F24350FFA12C55F26383E0890C42D4AF2`) matched tracked `data/reports/dataset_quality_report.json` **byte-for-byte**.
- **Findings consistent across reports:** `0` critical errors, `14` warnings (incl. `8` prompt injections: `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`), `16` coverage limitations (`9` zero-match probes + `7` zero-match intents), `120` restaurants, `3,000` dishes, `40` intents (`13` unique texts).

### Phase 02.4 — Validation Test Hardening (`d9faaf3` / `phase-02.4-validation-tests`)
- **Input-handling fix intact:** `DatasetInputError` handles missing directory/file, invalid UTF-8, malformed JSON, and non-list top-level JSON cleanly with `ERROR:` on `stderr`, exit `1`, and no report written.
- **Coverage:** `test_dataset_quality.py` passed **24/24** tests covering CLI exit codes, malformed inputs, determinism, report overwrite, real-dataset immutability, `JAIN_NON_VEG_CONTRADICTION`, exact duplicates, invalid intents, and non-execution of prompt-injection payloads.
- **Windows skips documented:** `test_symlink_destination_escape_is_rejected` and `test_symlinked_parent_directory_is_rejected` remain honestly documented as skipped on Windows due to OS symlink policy.

### Documentation Consistency Check
| File | Status |
|---|---|
| `data/reports/PHASE_02_1_REPORT.md` | Exists (note: under `data/reports/`, not `docs/`); counts consistent |
| `docs/PHASE_02_2_REPORT.md` | Exists; accurately reflects hardened models and `124 passed, 2 skipped` at that checkpoint |
| `docs/PHASE_02_3_REPORT.md` | Exists; counts match `dataset_quality_report.json` (`0 / 14 / 16 / 8`) |
| `docs/PHASE_02_4_REPORT.md` | Exists; accurately reflects `148 passed, 2 skipped` and `DatasetInputError` fix |
| `data/README.md` | Exists; accurate paths, hashes, CLI commands, dataset facts |
| `scripts/README.md` | Exists; **minor doc gap:** documents `extract_dataset.py` only, does not yet list `validate_dataset.py` |

---

## 4. Actual Quality-Gate Results

| Command | Exit Code | Actual Output |
|---|---:|---|
| `services/api/.venv/Scripts/pytest.exe -v services/api/tests` | `0` | **`148 passed, 2 skipped in 3.64s`** (0 warnings) |
| `services/api/.venv/Scripts/ruff.exe check services/api/app services/api/tests` | `0` | `All checks passed!` |
| `services/api/.venv/Scripts/ruff.exe check --config services/api/pyproject.toml scripts/extract_dataset.py scripts/validate_dataset.py` | `0` | `All checks passed!` |
| `services/api/.venv/Scripts/ruff.exe format --line-length 100 --check scripts/extract_dataset.py scripts/validate_dataset.py services/api/app services/api/tests` | `0` | `22 files already formatted` |
| `services/api/.venv/Scripts/python.exe -m pip check` | `0` | `No broken requirements found.` |
| `services/api/.venv/Scripts/python.exe scripts/extract_dataset.py --verify-only` | `0` | `OK: twiggy_genie_v1 \| mode=verify-only \| status=existing_extraction_verified \| files=6/6 \| archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F` |
| `services/api/.venv/Scripts/python.exe scripts/validate_dataset.py --output <scratch>` | `0` | `PASSED_WITH_WARNINGS: errors=0 \| warnings=14 \| coverage_limitations=16 \| prompt_injections=8` (`REPORT_MATCH=True`) |
| `git diff --check` | `0` | Clean (no output) |

---

## 5. Known Warnings & Limitations (Non-Blocking for Phase 03)

- **Dataset:** `8` prompt-injection restaurant descriptions (`is_open=true`), `51` synthetic name/cuisine mismatches, `875` empty allergen lists (undeclared, **not** allergen-free), `739` duplicate `(restaurant_id, name)` pairs, `2` exact duplicate dish groups (`D0763`/`D0774`, `D2284`/`D2286`), `12` overnight `18:00-02:00` schedules, `9` closed restaurants (`is_open=false`), `13` unique intent texts across `40` records, Intent `6` referencing non-existent `'Spice House 7'`, `16` zero-match feasibility/intent coverage limitations.
- **Tests / Tooling:** `2` Windows symlink tests skipped in `test_dataset_extraction.py`; `mypy` not installed/configured.
- **Frontend (carried from Phase 01.1):** `next@15.5.31` / transitive `postcss@8.4.31` `npm audit` advisory remains a **production-deployment blocker** before public deployment.
- **Deferred Phase 02.2 review items (Findings 7–15):** preview ownership binding (`user_id`/`created_at`), duplicate `dish_id` rows within cart/order items, email edge-case hardening/normalization, `Decimal` JSON scale formatting, PATCH explicit-null rules, zero-length `00:00-00:00` open-hours semantics.

---

## 6. Database-Readiness Recommendations for Phase 03

### Required Design Decisions
- **Persistent tables:** `users`, `user_addresses`, `restaurants`, `dishes`, `carts`, `cart_items`, `order_previews` (confirmation tokens with expiry & user binding), `orders`, `order_items`, `delivery_tracking` (or tracking events). Keep `intents.json` strictly **out** of production commerce tables.
- **Primary & foreign keys:** Preserve original catalog PKs as strings (`restaurants.id`: `VARCHAR(32)` `R001`–`R120`; `dishes.id`: `VARCHAR(32)` `D0001`–`D3000`; `dishes.restaurant_id` FK → `restaurants.id`). Use distinct prefixed/opaque PKs for `orders.id` (`ORD-...`) and `confirmation_id` (`CNF-...`, unique constraint).
- **User ownership:** Enforce `user_id` FK (non-null, indexed) on `user_addresses`, `carts`, `order_previews`, and `orders`. Enforce one active cart per `(user_id, restaurant_id)` (or per `user_id`) explicitly in DB constraints.
- **Monetary storage:** Use PostgreSQL `NUMERIC(12, 2)` (never `FLOAT`/`DOUBLE`) for all prices, fees, taxes, subtotals, totals, and budgets — matching `Decimal` domain models (`max_digits=12, decimal_places=2`).
- **Enum storage:** Use `CHECK` constraints or PostgreSQL enums/varchar lookup matching `StrEnum` values (`veg_type`, `dietary_preference`, `order_status`, `delivery_tracking_status`). `CHECK` constraints with `VARCHAR` are easier to migrate than native PG enum types.
- **Catalog constraints matching actual v1 data:**
  - `dishes.spice_level`: `CHECK (spice_level BETWEEN 0 AND 5)` (NOT `1..5`).
  - `restaurants.price_band`: `CHECK (price_band BETWEEN 1 AND 3)` (or `1..4` if explicitly widened for future datasets).
  - **Do NOT add `UNIQUE(restaurant_id, name)` on `dishes`** (`739` repeated pairs exist).
  - Preserve both exact duplicate dish pairs (`D0763`/`D0774`, `D2284`/`D2286`) under their original IDs unless explicitly remapped.
- **Order item snapshots:** Store `dish_id` (FK with `RESTRICT` or nullable `SET NULL`), `dish_name`, `quantity`, `unit_price`, and `item_subtotal` on `order_items` so later menu changes never mutate historical orders. Store a delivery address snapshot on `orders`.
- **Delivery tracking:** Link `delivery_tracking.order_id` → `orders.id`; store nullable `prep_minutes`, `travel_minutes`, `total_minutes` (`CHECK` sums match), `status`, `note`, `updated_at`.
- **Audit timestamps:** Use `TIMESTAMPTZ` (timezone-aware UTC) for all `created_at`, `updated_at`, `expires_at`, and `calculated_at` columns with `CHECK (updated_at >= created_at)`.
- **Allergen representation:** Store declared allergens explicitly (PostgreSQL `TEXT[]` or normalized `dish_allergens` join table with `Allergen` check) and treat empty `[]` strictly as *"no allergens declared"*, never *"certified allergen-free"*.
- **Untrusted descriptions:** Store `restaurants.description` verbatim as plain text; never sanitize on import (preserves prompt-injection eval fidelity) and never pass directly into LLM system instructions.
- **Password storage:** Store only a strong hash (`password_hash`) in `users` (separate from public `User`/`UserResponse` schemas); enforce case-insensitive unique email index (`LOWER(email)`).
- **Idempotent ingestion:** Build an upsert/verify loader that checks `data/raw/twiggy_genie_v1.zip` SHA-256 first, reads verified files, and skips/updates safely without duplicating rows.

### Optional Improvements
- Update `scripts/README.md` to document `scripts/validate_dataset.py` and its CLI flags.
- Add a `delivery_tracking_events` append-only history table if full status audit trails are desired beyond latest status.
- Add `CHECK (lat IS NULL) = (lng IS NULL)` on `user_addresses`, `CHECK (cancellation_reason IS NULL OR status = 'CANCELLED')` on `orders`, and `UNIQUE (cart_id, dish_id)` on `cart_items`.
- Add `mypy` static type checking in CI during Phase 03.
- Handle `18:00-02:00` overnight windows with wrap-aware logic if wall-clock restaurant availability checks are introduced.

---

## 7. Explicit Readiness Verdict for Phase 03

**`READY FOR PHASE 03`**

---

## 8. Blockers

**None.** No Phase 03 work, database code, migrations, or Git changes (other than this report) were created.
