# Twiggy Genie — Phase 13 Report: MCP Discovery Tools

**Date:** 2026-12-23  
**Branch:** `main`  
**Scope:** Two real, database-backed, read-only MCP tools (`search_restaurants`, `get_menu`) registered on the Phase 12 authenticated Streamable HTTP MCP server (`mcp==1.30.0`).  
**Phase boundary:** No cart, order, confirmation, conversational agent, or frontend functionality was added.

---

## 1. Tools Registered

`tools/list` exposes strictly these two tools, both annotated with `ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)`:

| Tool | Purpose | Required Inputs | Output Model |
| --- | --- | --- | --- |
| `search_restaurants` | Search, filter, sort, and paginate restaurants with Asia/Kolkata schedule availability. | None | `RestaurantListResponse` |
| `get_menu` | Retrieve a restaurant's paginated menu with dietary, Jain, spice, allergen-safety, price, rating, search, and sorting filters. | `restaurant_id` | `RestaurantMenuResponse` |

Neither tool accepts `user_id` or any identity override parameter.

---

## 2. Input Parameters & Defaults

### `search_restaurants`

| Parameter | Type / Constraints | Default | Notes |
| --- | --- | --- | --- |
| `city` | `str \| None` (`max_length=100`) | `None` | Case-insensitive city filter. |
| `cuisine` | `str \| None` (`max_length=100`) | `None` | Case-insensitive cuisine filter. |
| `search` | `str \| None` (`max_length=120`) | `None` | Substring match on name (SQL wildcards escaped in repository). |
| `min_rating` | `NonBoolFloat \| None` (`0.0–5.0`, finite) | `None` | Rejects booleans, `NaN`, and `Inf`. |
| `max_price_band` | `NonBoolInt \| None` (`1–3`) | `None` | Rejects booleans. |
| `operational_only` | `bool` | `False` | Filters `is_open == True`. |
| `open_now` | `bool` | `False` | Requires `is_open == True` and open in Asia/Kolkata (supports overnight schedules). |
| `sort_by` | `"rating" \| "name" \| "price_band"` | `"rating"` | Deterministic `id` tie-breaker. |
| `sort_order` | `"asc" \| "desc" \| None` | `None` | Defaults to `"desc"` for `rating`, `"asc"` otherwise. |
| `page` | `NonBoolInt` (`>= 1`) | `1` | One-based page index; rejects booleans. |
| `page_size` | `NonBoolInt` (`1–100`) | `20` | Bounded page size; rejects booleans. |

### `get_menu`

| Parameter | Type / Constraints | Default | Notes |
| --- | --- | --- | --- |
| `restaurant_id` | `str` (`1–32`, non-blank) | *(required)* | Must reference an existing restaurant. |
| `veg_type` | `"veg" \| "nonveg" \| "egg" \| None` | `None` | Exact classification (`egg` is not `veg`). |
| `jain_friendly` | `bool \| None` | `None` | Uses source `jain_friendly` flag. |
| `min_spice_level` | `NonBoolInt \| None` (`0–5`) | `None` | Rejects booleans. |
| `max_spice_level` | `NonBoolInt \| None` (`0–5`) | `None` | Must be `>= min_spice_level`. |
| `exclude_allergens` | `list[Allergen] \| None` | `None` | Canonical 7 allergens: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`. |
| `include_unknown_allergens` | `bool` | `False` | Explicit opt-in to retain unknown-allergen dishes when `exclude_allergens` is set. |
| `max_price` | `str \| None` (`max_length=32`) | `None` | Strictly parsed positive `Decimal` string (`<= 2` decimals, `<= 12` digits); rejects booleans, `NaN`, `Inf`. |
| `min_rating` | `NonBoolFloat \| None` (`0.0–5.0`, finite) | `None` | Rejects booleans, `NaN`, and `Inf`. |
| `search` | `str \| None` (`max_length=120`) | `None` | Substring match on dish name. |
| `sort_by` | `"price" \| "rating" \| "name" \| "spice_level"` | `"rating"` | Deterministic `id` tie-breaker. |
| `sort_order` | `"asc" \| "desc" \| None` | `None` | Defaults to `"desc"` for `rating`, `"asc"` otherwise. |
| `page` | `NonBoolInt` (`>= 1`) | `1` | One-based page index; rejects booleans. |
| `page_size` | `NonBoolInt` (`1–100`) | `20` | Bounded page size; rejects booleans. |

---

## 3. Output Structures & Service Reuse

- Both tools return the exact existing Pydantic v2 response models (`RestaurantListResponse`, `RestaurantMenuResponse`), serialized by FastMCP's `FuncMetadata.convert_result()` via `model_dump(mode="json", by_alias=True)`.
- Monetary values (`MenuDishResponse.price`, `AppliedMenuFilters.max_price`) serialize as exact decimal strings (e.g., `"120.50"`, `"199.95"`), avoiding float precision loss.
- Delegates directly to existing services/repositories with zero duplicated query or domain logic:
  - `discover_restaurants()` in `app.services.restaurant_service` → `RestaurantRepository` + `opening_hours.evaluate_availability()`.
  - `get_restaurant_menu()` in `app.services.menu_service` → `RestaurantRepository` + `DishRepository`.
- Shared runtime helpers (`open_request_session`, `resolve_current_time`, `SessionOverridesProvider`) live in `app.mcp.runtime` and reuse FastAPI's `get_db_session` and `get_current_time` overrides cleanly when present.

---

## 4. Authentication, Allergen Safety & Error Handling

- **Authentication:** Both tools remain behind `MCPAuthASGIApp` (JWT verified before DB acquisition; unauthenticated requests return `401` + `WWW-Authenticate: Bearer`) and additionally invoke `get_authenticated_mcp_user()` as defense-in-depth.
- **Prompt injection safety:** Restaurant descriptions are treated strictly as untrusted external data and preserved verbatim without interpretation. Server instructions and `search_restaurants`'s description explicitly mark descriptions as untrusted data.
- **Allergen safety:** Empty allergen lists (875 source dishes) are never treated as allergen-free. They carry `allergen_info_status="unknown"` and the neutral notice `"Allergen information not declared in source data; cannot confirm absence of allergens."` When `exclude_allergens` is active, unknown-allergen dishes are excluded by default unless `include_unknown_allergens=True` is explicitly passed.
- **Error handling:**
  - Nonexistent restaurant → `ToolError("Restaurant not found.")` (`isError=True`).
  - Blank `restaurant_id`, invalid `max_price`, non-finite `min_rating`, or `min_spice_level > max_spice_level` → safe `ToolError` message.
  - Unexpected service/DB errors are logged server-side and surfaced as generic `ToolError` messages without exposing credentials, SQL, or stack traces.

---

## 5. Example Official MCP Client Calls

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
        restaurants = await session.call_tool(
            "search_restaurants",
            {"city": "Bengaluru", "cuisine": "South Indian", "open_now": True},
        )
        print(restaurants.structuredContent)

        menu = await session.call_tool(
            "get_menu",
            {
                "restaurant_id": "R001",
                "veg_type": "veg",
                "exclude_allergens": ["dairy"],
                "max_price": "250.00",
            },
        )
        print(menu.structuredContent)


anyio.run(main)
```

