# Twiggy Genie — Phase 12 Report: MCP Foundation

**Date:** 2026-12-23  
**Branch:** `main`  
**Scope:** Infrastructure foundation only — official MCP Python SDK, remote Streamable HTTP transport at `/mcp`, per-user JWT bearer authentication, request-scoped user identity propagation, empty `tools/list`, tests, and documentation.  
**Phase boundary:** No commerce tools, placeholder tools, mock tools, resources, prompts, OAuth server, LLM agent, or frontend changes were introduced.

---

## 1. Official MCP SDK Selected

- **Package:** `mcp==1.30.0` (pinned in `services/api/pyproject.toml`).
- **Transport:** Official Streamable HTTP via `mcp.server.fastmcp.FastMCP` and `StreamableHTTPSessionManager` (deprecated HTTP+SSE transport is not used).
- **Client verification:** Verified with `mcp.client.streamable_http.streamable_http_client` and `mcp.ClientSession` against a live local Uvicorn server.
- **Dependency check:** `python -m pip check` reports `No broken requirements found.`

> **Note:** Installing `mcp==1.30.0` resolved `httpx==0.29.0` transitively alongside the existing dev dependency `httpx2==2.18.1`. No dependency conflicts or pytest deprecation warnings were observed.

---

## 2. Architecture & File Breakdown

| File | Responsibility |
| --- | --- |
| `services/api/app/mcp/__init__.py` | Public exports for the MCP foundation package. |
| `services/api/app/mcp/context.py` | Immutable `AuthenticatedMCPUser` dataclass, `MCPAuthenticationError`, async-safe `ContextVar`, and `get_authenticated_mcp_user()` helper reading both the task-local `ContextVar` and Starlette `request.state["mcp_user"]`. |
| `services/api/app/mcp/auth.py` | Strict RFC 6750 bearer header parser (`parse_bearer_token`), DB-free JWT verification (`verify_mcp_bearer_token` reusing `app.core.security.decode_access_token`), active DB user lookup (`resolve_active_mcp_user` reusing `UserRepository.get_by_id`), and safe `401`/`500` JSON responses. |
| `services/api/app/mcp/registry.py` | Central `register_tools(mcp_server)` hook — intentionally empty in Phase 12 so `tools/list` returns `[]`. |
| `services/api/app/mcp/server.py` | `create_mcp_server(settings)` (Streamable HTTP, `stateless_http=True`, `json_response=True`, DNS rebinding protection) and `MCPAuthASGIApp` enforcing bearer auth on every HTTP request before delegating to `session_manager.handle_request()`. |
| `services/api/app/core/config.py` | Typed `MCP_*` settings (`mcp_enabled`, `mcp_path`, `mcp_stateless_http`, `mcp_json_response`, `mcp_allowed_hosts`, `mcp_allowed_origins`) with validation preventing malformed paths and wildcard `MCP_ALLOWED_HOSTS="*"` in staging/production. |
| `services/api/app/main.py` | Starts `mcp_server.session_manager.run()` inside FastAPI `lifespan`, registers `/mcp` and `/mcp/` directly as ASGI routes (avoiding unauthenticated `307` redirects), and updates CORS headers (`Accept`, `Mcp-Session-Id`, `MCP-Protocol-Version`, `expose_headers=["Mcp-Session-Id"]`). |
| `services/api/.env.example` | Documents `MCP_*` environment variables with safe defaults and no secrets. |
| `services/api/tests/test_mcp_foundation.py` | 28 automated tests covering protocol handshake, official MCP client connectivity, auth rejection matrix, method/path bypass resistance, DNS rebinding protection, DB-pool protection, concurrent user isolation, and configuration validation. |

---

## 3. Transport & Session Mode Decision

- **Mode:** `stateless_http=True` with `json_response=True` at `/mcp`.
- **Rationale:**
  - Every HTTP request carries its own `Authorization: Bearer <jwt>` credential and resolves the active database user fresh per request.
  - Eliminates cross-request or cross-session user identity leakage.
  - Requires no shared session store across worker processes.
- **Task-group identity propagation:** `StreamableHTTPSessionManager._handle_stateless_request()` spawns per-request server tasks in its lifespan `anyio` task group, so child tasks inherit lifespan `ContextVar` values rather than caller `ContextVar` values. To handle this safely with zero global state, `MCPAuthASGIApp` copies `scope["state"]` per request and stores the verified `AuthenticatedMCPUser` under `scope["state"]["mcp_user"]`. `StreamableHTTPServerTransport` attaches that Starlette `Request` to `ServerMessageMetadata`, allowing `get_authenticated_mcp_user()` to recover the verified caller reliably across task-group boundaries.

---

## 4. Security Controls

