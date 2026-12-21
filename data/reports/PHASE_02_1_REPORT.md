# Twiggy Genie — Phase 02.1 Report: Dataset Extraction, Archive Integrity & Source Preservation

## 1. Objective

Establish a safe, deterministic, idempotent extraction and integrity-verification process for the official Twiggy Genie v1 dataset archive while preserving the original ZIP unmodified, keeping raw/extracted source data out of Git, generating a machine-readable integrity manifest, and covering safety invariants with automated tests.

No Phase 02.2 work (domain schemas, database models, migrations, importers, API endpoints, MCP tools, or agent logic) was implemented.

## 2. Source Archive Details

- **Location:** `data/raw/twiggy_genie_v1.zip`
- **File size:** `87,361` bytes
- **Dataset name / version:** `twiggy_genie_v1` / `v1`
- **Verification timestamp (manifest UTC):** `2026-12-21T17:46:37.601588+00:00`
- **Extraction destination:** `data/extracted/twiggy_genie_v1/`
- **Previously documented dataset findings (from Phase 01.1, not re-audited in Phase 02.1):** 120 restaurants, 3,000 dishes, 40 sample intents, 8 prompt-injected restaurant descriptions preserved unaltered as untrusted external data. See [data/README.md](../README.md).

## 3. Archive SHA-256 Verification

- **Expected SHA-256:** `C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`
- **Actual SHA-256 (Python `extract_dataset.py`):** `C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`
- **Actual SHA-256 (independent PowerShell `Get-FileHash`):** `C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`
- **Result:** **PASS** (exact match before and after extraction).

## 4. ZIP CRC Verification

- `zipfile.ZipFile.testzip()` returned `None` (0 CRC errors across all 6 members).
- Extracted byte lengths matched ZIP header `file_size` for all 6 members.
- All 6 members decoded strictly as valid UTF-8 (`errors="strict"`).

## 5. Expected vs. Actual Files

- **Expected member count:** `6`
- **Actual member count:** `6`
- **Missing members:** `0`
- **Unexpected members:** `0`
- **Duplicate raw or case-insensitive paths:** `0`
- **Encrypted entries:** `0`
- **Symlink entries:** `0`

## 6. Extracted File Sizes & 7. Extracted File SHA-256 Values

All extracted SHA-256 digests were verified by both `scripts/extract_dataset.py` and an independent PowerShell `Get-FileHash` run:

| Archive Path | Extracted Path | Type | Uncompressed Size | Compressed Size | CRC32 | SHA-256 | UTF-8 | Status |
|---|---|---|---:|---:|---|---|---|---|
| `twiggy_genie_v1/README.md` | `data/extracted/twiggy_genie_v1/README.md` | `markdown` | 1,438 B | 798 B | `0x3dc1701f` | `15EE2593A9CF02BF73914B46C2CD5A4428FB03DBBB85DAA2B59443A3C3C320B2` | Valid | `extracted_verified` |
| `twiggy_genie_v1/dishes.csv` | `data/extracted/twiggy_genie_v1/dishes.csv` | `csv` | 191,365 B | 31,063 B | `0x909a604d` | `ED8FE10BC0F576BE5444E81FE093D5C9E68EE53C09640669550BB54640B92F95` | Valid | `extracted_verified` |
| `twiggy_genie_v1/dishes.json` | `data/extracted/twiggy_genie_v1/dishes.json` | `json` | 720,446 B | 46,723 B | `0xedc52a8e` | `C83E1DEA36BC499CC46E5B01205694A7C3315D16720AB6CAEA08B3ED15B15C23` | Valid | `extracted_verified` |
| `twiggy_genie_v1/intents.json` | `data/extracted/twiggy_genie_v1/intents.json` | `json` | 8,788 B | 986 B | `0x6fd60bc5` | `9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC` | Valid | `extracted_verified` |
| `twiggy_genie_v1/restaurants.csv` | `data/extracted/twiggy_genie_v1/restaurants.csv` | `csv` | 16,460 B | 3,156 B | `0xf63b9cb2` | `49DD90A100C5CAB710B88E5E828D7276FA050F7D9F3EBF842F0CACA1D6814DD8` | Valid | `extracted_verified` |
| `twiggy_genie_v1/restaurants.json` | `data/extracted/twiggy_genie_v1/restaurants.json` | `json` | 35,463 B | 3,819 B | `0xdc6faf05` | `4B5456C2FC5D90E8F641A93BF0ED376503597E3EAB25F3B7B5B1142235EAED08` | Valid | `extracted_verified` |

## 8. Extraction Safety Checks

Implemented in `scripts/extract_dataset.py` using Python standard library modules only (`zipfile`, `hashlib`, `json`, `pathlib`, `stat`, `argparse`, `dataclasses`, `datetime`, `re`, `zlib`):

