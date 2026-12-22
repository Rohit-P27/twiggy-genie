# Twiggy Genie — Phase 15 Report: Confirmation Engine

**Date:** 2026-12-23  
**Branch:** `main`  
**Scope:** Reusable, transactional, single-use, snapshot-bound order confirmation engine (`app/services/confirmation_service.py`) establishing the security boundary between order preview and order placement.  
**Phase boundary:** No MCP order preview/placement/tracking/cancellation tools, no unrestricted REST order-placement route, no agent/LLM flow, no frontend UI, and no database migrations were added.

---

## 1. Confirmation Lifecycle & Sequence

```mermaid
sequenceDiagram
    participant U as User (Future Phase 16)
    participant CS as confirmation_service
    participant SE as safety_service
    participant DB as PostgreSQL (order_confirmations / orders)
    participant OS as order_service.create_order_from_cart

    U->>CS: preview_order(user_id, address_id)
    CS->>DB: Lock user + active cart (FOR UPDATE)
    CS->>SE: evaluate_order_safety(...)
    alt Safety violation (diet / allergen / unknown / budget)
        SE-->>CS: SafetyViolationError
        CS-->>U: Rejected (no confirmation created)
    else Total > INR 2,000.00
        SE-->>CS: requires_additional_confirmation=True
        CS-->>U: OrderPreviewApiResponse (order_placed=False, confirmation_id=None)
    else Eligible (<= INR 2,000.00)
        CS->>DB: Insert OrderConfirmationModel (CNF-..., SHA-256 snapshot hash, TTL=5m)
        CS-->>U: OrderPreviewApiResponse (order_placed=False, confirmation_id, expires_at)
    end
    Note over U,CS: Explicit user approval required before placement
    U->>CS: confirm_and_place_order(user_id, address_id, confirmation_id)
    CS->>DB: Lock user + confirmation + active cart (FOR UPDATE)
    CS->>CS: Verify ownership, unconsumed, unexpired, cart_version, SHA-256 snapshot hash
    CS->>SE: Re-evaluate order safety & INR 2,000 threshold
    CS->>OS: create_order_from_cart(..., expected_token_hash=token_hash)
    OS->>DB: Conditional UPDATE consumed_at (single-use) + INSERT order + delivery + CONVERT cart
    OS-->>U: OrderDetailApiResponse (atomic commit; rollback restores confirmation on any error)
```

---

## 2. Confirmation ID, Snapshot Binding & Expiration

- **Schema / migrations:** Reuses the existing Phase 03 `order_confirmations` table and constraints (`uq_order_confirmations_id_user`, `fk_order_confirmations_cart_user`, `ix_order_confirmations_token_hash`, `total_matches`, `expires_after_created`, `orders.confirmation_id` `UNIQUE`). **Zero database migrations needed.**
- **Confirmation ID generation:** `CNF-{secrets.token_urlsafe(18)}` (144 bits of cryptographic entropy; matches `^CNF-[A-Za-z0-9_-]{8,64}$`).
- **Canonical snapshot binding (`token_hash`):** `compute_confirmation_snapshot_hash()` computes a deterministic SHA-256 digest over:
  - `confirmation_id` (guarantees unique `token_hash` per preview even on unchanged carts)
  - `user_id`, `cart_id`, `cart_version`
  - `restaurant_id`, `restaurant_name`
  - Full delivery address snapshot (`id`, `label`, `recipient_name`, `phone`, `line1`, `line2`, `landmark`, `city`, `state`, `pincode`, `country`, `lat`, `lng`)
  - Sorted line items (`dish_id`, `dish_name`, `quantity`, exact `unit_price`, exact `item_subtotal`)
  - Exact monetary totals (`subtotal`, `delivery_fee`, `tax_amount`, `total_amount`)
  - Safety context (`diet`, sorted `excluded_allergens`, `requires_additional_confirmation`)
- **Comparison:** Uses `hmac.compare_digest(expected_hash, confirmation.token_hash)` on consumption.
- **Expiration policy:** Configurable via `ORDER_CONFIRMATION_TTL_MINUTES` (default **`5` minutes**, bounds `1–60`) in `app/core/config.py` and `.env.example`. All comparisons use timezone-aware UTC timestamps.

---

## 3. High-Value Order Protection (`> INR 2,000.00`)

- Standard `preview_order()` preserves `ADDITIONAL_CONFIRMATION_REQUIRED` from Phase 11 without creating or issuing any confirmation row:
  - Returns `OrderPreviewApiResponse` with `order_placed=False`, `requires_additional_confirmation=True`, `confirmation_id=None`, `expires_at=None`, and an explicit `additional_confirmation_reason`.
- `confirm_and_place_order()` re-runs `evaluate_order_safety()` before consuming any confirmation and raises `AdditionalConfirmationRequiredError` even if a confirmation row exists manually in the database.
- Restaurant descriptions (including prompt-injection instructions attempting to auto-confirm orders above INR 2,000) are never interpreted as consent.

---

## 4. Transactional & Concurrency Guarantees