1. **Reuses Phase 04 authentication:** Calls `app.core.security.decode_access_token()` (HS256 pinned, strict `sub`/`iat`/`exp`/`iss`/`aud` validation) and `UserRepository.get_by_id()` checking `user.is_active`. No duplicate JWT or password logic exists.
2. **JWT verification before DB acquisition:** `MCPAuthASGIApp` validates the bearer header and cryptographic JWT signature *before* opening a database session, preventing unauthenticated traffic from consuming pool connections and ensuring unauthenticated probes return `401` even if `DATABASE_URL` is absent.
3. **Strict header handling:** Accepts exactly one `Authorization: Bearer <token>` header; rejects missing, blank, `Basic`, multi-part, and duplicate `Authorization` headers with `401` + `WWW-Authenticate: Bearer`.
4. **No method or trailing-slash bypass:** Both `/mcp` and `/mcp/` are registered directly as ASGI routes handling `GET`, `POST`, `DELETE` (and `HEAD` via Starlette), all enforcing auth before reaching the MCP transport.
5. **No token leakage:** Raw tokens and headers are never logged or returned in error payloads (verified via `caplog`).
6. **DNS rebinding protection:** `TransportSecuritySettings(enable_dns_rebinding_protection=True)` rejects disallowed `Host` (`421`) and `Origin` (`403`) headers. `MCP_ALLOWED_ORIGINS` defaults to `CORS_ALLOWED_ORIGINS`.
7. **Tool-level authority rule:** Future tools (Phases 13–16) must call `get_authenticated_mcp_user()` and ignore any client-supplied `user_id` argument or metadata. Verified with an isolated test-only tool under concurrent requests from two distinct users.
8. **Empty tool surface:** Production `tools/list` returns `[]`.

---

## 5. Configuration Reference

| Variable | Default | Notes |
| --- | --- | --- |
| `MCP_ENABLED` | `true` | Set `false` to disable `/mcp` routes while keeping REST API and `/health` active. |
| `MCP_PATH` | `/mcp` | Must begin with `/`, have no trailing slash, and contain no `//`. |
| `MCP_STATELESS_HTTP` | `true` | Per-request stateless Streamable HTTP mode. |
| `MCP_JSON_RESPONSE` | `true` | Returns JSON-RPC responses directly over HTTP POST. |
| `MCP_ALLOWED_HOSTS` | `127.0.0.1:*,localhost:*` | Add public hostnames in production; `*` is rejected in staging/production. |
| `MCP_ALLOWED_ORIGINS` | *(defaults to `CORS_ALLOWED_ORIGINS`)* | Comma-separated Origin allowlist for browser-based MCP clients. |

---

## 6. Local MCP Client Connection Example

Start the API server locally (with your own `.env` containing `DATABASE_URL` and `JWT_SECRET_KEY`), obtain a JWT via `POST /api/auth/login`, and connect using the official MCP Python SDK:

```python
import anyio
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    headers = {"Authorization": "Bearer <BEARER_TOKEN>"}
    async with (
        httpx.AsyncClient(headers=headers, timeout=10.0) as http_client,
        streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http_client) as (
            read_stream,
            write_stream,
            _get_session_id,
        ),
        ClientSession(read_stream, write_stream) as session,
    ):
        init = await session.initialize()
        tools = await session.list_tools()
        print(init.serverInfo.name, init.protocolVersion, tools.tools)


anyio.run(main)
```

Expected output in Phase 12: server name `Twiggy Genie`, negotiated protocol version, and `[]` tools.

---

## 7. Verification Results

1. **Phase 12 MCP test suite** (after moving JWT verification before DB acquisition):
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests/test_mcp_foundation.py`
   - Result: **`28 passed in 12.84s`**
2. **Full backend pytest suite** (run immediately before the 1-test addition confirming DB-pool bypass on unauthenticated requests):
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests`
   - Result: **`296 passed, 12 skipped in 55.26s`**
   - Skips: 2 Windows symlink/junction tests in `test_dataset_extraction.py` and 10 PostgreSQL integration tests in `test_postgres_integration.py` (`TEST_POSTGRES_URL` is unset in this sandbox).
3. **Ruff lint & format (Phase 12 files):**
   - Command: `ruff check app/mcp app/main.py app/core/config.py tests/test_mcp_foundation.py` and `ruff format --line-length 100 --check ...`
   - Result: **`All checks passed!`** and **`8 files already formatted`**
4. **Repository-wide Ruff note (pre-existing, out of scope):**
   - Running Ruff across the entire repo flagged pre-existing issues only in untouched `services/api/tests/test_postgres_integration.py` (duplicate `test_postgres_safety_engine_rollback_and_enforcement` definitions at lines 954, 1085, 1218 and two 101-character lines at 1042 and 1306). Left untouched to preserve Phase 12 scope.
5. **Dependency consistency:** `pip check` → `No broken requirements found.`
6. **Alembic head:** `0003_add_address_country (head)` (unchanged; no migration needed for Phase 12).
7. **Dataset validation:** `scripts/validate_dataset.py` → `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`
8. **Live Uvicorn probe (`127.0.0.1:18000`):**
   - `GET /health` → `200 {'status': 'ok', 'service': 'twiggy-genie-api'}`
   - `POST /mcp` (unauthenticated) → `401` (`WWW-Authenticate: Bearer`) `{'detail': 'Could not validate credentials.'}`
   - `GET /mcp` (unauthenticated) → `401` (`WWW-Authenticate: Bearer`) `{'detail': 'Could not validate credentials.'}`

---

## 8. Remaining Limitations & Next Phase

- PostgreSQL 16 integration tests (`services/api/tests/test_postgres_integration.py`) were skipped in this sandbox because `TEST_POSTGRES_URL` is unset; re-run them against live PostgreSQL before committing.
- Pre-existing Ruff lint/format issues in `services/api/tests/test_postgres_integration.py` remain unfixed outside Phase 12 scope.
- `services/api/app/mcp/registry.py` intentionally registers zero tools. Phase 13 will register `search_restaurants` and `get_menu` backed by the existing catalog services.
