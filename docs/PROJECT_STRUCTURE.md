# Twiggy Genie — Project Structure

Every directory and file created in Phase 01 is documented below with its single clear responsibility and boundary.

## Repository Layout

```text
twiggy-genie/
├── apps/
│   └── web/
│       ├── app/
│       │   ├── layout.tsx
│       │   ├── page.tsx
│       │   └── globals.css
│       ├── components/
│       │   └── ui/
│       ├── lib/
│       │   └── utils.ts
│       ├── public/
│       ├── package.json
│       ├── package-lock.json
│       ├── tsconfig.json
│       ├── next.config.ts
│       ├── postcss.config.mjs
│       └── .env.example
├── services/
│   └── api/
│       ├── app/
│       │   ├── __init__.py
│       │   ├── main.py
│       │   └── core/
│       │       ├── __init__.py
│       │       └── config.py
│       ├── tests/
│       │   └── test_health.py
│       ├── pyproject.toml
│       └── .env.example
├── data/
│   └── README.md
├── docs/
│   ├── ARCHITECTURE.md
│   ├── PROJECT_STRUCTURE.md
│   ├── DEVELOPMENT_SETUP.md
│   └── ARCHITECTURAL_DECISIONS.md
├── scripts/
│   └── README.md
├── .gitignore
├── .editorconfig
├── .env.example
├── Makefile
└── README.md
```

> Note: `apps/web/components/ui/` and `apps/web/public/` exist on disk as empty directories ready for future reusable UI components and static assets. Git does not track empty directories until files are added to them.

## Root Files

| File | Why It Exists & What It Owns | What Must Not Go Here | Depended On By |
|---|---|---|---|
| `.gitignore` | Prevents secrets (`.env`), virtualenvs, caches, build artifacts, raw dataset zips, and IDE files from being committed. | Never ignore `.env.example` or source code. | Git workflow |
| `.editorconfig` | Standardizes UTF-8, LF line endings, final newlines, and indentation across Python, TypeScript, TOML, and Make. | Tool-specific linter rules. | Editors & contributors |
| `.env.example` | Documents root-level environment convention and directs developers to service-specific examples. | Real secrets, API keys, or service-specific secret defaults. | Developers |
| `Makefile` | Provides convenient root-level commands for backend/frontend install, test, typecheck, and build. | Fake/stub commands or platform-only destructive actions. | Developers using GNU Make |
| `README.md` | Entry point describing product overview, stack, Phase 01 status, setup, tests, security rules, and roadmap. | Claims about unimplemented future features. | Developers & reviewers |

## Frontend (`apps/web/`)

| Path | Why It Exists & What It Owns | What Must Not Go Here | Depended On By |
|---|---|---|---|
| `apps/web/package.json` | Declares Next.js, React, TypeScript, and Tailwind dependencies and npm scripts (`dev`, `build`, `start`, `typecheck`). | Backend packages, AI SDKs, or unused UI libraries. | `npm`, `Makefile`, CI |
| `apps/web/package-lock.json` | Locks exact resolved frontend dependency versions for reproducible installs via `npm ci`. | Manual edits. | `npm ci` |
| `apps/web/tsconfig.json` | Configures strict TypeScript compilation (`strict`, `noUncheckedIndexedAccess`, `noImplicitOverride`, `@/*` alias). | Loose `any`-friendly compiler flags. | `tsc`, Next.js build |
| `apps/web/next.config.ts` | Configures Next.js runtime options (`reactStrictMode: true`, `poweredByHeader: false`, `outputFileTracingRoot`). | Secrets or hardcoded local machine paths. | Next.js CLI |
| `apps/web/postcss.config.mjs` | Additional config required by Tailwind CSS v4 to register `@tailwindcss/postcss`. | Application logic or runtime imports. | Next.js CSS pipeline |
| `apps/web/.env.example` | Documents public frontend environment variables (`NEXT_PUBLIC_*`). | Server-side secrets, tokens, or database credentials. | Local developers |
| `apps/web/app/layout.tsx` | Root HTML shell, page metadata, global CSS import, and accessible skip-to-content link. | Business logic, API secrets, or client state stores. | All App Router pages |
| `apps/web/app/page.tsx` | Minimal Phase 01 landing page presenting Twiggy Genie, foundation status, and planned architecture layers. | Fake chats, mock restaurant listings, or simulated orders. | Next.js `/` route |
| `apps/web/app/globals.css` | Tailwind CSS v4 entrypoint, semantic color/spacing CSS custom properties, base typography, and focus styles. | Component-specific spaghetti overrides. | `app/layout.tsx` |
| `apps/web/lib/utils.ts` | Shared lightweight frontend utility (`cn` class-name joiner). | Domain rules, fetch wrappers for unimplemented APIs, or heavy dependencies. | Future UI components |
| `apps/web/components/ui/` | Reserved empty directory for future reusable presentational UI components. | Unused placeholder components in Phase 01. | Future UI pages |
| `apps/web/public/` | Reserved empty directory for future static public assets (icons, images). | Secrets, dataset archives, or private user files. | Next.js static serving |

