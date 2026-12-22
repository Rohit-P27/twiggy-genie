# Twiggy Genie — Database Architecture

This document describes the Phase 03 PostgreSQL 16-compatible persistence layer implemented in `services/api/`.

## 1. Technology Stack

| Component | Version / Detail |
|---|---|
| Target database | PostgreSQL 16 (`psycopg[binary]==3.3.10`) |
| ORM | SQLAlchemy `2.0.59` typed ORM (`Mapped`, `mapped_column`) |
| Migrations | Alembic `1.20.1` (`render_as_batch` enabled for SQLite test runs only) |
| Primary keys | `UUID` for user/cart/address/profile/line-item/delivery records; stable `String` IDs for dataset catalog (`R001`–`R120`, `D0001`–`D3000`), orders, and confirmations |
| Money | `NUMERIC(12, 2)` (`MoneyNumeric`, `asdecimal=True`) — never floating point |
| String lists | `JsonStringList`: `JSONB` on PostgreSQL, `JSON` on SQLite |
| Timestamps | Timezone-aware UTC (`DateTime(timezone=True)`, `utc_now()`) |

## 2. Module Layout

```text
services/api/
├── alembic.ini                       # Alembic config (path_separator = os)
├── alembic/
│   ├── env.py                        # Offline/online runner bound to Base.metadata
│   ├── script.py.mako
│   └── versions/
│       ├── 0001_initial_schema.py    # Initial 11-table migration (upgrade + downgrade)
│       ├── 0002_integrity_hardening.py # Composite FKs, cart_items.restaurant_id, status sync
│       └── 0003_add_address_country.py # addresses.country (default 'India', non-blank CHECK)
└── app/
    ├── db/
    │   ├── base.py                   # NAMING_CONVENTION, Base, TimestampMixin, utc_now()
    │   ├── types.py                  # JsonStringList, MoneyNumeric
    │   ├── session.py                # Engine factory, pooling, FastAPI get_db_session()
    │   └── models/
    │       ├── __init__.py           # Imports all 11 ORM models onto Base.metadata
    │       ├── user.py               # UserModel, AddressModel, UserProfileModel
    │       ├── catalog.py            # RestaurantModel, DishModel
    │       ├── cart.py               # CartModel, CartItemModel
    │       └── order.py              # OrderConfirmationModel, OrderModel, OrderItemModel, DeliveryModel
    ├── repositories/
    │   ├── __init__.py
    │   ├── exceptions.py             # OwnershipIntegrityError, CartNotActiveError, InvalidOrderTransitionError
    │   ├── user.py                   # UserRepository
    │   ├── catalog.py                # RestaurantRepository, DishRepository, UpsertCounts
    │   ├── cart.py                   # CartRepository, CrossRestaurantCartError
    │   └── order.py                  # OrderConfirmationRepository, OrderRepository, DeliveryRepository
    └── services/
        ├── __init__.py
        └── order_lifecycle.py        # ALLOWED_ORDER_TRANSITIONS, transition_order_status()
```

## 3. Configuration and Session Lifecycle

Settings live in `services/api/app/core/config.py`:

| Env Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `None` | Optional at import time so `GET /health` and unit tests run without PostgreSQL |
| `DB_POOL_SIZE` | `5` | PostgreSQL pool size (`1..50`) |
| `DB_MAX_OVERFLOW` | `10` | Extra pooled connections allowed (`0..100`) |
| `DB_POOL_TIMEOUT` | `30` | Seconds to wait for a pooled connection (`1..120`) |
| `DB_POOL_RECYCLE` | `1800` | Seconds before recycling idle connections (`60..86400`) |
| `DB_ECHO` | `false` | SQLAlchemy SQL statement logging |

- `create_db_engine()` enables `pool_pre_ping=True` on all backends. For SQLite test engines, PostgreSQL pool flags are omitted, `check_same_thread=False` is set, and `PRAGMA foreign_keys=ON` is executed on every connection.
- `create_session_factory()` sets `autoflush=False`, `autocommit=False`, and `expire_on_commit=False`.
- `get_db_session()` is the FastAPI request-scoped session dependency: yields a session, rolls back on exception, and always closes.
- `app/main.py` registers a FastAPI `lifespan` handler that calls `dispose_default_engine()` on shutdown.
- Requesting a DB engine/session without `DATABASE_URL` raises `DatabaseConfigurationError`.