- **PostgreSQL row locking:** `lock_user_for_update()`, `get_by_id_for_user_for_update()` (new `FOR UPDATE` helper on `OrderConfirmationRepository`), and `get_active_for_user_for_update()` (`FOR UPDATE OF carts`).
- **Single-use atomic consumption:** `OrderConfirmationRepository.consume_atomically()` runs a conditional `UPDATE ... WHERE id=? AND user_id=? AND cart_id=? AND cart_version=? AND token_hash=? AND consumed_at IS NULL AND expires_at > ?` inside the exact same transaction as `create_order_from_cart()`, creating the order, creating the delivery row, and transitioning the cart to `CONVERTED`.
- **SQLAlchemy compatibility fix:** Added `execution_options(synchronize_session="fetch")` on `consume_atomically()` after testing exposed SQLAlchemy's in-memory `evaluate` comparator raising `TypeError: can't compare offset-naive and offset-aware datetimes` on SQLite identity maps.
- **Deterministic timestamp fix:** Added optional `created_at` parameter to `OrderConfirmationRepository.create()` so `created_at` matches the reference timestamp `ts` on initial `INSERT` (preserving `expires_after_created`).
- **Defense-in-depth:** `orders.confirmation_id` carries a DB `UNIQUE` constraint so concurrent requests can never create two orders for the same confirmation even without row locks (confirmed on SQLite threads too, where the second thread raises `OrderConflictError`).

---

## 5. Files Created & Modified

**Created:**
- `services/api/app/services/confirmation_service.py`
- `services/api/tests/test_confirmation_service.py`
- `docs/PHASE_15_REPORT.md`

**Modified:**
- `services/api/app/core/config.py` (`order_confirmation_ttl_minutes`, default `5`)
- `services/api/.env.example` (`ORDER_CONFIRMATION_TTL_MINUTES=5`)
- `services/api/app/repositories/order.py` (`get_by_id_for_user_for_update`, optional `created_at` on `create()`, `synchronize_session="fetch"` on `consume_atomically()`)
- `services/api/app/schemas/order.py` (`OrderPreviewApiResponse` with `order_placed: Literal[False]`, Decimal invariants, and high-value guard validator)
- `services/api/app/services/order_service.py` (optional `expected_token_hash` parameter on `create_order_from_cart()` to atomically consume confirmation in the same transaction; 100% backward compatible with Phase 10/11 callers)
- `services/api/tests/test_postgres_integration.py` (appended `test_postgres_confirmation_engine_concurrency_and_snapshot()`)

No database migrations were added.

---

## 6. Verification Results

1. **Targeted Phase 15, Order, and Safety suites:**
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests/test_confirmation_service.py services/api/tests/test_orders.py services/api/tests/test_safety_engine.py`
   - Result: **`22 passed in 14.89s`** (`12` new confirmation tests + `5` order tests + `5` safety tests).
2. **Full backend suite** (run immediately prior to catching `OrderConflictError` in the SQLite concurrency worker):
   - Command: `services/api/.venv/Scripts/pytest.exe -v services/api/tests`
   - Result: **`347 passed, 12 skipped, 1 failed in 86.54s`** — the sole failure was the test worker not catching `OrderConflictError` when `UNIQUE constraint failed: orders.confirmation_id` cleanly rejected the concurrent second thread (`CREATED` count was `1`, DB order count was `1`). Fixed the worker's `except` clause and re-ran `test_confirmation_service.py`, `test_orders.py`, and `test_safety_engine.py` → **`22 passed in 14.89s`**.
3. **PostgreSQL 16 integration tests:** **Skipped** in this sandbox (`TEST_POSTGRES_URL=UNSET`). Includes the new `test_postgres_confirmation_engine_concurrency_and_snapshot()` alongside the 10 existing tests (11 total). **Must be run against live PostgreSQL 16 to verify row-level locking under PostgreSQL semantics.**
4. **Ruff lint & format (Phase 15 files):** **`All checks passed!`** and **`6 files already formatted`**.
   - `tests/test_postgres_integration.py` has zero new Ruff issues (only the exact 4 pre-existing Phase 11 findings at lines 1042, 1085, 1218, 1306).
5. **Dependency consistency:** `pip check` → `No broken requirements found.`
6. **Alembic head:** `0003_add_address_country (head)` (unchanged).
7. **Dataset validation:** `PASSED_WITH_WARNINGS: errors=0 | warnings=14 | coverage_limitations=16 | prompt_injections=8`.
8. **Live Uvicorn probe (`127.0.0.1:18003`):**
   - `GET /health` → `200 {'status': 'ok', 'service': 'twiggy-genie-api'}`
   - `POST /mcp` (unauthenticated `tools/list`) → `401 Bearer {'detail': 'Could not validate credentials.'}`
9. **`git diff --check`:** Clean (exit `0`).

---

## 7. Known Limitations

- PostgreSQL 16 integration tests (`11` total including the new Phase 15 concurrency test) were skipped because `TEST_POSTGRES_URL` is unset in this sandbox. Concurrency guarantees should only be considered fully PostgreSQL-verified after running `pytest -v services/api/tests/test_postgres_integration.py` with `TEST_POSTGRES_URL` configured.
- The separate explicit consent mechanism for orders strictly exceeding INR 2,000 is intentionally **not** auto-granted by standard preview or MCP calls; Phase 16+ / frontend UX will define explicit out-of-band user approval.
- MCP order preview, placement, tracking, and cancellation tools are intentionally deferred to Phase 16.
