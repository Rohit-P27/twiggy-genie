# Twiggy Genie — Architectural Decisions (ADRs)

This log records the foundational architectural decisions for Twiggy Genie. Each entry explicitly distinguishes between **current Phase 01 implementation** and **future planned implementation**.

---

## ADR-001: Monorepo Layout

- **Status:** Accepted & Implemented (Phase 01)
- **Decision:** Keep the frontend (`apps/web`), backend API (`services/api`), dataset docs (`data/`), shared documentation (`docs/`), and operational scripts (`scripts/`) inside a single Git repository.
- **Why:** Coordinated evolution of API contracts, MCP tools (future), and web UI is faster and safer with atomic pull requests and shared architecture docs.
- **Trade-offs:** Slightly broader CI/tooling setup compared to single-language repos, mitigated by isolated `pyproject.toml` and `package.json` boundaries and dedicated `.venv` / `node_modules`.

## ADR-002: Next.js, React, Strict TypeScript, and Tailwind CSS for Web

- **Status:** Accepted & Implemented (Phase 01 — shell only)
- **Decision:** Build `apps/web` using Next.js 15 (App Router), React 19, strict TypeScript (`strict`, `noUncheckedIndexedAccess`, `noImplicitOverride`), and Tailwind CSS v4.
- **Why:** First-class TypeScript ergonomics, clean App Router structure, server/client component separation for future streaming agent UIs, and minimal CSS bundle footprint via CSS variables and Tailwind v4.
- **Current vs. Future:** Only the root layout, global styles, utility helper, and static foundation landing page exist in Phase 01. Conversational ordering UI, cart visualization, and backend integration are deferred to future phases.
- **Known Security Advisory (Production-Deployment Blocker):** `next@15.5.31` (latest `15.x` backport) transitively pins `postcss@8.4.31` under `node_modules/next/node_modules/postcss`, triggering 2 `npm audit` findings (1 high `postcss <= 8.5.22`, 1 moderate `next`): `GHSA-qx2v-qp2m-jg93`, `GHSA-6g55-p6wh-862q`, `GHSA-fxqj-rqcc-2cmp`, and `GHSA-r28c-9q8g-f849`. No patched `15.x` release exists; `next@16.5.3` updates `postcss` to `8.5.23`. Decision (Phase 01.1): keep `next@15.5.31` temporarily with no npm overrides or forced major upgrade. Exposure during local Phase 01 development is limited to build-time compilation of trusted local CSS (`apps/web/app/globals.css`). **This is a production-deployment blocker that must be reassessed and remediated before any public deployment.**

## ADR-003: FastAPI and Pydantic for Backend API

- **Status:** Accepted & Implemented (Phase 01 — health & config only)
- **Decision:** Implement `services/api` with FastAPI, Pydantic v2, `pydantic-settings`, and Uvicorn, initialized via a `create_app()` factory.
- **Why:** Strong runtime request/response validation, native Python type hints, clean async/sync support for future LLM and DB integrations, and automatic OpenAPI schema generation (disabled in production).
- **Current vs. Future:** Only `Settings`, narrow CORS middleware, and `GET /health` are implemented in Phase 01.

## ADR-004: PostgreSQL, SQLAlchemy, and Alembic for Persistence

- **Status:** Planned (Not implemented in Phase 01)
- **Decision:** Adopt PostgreSQL as the primary relational store with SQLAlchemy ORM and Alembic schema migrations in a subsequent phase.
- **Why:** Food commerce requires ACID transactions (carts, orders, lifecycle transitions), strong relational integrity between restaurants and dishes, and reliable indexing/constraints.
- **Current vs. Future:** No database drivers, connection strings, or migration scripts are installed or implemented in Phase 01.

## ADR-005: MCP Server as a Separate Integration Boundary

- **Status:** Planned (Not implemented in Phase 01)
- **Decision:** Expose external AI assistant connectivity through a dedicated Twiggy MCP Server using the official MCP Python SDK over Streamable HTTP with bearer authentication.
- **Why:** Keeps protocol framing, MCP tool schemas, and external assistant transport isolated from core domain logic while delegating every action to the **same** authenticated Commerce API operations used by the web app.
- **Current vs. Future:** Neither the MCP SDK nor any MCP endpoint is installed or implemented in Phase 01.

## ADR-006: Backend-Enforced Security and Policy Controls

- **Status:** Accepted & Partially Implemented (config/CORS in Phase 01; auth/policy planned)
- **Decision:** Enforce all security invariants deterministically on the backend—never rely on the frontend or LLM prompts to protect data, verify ownership, compute totals, or approve orders.
- **Phase 01 Implementation:**
  - Environment-backed config with no hardcoded secrets.
  - Explicit CORS origins validated at startup (`*` rejected in `staging`/`production`).
  - Narrow CORS methods (`GET`, `OPTIONS`) and headers (`Content-Type`) matching Phase 01 surface.
  - Interactive OpenAPI docs disabled when `APP_ENV=production`.
  - `poweredByHeader: false` on Next.js responses.
  - Zero server secrets in `NEXT_PUBLIC_*`.
- **Future Implementation:** Authentication, per-user authorization, explicit order confirmation gates, server-side pricing/allergen enforcement, and indirect prompt-injection defenses against untrusted restaurant text.

## ADR-007: Modular Monolith Before Microservices

- **Status:** Accepted (Architecture principle)
- **Decision:** Structure the Commerce API as a modular monolith with clear internal domain boundaries rather than splitting restaurants, menus, carts, and orders into separate microservices prematurely.
- **Why:** At hackathon and early product scale, a modular monolith avoids distributed transaction complexity, reduces deployment overhead, simplifies local debugging, and keeps testing deterministic. Individual modules can be extracted into services later if real scaling or team boundaries require it.
- **Current vs. Future:** Phase 01 contains only `app/core/config.py` and `app/main.py`; future domain modules will live under dedicated packages inside `services/api/app/` without premature network boundaries.
