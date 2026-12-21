# Twiggy Genie — API Service (`services/api`)

FastAPI commerce backend foundation for Twiggy Genie. Currently provides the `GET /health` endpoint, hardened Pydantic v2 domain models/schemas, SQLAlchemy 2.x PostgreSQL-compatible persistence layer, Alembic migrations, and modular repositories.

## Environment Setup

Copy `services/api/.env.example` to `services/api/.env` and set values as needed. No real credentials are committed.

Key variables:
- `DATABASE_URL` — PostgreSQL 16 SQLAlchemy URL (`postgresql+psycopg://...`). Optional at import time so `GET /health` and SQLite unit tests run without a live server.
- `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`, `DB_ECHO` — SQLAlchemy engine pooling settings.
- `TEST_POSTGRES_URL` — Optional URL used exclusively by `@pytest.mark.postgres` integration tests.

## Alembic Migrations

Run from `services/api/`:

```powershell
# Apply all migrations
.venv/Scripts/python.exe -m alembic -c alembic.ini upgrade head

# Roll back to empty schema
.venv/Scripts/python.exe -m alembic -c alembic.ini downgrade base

# Generate offline PostgreSQL 16 SQL (no live DB required)
.venv/Scripts/python.exe -m alembic -c alembic.ini -x "url=postgresql+psycopg://placeholder:placeholder@localhost:5432/twiggy_genie" upgrade head --sql
```

See [DATABASE_ARCHITECTURE.md](../../docs/DATABASE_ARCHITECTURE.md) and [DATABASE_ERD.md](../../docs/DATABASE_ERD.md) for schema details.

## Running Tests

From the repository root:

```powershell
# Full test suite (PostgreSQL integration tests skip when TEST_POSTGRES_URL is unset)
services/api/.venv/Scripts/pytest.exe -v services/api/tests

# Live PostgreSQL integration tests only (requires TEST_POSTGRES_URL)
services/api/.venv/Scripts/pytest.exe -v -m postgres services/api/tests

# Lint and format checks
services/api/.venv/Scripts/ruff.exe check --config services/api/pyproject.toml services/api/app services/api/tests services/api/alembic
services/api/.venv/Scripts/ruff.exe format --line-length 100 --check services/api/app services/api/tests services/api/alembic
```

## Running the API Locally

From `services/api/`:

```powershell
.venv/Scripts/uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check: `GET http://127.0.0.1:8000/health` returns `{"status": "ok", "service": "twiggy-genie-api"}`.
