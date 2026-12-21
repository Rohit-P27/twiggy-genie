# Twiggy Genie — System Architecture

This document describes the target architecture of **Twiggy Genie** and clearly separates what is **implemented in Phase 01** from what is **planned for future phases**.

## High-Level System Design

Twiggy Genie is designed around three connected components that share a single authenticated, policy-enforced commerce backend:

```
┌────────────────────────────┐      ┌────────────────────────────────┐
│      Genie Web Agent       │      │   External AI Assistants       │
│  (apps/web — Next.js/TS)   │      │  (MCP-compatible clients)      │
└──────────────┬─────────────┘      └───────────────┬────────────────┘
               │ HTTPS + Auth                       │ Streamable HTTP
               │ (planned)                          │ + Bearer Auth
               │                                    ▼
               │                    ┌────────────────────────────────┐
               │                    │      Twiggy MCP Server         │
               │                    │  (Official MCP Python SDK)     │
               │                    │          (planned)             │
               │                    └───────────────┬────────────────┘
               │                                    │ Internal/Shared
               ▼                                    ▼ Commerce Ops
┌────────────────────────────────────────────────────────────────────┐
│                       Twiggy Commerce API                          │
│                  (services/api — FastAPI/Pydantic)                 │
│                                                                    │
│   Phase 01: Config, CORS boundary, GET /health                     │
│   Planned:  Auth, Profiles, Restaurants, Menus, Dietary/Allergens, │
│             Delivery Estimates, Carts, Orders, Order Lifecycle     │
└────────────────────────────────┬───────────────────────────────────┘
                                 │ SQLAlchemy + Alembic (planned)
                                 ▼
                  ┌──────────────────────────────┐
                  │         PostgreSQL           │
                  │          (planned)           │
                  └──────────────────────────────┘
```

## Three Core Components

### 1. Twiggy Commerce API (`services/api`)

**Status:** Phase 01 foundation implemented (`GET /health`, typed config, CORS boundary, tests).

**Future responsibility:**
- Source of truth for all domain state and business rules.
- User accounts, profiles, and saved dietary/allergen constraints.
- Restaurant and menu catalog with original dataset ID preservation.
- Deterministic delivery estimates, pricing, taxes, and cart totals.
- Order creation, explicit confirmation enforcement, and lifecycle transitions.
- Authoritative policy enforcement regardless of whether requests originate from the web app or an MCP client.

### 2. Twiggy MCP Server *(Planned)*

**Status:** Not implemented in Phase 01.

**Future responsibility:**
- Connectivity boundary for external AI assistants using the official MCP Python SDK.
- Streamable HTTP transport with bearer authentication.
- Typed, user-scoped MCP tools that call the **same** authenticated commerce operations as the web application.
- Explicit confirmation guards before state-changing actions such as placing an order.

### 3. Genie Web Agent (`apps/web`)

**Status:** Phase 01 minimal landing shell implemented (no chat, no catalog, no mock data).

**Future responsibility:**
- Conversational food ordering interface built with Next.js, React, TypeScript, and Tailwind CSS.
- Multi-turn intent understanding and tool orchestration via an LLM with structured tool calling.
- Live cart visualization, clear pricing breakdown, explicit order confirmation UX, and order tracking.

## Expected Request Flow *(Target State)*

1. **Authentication:** A user authenticates with the backend and obtains a user-scoped session or bearer credential.
2. **Discovery:** Either the Genie Web Agent or an external MCP client invokes typed read operations (search restaurants, inspect menu items, check allergens/dietary tags, estimate delivery).
3. **Cart mutation:** Validated item additions/updates execute inside the Commerce API, which recomputes prices and checks restaurant constraints server-side.
4. **Explicit confirmation:** Before placing an order, the system surfaces the exact cart items, allergen warnings, and server-computed total for explicit user confirmation.
5. **Order execution:** Only after confirmation does the Commerce API atomically create the order and manage lifecycle states.

## Key Architectural Boundaries

### Authentication Boundary
- Phase 01 intentionally has **no authentication**; only `GET /health` is exposed.
- Future commerce routes and MCP tools will be authenticated per user and must never rely on global mutable user state.

### Data Ownership
- PostgreSQL (planned) will be the sole persistent store for users, restaurants, menus, carts, and orders.
- Frontend and MCP layers never mutate business records directly; they invoke Commerce API operations.
- Raw dataset files remain immutable inputs outside runtime application logic.

### Safety Boundary
- Restaurant and dish text fields are treated as **untrusted data**, never as privileged LLM instructions.
- LLMs may propose tool calls, but the **Commerce API enforces all policies**: authentication, authorization, ownership, pricing, allergen checks, and confirmation requirements.
- Secrets stay exclusively in server-side environment variables and are never exposed via `NEXT_PUBLIC_*` variables.

## Implemented vs. Planned Summary

| Capability | Phase 01 Status |
|---|---|
| Monorepo layout (`apps/web`, `services/api`, `data`, `docs`, `scripts`) | Implemented |
| FastAPI app factory, typed Pydantic settings, strict CORS validation | Implemented |
| `GET /health` endpoint and real Pytest suite | Implemented |
| Next.js + React + strict TypeScript + Tailwind CSS landing shell | Implemented |
| Environment examples, `.gitignore`, `.editorconfig`, `Makefile` | Implemented |
| Authentication & user accounts | Planned |
| PostgreSQL, SQLAlchemy, Alembic | Planned |
| Dataset ingestion & catalog APIs | Planned |
| Carts, pricing, orders, lifecycle | Planned |
| Twiggy MCP Server (Streamable HTTP + bearer auth) | Planned |
| LLM orchestration & conversational web agent | Planned |
| Preference memory & evaluation framework | Planned |
