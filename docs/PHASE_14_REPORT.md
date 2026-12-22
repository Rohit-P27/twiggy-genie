# Twiggy Genie — Phase 14 Report: MCP Cart Tools

**Date:** 2026-12-23  
**Branch:** `main`  
**Scope:** Five real, database-backed, authenticated MCP cart tools (`add_to_cart`, `view_cart`, `update_cart_item`, `remove_cart_item`, `clear_cart`) delegating directly to the Phase 09 Cart Engine and Phase 11 Safety Engine over the Phase 12 Streamable HTTP MCP server (`mcp==1.30.0`).  
**Phase boundary:** No order preview, confirmation, placement, tracking, cancellation, agent/LLM, frontend, or migration changes were introduced.

---

## 1. Tools Registered

`tools/list` now exposes 7 tools (2 Phase 13 discovery tools + 5 Phase 14 cart tools):

| Tool | Purpose | Required Inputs | Optional Inputs | Output Model | Annotations |
| --- | --- | --- | --- | --- | --- |
| `add_to_cart` | Add a dish to the active cart (or increment quantity if present). | `dish_id` (`DishId`), `quantity` (`Quantity`, 1–100) | `address_id` (`UUID \| None`) | `CartDetailResponse` | `readOnly=False`, `destructive=False`, `idempotent=False`, `openWorld=False` |
| `view_cart` | Retrieve the authenticated user's active cart (or `status='EMPTY'`). | None | `address_id` (`UUID \| None`) | `CartDetailResponse` | `readOnly=True`, `destructive=False`, `idempotent=True`, `openWorld=False` |
| `update_cart_item` | Set exact quantity of an existing cart item with full safety revalidation. | `dish_id` (`DishId`), `quantity` (`Quantity`, 1–100) | None | `CartDetailResponse` | `readOnly=False`, `destructive=False`, `idempotent=True`, `openWorld=False` |
| `remove_cart_item` | Remove a single dish from the active cart (returns error if missing). | `dish_id` (`DishId`) | None | `CartDetailResponse` | `readOnly=False`, `destructive=True`, `idempotent=False`, `openWorld=False` |
| `clear_cart` | Remove all items from the active cart while keeping it `ACTIVE`. | None | None | `CartDetailResponse` | `readOnly=False`, `destructive=True`, `idempotent=True`, `openWorld=False` |

None of the cart tools accept `user_id`, `price`, `unit_price`, `subtotal`, or `item_subtotal`.

---

## 2. Architecture & Service Reuse

```
MCP Streamable HTTP request
  → MCPAuthASGIApp (JWT verified before DB session acquisition)
  → AuthenticatedMCPUser (scope["state"]["mcp_user"] / ContextVar)
  → app.mcp.tools.cart (get_authenticated_mcp_user())
  → app.services.cart_service (FOR UPDATE OF carts + Phase 11 safety + Phase 08 ETA)
  → CartRepository / DishRepository / RestaurantRepository / UserRepository
  → CartDetailResponse (serialized via model_dump(mode="json") — exact Decimal strings)
```

- Shared runtime helpers (`open_request_session`, `resolve_current_time`) from Phase 13 (`app/mcp/runtime.py`) are reused without modification.
- Reuses existing `DishId` (`^D\d{4,}$`) and `Quantity` (non-boolean integer `1–100`) domain types from `app/domain/types.py`.
- Reuses exact Phase 09 versioning semantics: creating a new cart starts at `version=1` and adding the first item increments it to `version=2`; no-op quantity updates leave `version` unchanged; clearing items preserves `ACTIVE` status and increments `version`.
- Reuses Phase 08 delivery ETA integration when a valid user-owned address is selected.

---

## 3. Security & Atomic Failure Fix

- **Authentication:** Unauthenticated requests return HTTP `401` with `WWW-Authenticate: Bearer` without touching the DB pool. All five tools also call `get_authenticated_mcp_user()` directly as defense-in-depth.
- **Ownership & no-oracle isolation:** Every query and mutation is scoped to `user.user_id`. Cross-user and unknown `address_id` values both return the identical generic `ToolError("Address not found.")`. User A cannot view, update, remove, or clear User B's cart.
- **Compatibility fix in `app/services/cart_service.py`:** `test_cross_user_address_and_cart_isolation` discovered that `add_cart_item()` previously committed a new cart item *before* `_build_cart_response()` validated caller-supplied `address_id` ownership, leaving a persisted item when returning `AddressNotFoundError`. Added a pre-mutation `_resolve_address()` check in `add_cart_item()` whenever `address_id is not None` so invalid or cross-user `address_id` calls fail atomically with zero partial DB state for both REST and MCP. Verified by both `test_cross_user_address_and_cart_isolation` and existing `test_cart.py` (all 5 passed).
- **Safety enforcement:** Dietary violations, allergen violations, unknown-allergen declarations (fail-closed), and budget violations are rejected by `evaluate_cart_safety()` inside the transaction and rolled back cleanly.
- **Error sanitization:** Expected domain/safety errors return clear `ToolError` messages; unexpected exceptions are logged server-side and returned as `"Cart service is temporarily unavailable."` without leaking SQL, stack traces, or credentials.

