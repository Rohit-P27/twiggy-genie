# Twiggy Genie — Phase 02.4 Report: Automated Validation Test Hardening

## 1. Executive Summary

Hardened automated test coverage for the Phase 02.3 dataset quality validator (`scripts/validate_dataset.py`) by adding **14 new test invocations** in [services/api/tests/test_dataset_quality.py](../services/api/tests/test_dataset_quality.py) (`10` → **`24`** tests) and fixing one demonstrated CLI input-handling gap in `_read_json()` / `main()` where missing, invalid UTF-8, malformed, or non-array JSON files raised unhandled tracebacks instead of returning exit code `1` with an understandable `ERROR:` message.

No existing Phase 02.1 extraction behavior, Phase 02.2 domain models, validation rules, dependencies, or source dataset files were changed.

## 2. Existing Test Coverage Reviewed

Before editing, reviewed all 10 existing tests in `services/api/tests/test_dataset_quality.py`:
- Valid synthetic dataset passes
- Duplicate restaurant and dish IDs detected
- Orphan dish reference detected
- Invalid `veg_type` enum and allergen values detected
- Duplicate `(restaurant_id, name)` reported as warning (not fatal)
- Empty allergen declarations reported accurately
- Zero-result feasibility probe reported as coverage limitation
- Repeated sample intents detected
- Prompt-injection description detected
- Real extracted dataset files remain unchanged after validation

**Gaps identified:**
- No CLI (`main()`) exit-code tests (critical error → `1`, warnings-only → `0`, missing dir → `1`).
- No tests for missing individual JSON files (`restaurants.json`, `dishes.json`, `intents.json`), malformed JSON syntax, non-array top-level JSON, or invalid UTF-8 bytes.
- No tests proving repeated CLI runs produce byte-for-byte identical output and cleanly overwrite stale report files.
- No test proving synthetic CLI runs leave the real extracted dataset and real JSON report untouched.
- No tests for `JAIN_NON_VEG_CONTRADICTION`, `EXACT_DUPLICATE_DISH_RECORDS`, duplicate/invalid intent IDs/diet/allergens, or non-execution of prompt-injection payloads across both restaurant descriptions and dish names.

## 3. New Tests Added (`services/api/tests/test_dataset_quality.py`)

| Test Function | Scenario Covered |
|---|---|
| `test_cli_returns_nonzero_for_critical_integrity_failure` | CLI exits `1`, prints `FAILED:`, writes report with `ORPHAN_DISH_REFERENCE` |
| `test_cli_returns_zero_when_only_warnings_exist` | CLI exits `0`, prints `PASSED_WITH_WARNINGS:`, writes report |
| `test_cli_missing_dataset_directory_returns_clear_error` | Missing directory exits `1` with `ERROR:` on `stderr`, no report written |
| `test_cli_missing_required_file_returns_clear_error` (×3) | Missing `restaurants.json`, `dishes.json`, or `intents.json` exits `1` with filename in `stderr` |
| `test_cli_malformed_or_wrong_shape_json_returns_clear_error` (×2) | Syntax-invalid JSON and `{}` object (non-array) exit `1` with clear message |
| `test_cli_invalid_utf8_json_returns_clear_error` | Invalid UTF-8 bytes exit `1` with `UTF-8` error message |
| `test_cli_repeated_runs_are_deterministic_and_overwrite_report_predictably` | Replaces stale report cleanly and produces identical bytes across two runs |
| `test_synthetic_validation_does_not_touch_real_dataset_or_report` | SHA-256 of all real extracted files and real JSON report unchanged after synthetic failure run |
| `test_jain_nonveg_contradiction_is_fatal` | `jain_friendly=True` + `veg_type="nonveg"` triggers `JAIN_NON_VEG_CONTRADICTION` and CLI exit `1` |
| `test_exact_duplicate_dishes_and_invalid_intents_reported` | Exact duplicate dish pair warning; `DUPLICATE_INTENT_ID`, `INVALID_INTENT_DIET`, `INVALID_INTENT_ALLERGEN` critical errors |
| `test_prompt_injection_never_executed_and_preserved_verbatim` | Injection strings in both restaurant `description` and dish `name` trigger warnings without side effects or source mutation |

## 4. Minimal Production Code Change (`scripts/validate_dataset.py`)

**Why necessary:** Testing missing/malformed/invalid-UTF-8/non-array JSON files demonstrated that `_read_json()` raised unhandled tracebacks (`FileNotFoundError`, `json.JSONDecodeError`, `UnicodeDecodeError`) or returned non-list objects instead of exiting `1` with a clear error.

**Exact change:**
- Added `DatasetInputError(ValueError)`.
- Hardened `_read_json(path)` to raise `DatasetInputError` with descriptive messages for missing files, read/UTF-8 failures, JSON syntax errors, and non-list top-level payloads.
- Caught `DatasetInputError` inside `main()` to print `ERROR: <message>` to `stderr` and return `1` without writing an output report.
- Zero changes to any validation rule, schema check, finding code, or report format.

## 5. Coverage Gaps That Remain

- `test_symlink_destination_escape_is_rejected` and `test_symlinked_parent_directory_is_rejected` (Phase 02.1) remain skipped on Windows due to OS symlink policy.
- `validate_dataset.py`'s optional CSV ID-order parity branch (`restaurants.csv` / `dishes.csv` absent in minimal synthetic fixtures) is exercised on the real dataset, not via a dedicated synthetic mismatch test.
- Output path write failures (e.g., read-only destination directory) are not tested.
- `intent` feasibility keyword heuristics cover only `chinese` and `dessert` free-text cues.

## 6. Actual Quality Gate Results

| Command | Exit Code | Actual Result |
|---|---:|---|
| `services/api/.venv/Scripts/pytest.exe -v services/api/tests` | `0` | **`148 passed, 2 skipped in 7.56s`** (0 warnings; `test_dataset_quality.py`: **24 passed**) |
| `services/api/.venv/Scripts/ruff.exe check services/api/app services/api/tests` | `0` | `All checks passed!` |
| `services/api/.venv/Scripts/ruff.exe check --config services/api/pyproject.toml scripts/extract_dataset.py scripts/validate_dataset.py` | `0` | `All checks passed!` |
| `services/api/.venv/Scripts/ruff.exe format --line-length 100 --check scripts/extract_dataset.py scripts/validate_dataset.py services/api/app services/api/tests` | `0` | `22 files already formatted` |
| `services/api/.venv/Scripts/python.exe -m pip check` | `0` | `No broken requirements found.` |
| `services/api/.venv/Scripts/python.exe scripts/extract_dataset.py --verify-only` | `0` | `OK: twiggy_genie_v1 \| mode=verify-only \| status=existing_extraction_verified \| files=6/6 \| archive_sha256=C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F` |
| `services/api/.venv/Scripts/python.exe scripts/validate_dataset.py` | `0` | `PASSED_WITH_WARNINGS: errors=0 \| warnings=14 \| coverage_limitations=16 \| prompt_injections=8` |
| `git diff --check` | `0` | Clean (only Windows LF→CRLF advisories) |

## 7. Files Created or Modified

- **Created:** `docs/PHASE_02_4_REPORT.md`
- **Modified:** `services/api/tests/test_dataset_quality.py`, `scripts/validate_dataset.py`
- **Unchanged:** `data/reports/dataset_quality_report.json`, all Phase 02.1/02.2 files, dataset files, dependencies, and frontend.

No commits, pushes, tags, Phase 02.5, or Phase 03 work were performed.