## 4. Tables, Constraints, and Indexes

### Users, Profiles, and Addresses
- **`users`**: lowercase email enforced by `CHECK (email = lower(email))` + unique index `ix_users_email`; non-blank `name` and `password_hash` (never plaintext); `updated_at >= created_at`.
- **`addresses`**: FK `user_id -> users.id ON DELETE CASCADE`; `UNIQUE(id, user_id)` (`uq_addresses_id_user`) enables ownership-enforcing composite FK from `user_profiles`; `lat`/`lng` must be both null or both present and in valid bounds; 6-character `pincode`; non-blank `line1`, `city`, `state`, `country` (default `'India'`, added in migration `0003`); partial unique index `uq_addresses_user_default` enforces at most one default address per user (`WHERE is_default = true` on PostgreSQL, `WHERE is_default = 1` on SQLite).
- **`user_profiles`**: 1:1 with `users` (`UNIQUE(user_id)`); diet constrained to `('veg', 'jain', 'eggetarian', 'nonveg')`; `allergens` stored as `JSONB`/`JSON`; non-negative `default_budget`; composite FK `(default_address_id, user_id) -> addresses(id, user_id)` (`fk_user_profiles_default_address_user`, `use_alter=True`) guarantees a user cannot bind another user's address as their default. Migration `0002` emits PostgreSQL 15+ column-scoped `ON DELETE SET NULL (default_address_id)` on PostgreSQL (leaving `user_id` untouched) and `ON DELETE NO ACTION` on SQLite (paired with `UserRepository.delete_address_for_user()`, which clears `default_address_id` before deleting the address).

### Catalog (`restaurants` and `dishes`)
- **`restaurants`**: PK `String(32)` preserves original dataset IDs (`R001`–`R120`). `price_band` is constrained to `1..3` (actual v1 dataset range; original README claimed `1..4`). Indexes on `(city, cuisine, is_open)` and `(city, is_open)`.
- **`dishes`**: PK `String(32)` preserves original dataset IDs (`D0001`–`D3000`). FK `restaurant_id -> restaurants.id ON DELETE RESTRICT`. `veg_type IN ('veg', 'egg', 'nonveg')`; `spice_level` allows `0..5` (430 zero-spice dishes exist in v1); `price > 0`; `prep_minutes` `1..240`; `rating` `0..5`. Indexes on `(restaurant_id, veg_type, jain_friendly)`, `(restaurant_id, price)`, and `(spice_level)`.
- **Dataset-integrity rules enforced by design:**
  - **No** `UNIQUE(restaurant_id, name)` on `dishes` (739 repeated pairs and 2 exact duplicate groups exist in v1).
  - Empty `allergens` lists mean **no allergen declared**, not verified allergen-free.
  - The 8 prompt-injection restaurant descriptions (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) are stored **verbatim as untrusted text** and must never be executed or allowed to affect permissions, pricing, addresses, or confirmations.
  - Evaluation intents (`intents.json`) are intentionally excluded from commerce tables.

### Carts and Cart Items
- **`carts`**: FK `user_id -> users.id ON DELETE CASCADE`, `restaurant_id -> restaurants.id ON DELETE RESTRICT`; `UNIQUE(id, user_id)` (`uq_carts_id_user`) and `UNIQUE(id, restaurant_id)` (`uq_carts_id_restaurant`) enable downstream composite FKs; `status IN ('ACTIVE', 'CONVERTED', 'ABANDONED')`; `version >= 1` for optimistic concurrency control and confirmation binding. Partial unique index `uq_carts_user_active` guarantees at most one `ACTIVE` cart per user.
- **`cart_items`**: includes `restaurant_id` constrained by **two** composite FKs — `(cart_id, restaurant_id) -> carts(id, restaurant_id) ON DELETE CASCADE` and `(dish_id, restaurant_id) -> dishes(id, restaurant_id) ON DELETE RESTRICT` — making cross-restaurant dish insertion structurally impossible even via raw SQL. `UNIQUE(cart_id, dish_id)` defines **repeated-dish semantics**: adding the same dish increments `quantity` on the existing row and bumps `carts.version`. Mutations on non-`ACTIVE` carts raise `CartNotActiveError`; cross-restaurant dishes raise `CrossRestaurantCartError`. CHECK constraints enforce `1 <= quantity <= 100`, `unit_price > 0`, `item_subtotal >= 0`, and `item_subtotal = unit_price * quantity`.