---

## 4. Example Official MCP Client Usage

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
        await session.initialize()
        added = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        print(added.structuredContent)
        cart = await session.call_tool("view_cart", {})
        print(cart.structuredContent)
        updated = await session.call_tool("update_cart_item", {"dish_id": "D0001", "quantity": 3})
        print(updated.structuredContent)
        removed = await session.call_tool("remove_cart_item", {"dish_id": "D0001"})
        print(removed.structuredContent)
        cleared = await session.call_tool("clear_cart", {})
        print(cleared.structuredContent)


anyio.run(main)
```

---

## 5. Files Created & Modified

**Created:**
- `services/api/app/mcp/tools/cart.py`
- `services/api/tests/test_mcp_cart.py`
- `docs/PHASE_14_REPORT.md`

**Modified:**
- `services/api/app/mcp/tools/__init__.py`
- `services/api/app/mcp/registry.py`
- `services/api/app/mcp/server.py`
- `services/api/app/services/cart_service.py` (pre-mutation `address_id` ownership validation for atomic failure)
- `services/api/tests/test_mcp_foundation.py` (updated expected `tools/list` assertions to all 7 tools)
- `services/api/tests/test_mcp_discovery.py` (updated expected `tools/list` assertion to all 7 tools)

No database models or migrations were modified.

---

## 6. Verification Results

1. **Complete backend suite (includes Phase 14, Phase 13, Phase 12, and Phase 09):**
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests`
   - Result: **`336 passed, 12 skipped in 80.69s`**
   - Breakdown for MCP & cart:
     - `test_mcp_cart.py`: **14 passed** (schemas/annotations, full lifecycle, Decimal strings, version progression, diet/allergen/unknown-allergen/budget rejections, closed/cross-restaurant/missing dish rejections, rollback checks, invalid input matrix, cross-user address/cart isolation, live official MCP client concurrent Alice/Bob calls)
     - `test_mcp_discovery.py`: **24 passed**
     - `test_mcp_foundation.py`: **29 passed**
     - `test_cart.py`: **5 passed**
   - Skips: 2 Windows symlink/junction tests in `test_dataset_extraction.py` and 10 PostgreSQL integration tests in `test_postgres_integration.py` (`TEST_POSTGRES_URL` is unset in this sandbox).
2. **PostgreSQL integration tests:** **Skipped** (`TEST_POSTGRES_URL=UNSET` in this sandbox). Re-run against live PostgreSQL before committing.
3. **Ruff lint & format (Phase 14 files):** **`All checks passed!`** and **`13 files already formatted`**.
   - Pre-existing untouched repo-wide finding: `services/api/tests/test_postgres_integration.py` still contains duplicate `test_postgres_safety_engine_rollback_and_enforcement` definitions (lines 954, 1085, 1218) and two 101-character lines (1042, 1306).
4. **Dependency consistency:** `pip check` → `No broken requirements found.`
5. **Alembic head:** `0003_add_address_country (head)` (unchanged).
6. **Dataset validation:** `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`.
7. **Live Uvicorn probe (`127.0.0.1:18002`):**
   - `GET /health` → `200 {'status': 'ok', 'service': 'twiggy-genie-api'}`
   - `POST /mcp` (unauthenticated `tools/call view_cart`) → `401 Bearer {'detail': 'Could not validate credentials.'}`
8. **`git diff --check`:** Clean (exit `0`).

---

## 7. Known Limitations

- PostgreSQL 16 integration tests (`services/api/tests/test_postgres_integration.py`) were skipped in this sandbox because `TEST_POSTGRES_URL` is unset.
- Pre-existing Ruff issues in `services/api/tests/test_postgres_integration.py` remain untouched outside Phase 14 scope.
- Order preview, confirmation, placement, tracking, and cancellation tools are intentionally not implemented until Phases 15–16.