- Verifies archive SHA-256 before opening ZIP contents for extraction.
- Rejects encrypted entries (`flag_bits & 0x1`), Unix symlink entries (`stat.S_ISLNK(external_attr >> 16)`), directory entries, NUL bytes, backslashes (`\`), absolute POSIX paths, Windows drive-prefixed paths (`C:...`), and `.` / `..` path traversal segments.
- Rejects duplicate raw and case-insensitive normalized destination paths.
- Rejects missing or unexpected archive members (enforces exact 6-file allowlist).
- Resolves every destination path and verifies containment strictly inside the extraction root.
- Rejects symlinks and Windows directory junctions along the extraction destination and all existing ancestor directories leading to it (using `os.path.abspath` so symlink names are inspected without dereferencing).
- Rejects symlinks and junctions along existing components inside the destination directory.
- Writes verified member bytes individually (`Path.write_bytes`) rather than calling `ZipFile.extractall()`.
- Re-reads and hashes every extracted file from disk after writing.

## 9. Idempotency Verification

Actual command sequence executed against `data/raw/twiggy_genie_v1.zip`:

1. Pre-extraction `extract_dataset.py --verify-only`: exit `0`, `status=not_extracted | files=6/6`.
2. Initial `extract_dataset.py`: exit `0`, `status=extracted_and_verified | files=6/6`.
3. Repeated `extract_dataset.py`: exit `0`, `status=already_extracted_verified | files=6/6` (existing files matched and were not rewritten).
4. Post-extraction `extract_dataset.py --verify-only`: exit `0`, `status=existing_extraction_verified | files=6/6`.

Automated tests additionally confirm modified existing files, missing files, and extra stray files are detected and **never** silently overwritten.

## 10. Original Archive Preservation Verification

- Archive opened strictly read-only (`zipfile.ZipFile(..., mode="r")`).
- Source SHA-256 confirmed unchanged before and after extraction: `C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`.
- File size unchanged: `87,361` bytes.
- All 8 previously identified prompt-injection restaurant descriptions remain untouched inside both the archive and the extracted JSON/CSV files.

## 11. Git Ignore Verification

Narrow ignore rules in `.gitignore`:
- `data/raw/` (ignores original ZIP)
- `data/extracted/` (ignores extracted dataset copies)
- `data/*.zip`

`data/README.md` and `data/reports/` (`dataset_integrity_manifest.json` and `PHASE_02_1_REPORT.md`) remain trackable by Git. Verified via `git check-ignore -v` during final verification.

## 12. Tests Executed and Actual Results

- `services/api/.venv/Scripts/pytest.exe -v services/api/tests`: **`33 passed, 2 skipped in 2.51s`** (exit `0`, 0 warnings)
  - `test_health.py`: 6 passed
  - `test_dataset_extraction.py`: 27 passed, 2 skipped (`test_symlink_destination_escape_is_rejected` and `test_symlinked_parent_directory_is_rejected` skipped on Windows due to OS symlink privilege policy)
- `services/api/.venv/Scripts/ruff.exe check services/api/app services/api/tests`: `All checks passed!` (exit `0`)
- `services/api/.venv/Scripts/ruff.exe check --config services/api/pyproject.toml scripts/extract_dataset.py`: `All checks passed!` (exit `0`)
- `services/api/.venv/Scripts/ruff.exe format --line-length 100 --check scripts/extract_dataset.py services/api/app services/api/tests`: `7 files already formatted` (exit `0`)
- `services/api/.venv/Scripts/python.exe -m pip check`: `No broken requirements found.` (exit `0`)

## 13. Warnings or Limitations

- On this Windows environment, `os.symlink()` is restricted by OS policy without Developer Mode or elevated privileges, so `test_symlink_destination_escape_is_rejected` and `test_symlinked_parent_directory_is_rejected` were skipped. Symlink *archive member* rejection (`test_symlink_archive_entry_is_rejected`) **did** execute and pass.
- Python's stdlib `zipfile` normalizes `\` to `/` when reading member names on Windows; therefore, `test_backslash_archive_member_path_is_rejected` verifies the explicit backslash guard directly via `_validate_member_path()` (for POSIX safety) *and* end-to-end confirms a patched backslash archive is rejected.
- No prompt-injection sanitization, data cleaning, deduplication, or schema normalization was performed (intentionally deferred per Phase 02.1 scope).

## 14. Final Phase Status

**COMPLETE — awaiting user review and approval before Phase 02.2.**

- Machine-readable manifest: [dataset_integrity_manifest.json](./dataset_integrity_manifest.json)
- No Git commit, push, branch change, or tag modification was made.