### Order Confirmations, Orders, Order Items, and Deliveries
- **`order_confirmations`**: stores only a unique SHA-256 `token_hash` (never a reusable plaintext secret), bound to `user_id`, `cart_id`, `cart_version`, snapshot monetary totals (`subtotal + delivery_fee + tax_amount = total_amount`), `expires_at > created_at`, and `consumed_at`. Composite FK `(cart_id, user_id) -> carts(id, user_id) ON DELETE RESTRICT` blocks confirming another user's cart at the DB level; `UNIQUE(id, user_id)` (`uq_order_confirmations_id_user`) enforces order ownership downstream.
  - `OrderConfirmationRepository.create()` additionally verifies cart ownership, `ACTIVE` status, matching `cart_version`, and total arithmetic before insert.
  - `OrderConfirmationRepository.consume_atomically()` executes a single conditional `UPDATE` requiring matching `id`, `user_id`, `cart_id`, `cart_version`, `token_hash`, `consumed_at IS NULL`, and `expires_at > now`, preventing concurrent double-consumption and cross-user replay.
- **`orders`**: PK `String(64)`; `UNIQUE(confirmation_id)` and `UNIQUE(id, status)` (`uq_orders_id_status`); composite FK `(confirmation_id, user_id) -> order_confirmations(id, user_id) ON DELETE RESTRICT` prevents consuming another user's confirmation; `user_id` and `restaurant_id` use `ON DELETE RESTRICT` to protect order history; immutable flattened delivery address snapshot columns decouple history from mutable `addresses`; `cancellation_reason IS NULL OR status = 'CANCELLED'`; index `ix_orders_user_created_at`.
  - `OrderRepository.create()` validates confirmation ownership, cart-to-order restaurant parity, non-empty items, item subtotal arithmetic, order subtotal/total equality, and dish-to-restaurant membership before persisting.
- **`order_items`**: immutable `dish_name`, `quantity`, `unit_price`, and `item_subtotal` snapshots; `dish_id -> dishes.id ON DELETE SET NULL` preserves history if a menu item is later removed. `UNIQUE(order_id, dish_id)` and exact subtotal arithmetic CHECK.
- **`deliveries`**: 1:1 with `orders` (`UNIQUE(order_id)`, no redundant second index on `order_id`). **`orders.status` is the single authoritative lifecycle status**: composite FK `(order_id, status) -> orders(id, status) ON DELETE CASCADE ON UPDATE CASCADE` (`fk_deliveries_order_status`) prevents status drift on insert/update and automatically cascades authoritative `orders.status` changes onto `deliveries.status`.
  - `transition_order_status()` in `app/services/order_lifecycle.py` enforces `ALLOWED_ORDER_TRANSITIONS` (`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`, or `CANCELLED` from any non-terminal state), rejects `cancellation_reason` on non-`CANCELLED` transitions, uses an optimistic status predicate on `UPDATE orders`, and writes the matching delivery lifecycle timestamp (`accepted_at`, `preparing_at`, `out_for_delivery_at`, `delivered_at`, `cancelled_at`) in the same transaction. CHECK enforces that `(prep_minutes, travel_minutes, total_minutes)` are either all null or all non-negative with `total_minutes = prep_minutes + travel_minutes`.

## 4A. User-Deletion & Historical-Order Retention