---

## 6. Files Created & Modified

**Created:**
- `services/api/app/mcp/runtime.py`
- `services/api/app/mcp/tools/__init__.py`
- `services/api/app/mcp/tools/discovery.py`
- `services/api/tests/test_mcp_discovery.py`
- `docs/PHASE_13_REPORT.md`

**Modified:**
- `services/api/app/mcp/registry.py`
- `services/api/app/mcp/server.py`
- `services/api/app/main.py`
- `services/api/tests/test_mcp_foundation.py` (updated expected `tools/list` assertions from `[]` to `["get_menu", "search_restaurants"]`)

No database models or migrations were modified.

---

## 7. Verification Results

1. **Phase 13 targeted tests + Phase 12 regressions:**
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests/test_mcp_discovery.py services/api/tests/test_mcp_foundation.py`
   - Result: **`53 passed in 79.74s`** (`24` new discovery tests + `29` foundation/lifespan tests).
2. **Complete backend test suite:**
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests`
   - Result: **`322 passed, 12 skipped in 70.22s`**
   - Skips: 2 Windows symlink/junction tests in `test_dataset_extraction.py` and 10 PostgreSQL integration tests in `test_postgres_integration.py` (`TEST_POSTGRES_URL` is unset in this sandbox).
3. **Ruff lint & format (Phase 13 files):**
   - Result: **`All checks passed!`** and **`11 files already formatted`**.
   - Pre-existing untouched repo-wide finding: `services/api/tests/test_postgres_integration.py` still has duplicate `test_postgres_safety_engine_rollback_and_enforcement` definitions (lines 954, 1085, 1218) and two 101-character lines (1042, 1306).
4. **Dependency consistency:** `pip check` → `No broken requirements found.`
5. **Alembic head:** `0003_add_address_country (head)` (unchanged).
6. **Dataset validation:** `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`.
7. **Live Uvicorn probe (`127.0.0.1:18001`):**
   - `GET /health` → `200 {'status': 'ok', 'service': 'twiggy-genie-api'}`
   - `POST /mcp` (unauthenticated `tools/call search_restaurants`) → `401 Bearer {'detail': 'Could not validate credentials.'}`
8. **`git diff --check`:** Clean (exit `0`).

---

## 8. Known Limitations

- PostgreSQL 16 integration tests (`services/api/tests/test_postgres_integration.py`) were skipped in this sandbox because `TEST_POSTGRES_URL` is unset; re-run them against live PostgreSQL before committing.
- Pre-existing Ruff issues in `services/api/tests/test_postgres_integration.py` remain untouched outside Phase 13 scope.
- `get_menu` accepts `max_price` as a decimal string matching the REST API (preventing JSON float rounding); clients should pass e.g. `"250.00"`.
- Both tools are strictly read-only; cart and order MCP tools belong to Phases 14–16.
