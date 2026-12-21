# Twiggy Genie

**AI-native food ordering** — engineered so both a conversational web agent and external AI assistants operate through one authenticated, policy-enforced commerce backend.

> **Current status: Phase 01 — Project Foundation.**  
> Authentication, database integration, restaurant/menu catalogs, carts, orders, MCP server tools, and LLM agent logic are **not** implemented yet.

## Product Overview

Twiggy Genie is structured around three connected components (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

1. **Twiggy Commerce API** (`services/api`) — Backend source of truth for accounts, restaurants, menus, dietary/allergen metadata, delivery estimates, carts, and orders. *(Phase 01: config, CORS boundary, and `GET /health` only.)*
2. **Twiggy MCP Server** *(planned)* — Typed Streamable HTTP MCP boundary with bearer authentication for external AI assistants.
3. **Genie Web Agent** (`apps/web`) — Conversational web experience with multi-turn ordering, cart visualization, explicit confirmation, and order tracking. *(Phase 01: minimal landing shell only.)*

## Technology Stack

### Implemented in Phase 01
- **Frontend:** Next.js `15.5.31`, React `19.2.9`, TypeScript `5.9.3` (strict mode), Tailwind CSS `4.3.5`
- **Backend:** Python (`>=3.11`, verified on `3.14.3`), FastAPI `0.168.4`, Pydantic `2.14.4`, `pydantic-settings` `2.16.4`, Uvicorn `0.58.0`
- **Testing & Quality:** Pytest `9.2.0`, httpx2 `2.18.1`, Ruff `0.17.8`, `tsc --noEmit`, `next build`

### Planned for Future Phases
- **Database:** PostgreSQL, SQLAlchemy, Alembic
- **MCP:** Official MCP Python SDK (Streamable HTTP transport)
- **AI:** LLM with structured tool calling and backend policy enforcement

## Repository Structure

```text
twiggy-genie/
├── apps/web/          # Next.js + TypeScript + Tailwind CSS frontend shell
├── services/api/      # FastAPI + Pydantic backend API foundation
├── data/              # Dataset documentation (raw archives excluded from Git)
├── docs/              # Architecture, structure, setup, and ADR documentation
├── scripts/           # Reserved for future operational/ingestion scripts
├── .env.example       # Root environment convention
├── .editorconfig      # Cross-editor formatting defaults
├── .gitignore         # Excludes secrets, caches, builds, venvs, raw zips
└── Makefile           # Root developer commands (requires GNU Make)
```

Full file-by-file responsibilities live in [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md).

## Quick Start

Detailed platform-specific instructions are in [docs/DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md).

### 1. Copy Environment Examples

```powershell
Copy-Item services/api/.env.example services/api/.env
Copy-Item apps/web/.env.example apps/web/.env.local
```

### 2. Install Dependencies

With GNU Make:

```bash
make backend-install
make frontend-install
```

Without Make on Windows (PowerShell):

```powershell
& "C:\Users\rohit\AppData\Local\Programs\Python\Python314\python.exe" -m venv services/api/.venv
services/api/.venv/Scripts/python.exe -m pip install -e "services/api[dev]"
npm --prefix apps/web ci
```

### 3. Run Locally

```powershell
# Backend (http://127.0.0.1:8000/health)
services/api/.venv/Scripts/uvicorn.exe app.main:app --app-dir services/api --host 127.0.0.1 --port 8000 --reload

# Frontend (http://localhost:3000)
npm --prefix apps/web run dev
```

### 4. Verify

```bash
make backend-test
make frontend-check
make frontend-build
```

## Security Principles

- No hardcoded credentials or committed `.env` files.
- No server-side secrets exposed via `NEXT_PUBLIC_*` variables.
- Explicit environment-driven CORS origins (`*` rejected in `staging` and `production`).
- Narrow CORS methods/headers and disabled OpenAPI UIs in `production`.
- No global mutable user state.
- Future LLM features treat restaurant/dish text as untrusted data; backend code enforces all policies.

## Known Advisories (Production-Deployment Blocker)

- **`next@15.5.31` / transitive `postcss@8.4.31` (`npm audit`: 1 high, 1 moderate):** Intentionally retained during local foundation phases (no patched Next.js 15.x release exists; `next@16.5.3` bumps `postcss` to `8.5.23`). PostCSS only compiles trusted local CSS (`apps/web/app/globals.css`) at build time in Phase 01, **but these advisories are a production-deployment blocker and must be reassessed and remediated before any public deployment.** See ADR-002 in [docs/ARCHITECTURAL_DECISIONS.md](docs/ARCHITECTURAL_DECISIONS.md).

## Roadmap

- **Phase 01 (Complete — awaiting review):** Repository architecture, environment config, FastAPI health service, Pytest suite, Next.js foundation shell, documentation.
- **Next Phases (Not Started):** Dataset inspection & ingestion, PostgreSQL schema/migrations, authentication & profiles, catalog/cart/order APIs, Twiggy MCP server, Genie conversational web agent, preference memory, evaluation framework.

## Documentation Index

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md)
- [docs/DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md)
- [docs/ARCHITECTURAL_DECISIONS.md](docs/ARCHITECTURAL_DECISIONS.md)
- [data/README.md](data/README.md)
- [scripts/README.md](scripts/README.md)