## Backend (`services/api/`)

| Path | Why It Exists & What It Owns | What Must Not Go Here | Depended On By |
|---|---|---|---|
| `services/api/pyproject.toml` | Declares project metadata, pinned Phase 01 runtime/dev dependencies, setuptools package filter, pytest, and ruff configs. | Future-phase dependencies (AI, MCP, DB, Redis). | `pip`, `pytest`, `ruff` |
| `services/api/.env.example` | Documents backend runtime and CORS configuration variables. | Real credentials or committed `.env` files. | Local developers |
| `services/api/app/__init__.py` | Minimal package marker for the FastAPI application package. | Side effects or runtime initialization logic. | Python import system |
| `services/api/app/core/__init__.py` | Minimal package marker for core infrastructure modules. | Domain/business logic. | Python import system |
| `services/api/app/core/config.py` | Typed `Settings` loaded via `pydantic-settings`, CORS origin parsing, production wildcard rejection, and cached `get_settings()`. | Hardcoded credentials, logging of secret values, or route handlers. | `app/main.py`, `tests/test_health.py` |
| `services/api/app/main.py` | FastAPI app factory (`create_app`), production OpenAPI disabling, narrow CORS middleware, and `GET /health` endpoint. | Business endpoints (restaurants, menus, carts, orders), global mutable user state. | Uvicorn (`app.main:app`), `tests/test_health.py` |
| `services/api/tests/test_health.py` | Real integration tests exercising `create_app`, `GET /health` via `TestClient`, unauthenticated access, and security validators. | Mocks replacing the endpoint under test. | `pytest` |

## Documentation, Data, and Scripts

| Path | Why It Exists & What It Owns | What Must Not Go Here | Depended On By |
|---|---|---|---|
| `data/README.md` | Records dataset inspection status, expected archive layout, provenance rules, untrusted-text guidance, and future ingestion plan. | Fabricated inspection results or modified raw data. | Future ingestion phase |
| `scripts/README.md` | Documents the reserved boundary and guidelines for future operational/seeding scripts. | Placeholder dummy scripts. | Developers |
| `docs/ARCHITECTURE.md` | Explains the three-component architecture, target request flow, boundaries, and implemented vs. planned matrix. | Unverified implementation claims. | Developers & reviewers |
| `docs/PROJECT_STRUCTURE.md` | Maps every directory and file to its single responsibility and dependency boundaries. | Undocumented orphan files. | Developers & reviewers |
| `docs/DEVELOPMENT_SETUP.md` | Provides exact, verified setup, run, test, build, and troubleshooting instructions. | Commands that don't match actual project files. | Developers |
| `docs/ARCHITECTURAL_DECISIONS.md` | Records ADRs separating current Phase 01 decisions from future architectural choices. | Undocumented rationale. | Developers & reviewers |
