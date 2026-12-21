# Twiggy Genie — Scripts

This directory contains operational, developer, and data-processing utilities.

## Available Scripts

### `scripts/extract_dataset.py` (Phase 02.1)

Safely verifies and extracts the official Twiggy Genie v1 dataset archive (`data/raw/twiggy_genie_v1.zip`) into `data/extracted/twiggy_genie_v1/` without modifying the source archive. Uses Python standard-library modules only.

#### Command Usage

From the repository root (PowerShell):

```powershell
# Normal extraction + verification + manifest generation (idempotent)
services/api/.venv/Scripts/python.exe scripts/extract_dataset.py

# Verification-only mode (no files written or modified)
services/api/.venv/Scripts/python.exe scripts/extract_dataset.py --verify-only
```

On Bash (macOS / Linux):

```bash
services/api/.venv/bin/python scripts/extract_dataset.py
services/api/.venv/bin/python scripts/extract_dataset.py --verify-only
```

#### Supported CLI Arguments

| Argument | Default | Purpose |
|---|---|---|
| `--archive` | `data/raw/twiggy_genie_v1.zip` | Source ZIP archive path |
| `--dest` | `data/extracted/twiggy_genie_v1` | Extraction destination directory |
| `--manifest` | `data/reports/dataset_integrity_manifest.json` | Output JSON manifest path (skipped in `--verify-only`) |
| `--expected-sha256` | Official Phase 01.1 SHA-256 | Expected archive SHA-256 hex digest |
| `--verify-only` | `False` | Verify archive and any existing extraction without modifying disk |

#### Expected Output

Prints a single summary line and exits `0`:

```text
OK: twiggy_genie_v1 | mode=extract | status=extracted_and_verified | files=6/6 | archive_sha256=...
```

Re-running on a matching extraction prints `status=already_extracted_verified` and leaves existing files untouched.

#### Failure Behavior

Prints `ERROR: <reason>` to `stderr` and exits `1` on:
- Missing archive or wrong archive SHA-256.
- Corrupted ZIP structure, bad CRC, size mismatch, or invalid UTF-8 content.
- Encrypted entries, symlink entries, directory entries, NUL bytes, backslashes, absolute paths, Windows drive-prefixed paths, path traversal (`..`), or destination escapes.
- Duplicate raw or case-insensitive normalized paths, missing expected members, or unexpected members.
- Existing destination containing modified files, missing files, unexpected subdirectories/symlinks, or extra files (never silently overwrites).

### `scripts/validate_dataset.py` (Phase 02.3 / 02.4)

Deterministically audits the extracted dataset (`restaurants.json`, `dishes.json`, `intents.json`) for cross-record integrity, dietary/allergen distributions, availability feasibility, sample intent diversity, and prompt-injection descriptions without modifying source files.

```powershell
# Run quality audit and write deterministic JSON report
services/api/.venv/Scripts/python.exe scripts/validate_dataset.py
```

| Argument | Default | Purpose |
|---|---|---|
| `--dataset-dir` | `data/extracted/twiggy_genie_v1` | Path to extracted dataset directory |
| `--output` | `data/reports/dataset_quality_report.json` | Output JSON report path |

Exits `0` when only warnings or coverage limitations exist; exits non-zero on critical dataset integrity failures or malformed input files (without writing a partial report).

### `scripts/import_dataset.py` (Phase 03)

Idempotently imports the verified extracted catalog (`restaurants.json` and `dishes.json`) into the configured SQLAlchemy database inside a single transaction. Validates every record with the Phase 02.2 Pydantic source contracts (`RestaurantSource`, `DishSource`), checks for orphan dish references before any DB write, imports restaurants before dishes, and preserves untrusted restaurant descriptions verbatim.

```powershell
# Dry run (validates and executes upserts inside a transaction, then rolls back)
services/api/.venv/Scripts/python.exe scripts/import_dataset.py --database-url "<sqlalchemy-url>" --dry-run

# Live idempotent import (uses DATABASE_URL env var if --database-url is omitted)
services/api/.venv/Scripts/python.exe scripts/import_dataset.py --database-url "<sqlalchemy-url>"
```

| Argument | Default | Purpose |
|---|---|---|
| `--dataset-dir` | `data/extracted/twiggy_genie_v1` | Path to verified extracted dataset directory |
| `--database-url` | `DATABASE_URL` env var | Target SQLAlchemy database URL |
| `--dry-run` | `False` | Validate and run upserts inside a transaction, then roll back |

Prints exact `inserted / updated / unchanged` counts for both restaurants and dishes. Exits non-zero without partial commits if validation, orphan checks, or database writes fail.

## Guidelines for Scripts

- Keep scripts explicit, idempotent, and safe to re-run.
- Never hardcode credentials or embed local absolute paths.
- Load configuration from environment variables or CLI flags.
- Treat raw dataset archives under `data/raw/` as read-only inputs.