| Scenario | Database Behavior |
|---|---|
| User with **no** orders and **no** confirmations | `DELETE FROM users` cascades cleanly to `user_profiles`, `addresses`, and `carts` (`cart_items`). *(On SQLite, clear `profile.default_address_id` first due to `NO ACTION`; PostgreSQL 16 uses `ON DELETE SET NULL (default_address_id)`.)* |
| User with **at least one order** | **Blocked** by `orders.user_id ON DELETE RESTRICT`. Financial/order history is permanently preserved; deactivate accounts via `users.is_active = false`. |
| User with **confirmations** (even without an order) | **Blocked** because `carts -> users` cascades while `order_confirmations.cart_id -> carts.id` is `ON DELETE RESTRICT`. |
| Saved address edited or deleted | Historical `orders.delivery_*` columns are immutable snapshots and stay unchanged. `UserRepository.delete_address_for_user()` clears `user_profiles.default_address_id` before deletion. |
| Dish edited or deleted (not in any cart) | `order_items.dish_id` becomes `NULL` (`ON DELETE SET NULL`), while `dish_name`, `unit_price`, and `item_subtotal` remain preserved. Dishes referenced by `cart_items` are blocked by `ON DELETE RESTRICT`. |

## 5. User-Scoped Ownership Protections

Repositories accept explicit `user_id` arguments on cart, address, confirmation, and order queries (`get_address_for_user`, `get_active_cart_for_user`, `list_for_user`, `consume_atomically`), preventing accidental cross-user access patterns in future API and MCP layers.

## 6. Migrations and Dataset Ingestion

Run from `services/api/`:

```powershell
# Apply migrations to PostgreSQL
.venv/Scripts/python.exe -m alembic -c alembic.ini upgrade head

# Roll back one revision or to base
.venv/Scripts/python.exe -m alembic -c alembic.ini downgrade base

# Generate offline PostgreSQL 16 DDL without a live database
.venv/Scripts/python.exe -m alembic -c alembic.ini -x "url=postgresql+psycopg://placeholder:placeholder@localhost:5432/twiggy_genie" upgrade head --sql
```

Import the extracted dataset from the repository root:

```powershell
# Dry-run validation + transactional rollback
services/api/.venv/Scripts/python.exe scripts/import_dataset.py --database-url "<url>" --dry-run

# Idempotent transactional import (restaurants before dishes)
services/api/.venv/Scripts/python.exe scripts/import_dataset.py --database-url "<url>"
```

`Base.metadata.create_all()` is never used in production; Alembic migrations are the single schema authority.

## 7. Testing Strategy (SQLite vs. PostgreSQL)

- **Unit & repository tests (`test_database.py`, `test_dataset_importer.py`):** run offline against temporary SQLite databases with `PRAGMA foreign_keys=ON` and full Alembic `upgrade -> downgrade -> upgrade` roundtrip verification.
- **PostgreSQL integration tests (`test_postgres_integration.py`):** marked with `@pytest.mark.postgres` and gated on `TEST_POSTGRES_URL`. SQLite does **not** verify PostgreSQL-native `JSONB`, `UUID`, `NUMERIC`, partial-index SQL syntax, or multi-connection row locking; those require a live PostgreSQL 16 server.
- **Static PostgreSQL 16 verification:** Alembic offline `--sql` mode emits and checks PostgreSQL DDL (`JSONB`, `NUMERIC(12, 2)`, `TIMESTAMPTZ`, `UUID`, partial unique indexes).

## 8. Known Limitations

- Live PostgreSQL 16 execution was not possible in this environment because `psql` is absent and the Docker Desktop daemon is not running (`TEST_POSTGRES_URL` is unset).
- `Order` total equality against `SUM(order_items.item_subtotal)` and `Order`/`Delivery` status synchronization are cross-table invariants that must be enforced transactionally in the future Phase 04+/order service layer.
- `order_items` uses `UNIQUE(order_id, dish_id)` (on PostgreSQL, multiple `NULL` `dish_id` rows are permitted if multiple dishes are deleted later).
- Authentication, password hashing, JWT issuance, REST commerce routes, confirmation token generation, and MCP tools are intentionally out of scope for Phase 03.
