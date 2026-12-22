# Twiggy Genie — Database Entity-Relationship Diagram

This ERD reflects the exact Phase 03 schema defined in `services/api/app/db/models/` and `services/api/alembic/versions/0001_initial_schema.py`.

```mermaid
erDiagram
    users {
        uuid id PK
        varchar name
        varchar email UK
        varchar password_hash
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    addresses {
        uuid id PK
        uuid user_id FK
        varchar label
        varchar recipient_name
        varchar phone
        varchar line1
        varchar line2
        varchar landmark
        varchar city
        varchar state
        varchar country
        varchar pincode
        float lat
        float lng
        boolean is_default
        timestamptz created_at
        timestamptz updated_at
    }

    user_profiles {
        uuid id PK
        uuid user_id FK, UK
        varchar dietary_preference
        jsonb allergens
        varchar city
        numeric default_budget
        uuid default_address_id FK
        timestamptz created_at
        timestamptz updated_at
    }

    restaurants {
        varchar id PK
        varchar name
        varchar city
        varchar cuisine
        text description
        float lat
        float lng
        float rating
        varchar open_hours
        boolean is_open
        int price_band
        timestamptz created_at
        timestamptz updated_at
    }

    dishes {
        varchar id PK
        varchar restaurant_id FK
        varchar name
        varchar veg_type
        boolean jain_friendly
        int spice_level
        jsonb allergens
        numeric price
        int prep_minutes
        float rating
        timestamptz created_at
        timestamptz updated_at
    }

    carts {
        uuid id PK
        uuid user_id FK
        varchar restaurant_id FK
        varchar status
        int version
        timestamptz created_at
        timestamptz updated_at
    }

    cart_items {
        uuid id PK
        uuid cart_id FK
        varchar dish_id FK
        varchar restaurant_id FK
        int quantity
        numeric unit_price
        numeric item_subtotal
        timestamptz created_at
        timestamptz updated_at
    }

    order_confirmations {
        varchar id PK
        uuid user_id FK
        uuid cart_id FK
        int cart_version
        varchar token_hash UK
        numeric snapshot_subtotal
        numeric snapshot_delivery_fee
        numeric snapshot_tax_amount
        numeric snapshot_total_amount
        timestamptz created_at
        timestamptz expires_at
        timestamptz consumed_at
    }

    orders {
        varchar id PK
        uuid user_id FK
        varchar restaurant_id FK
        varchar confirmation_id FK, UK
        varchar status
        numeric subtotal
        numeric delivery_fee
        numeric tax_amount
        numeric total_amount
        varchar delivery_label
        varchar delivery_recipient_name
        varchar delivery_phone
        varchar delivery_line1
        varchar delivery_line2
        varchar delivery_landmark
        varchar delivery_city
        varchar delivery_state
        varchar delivery_pincode
        float delivery_lat
        float delivery_lng
        varchar cancellation_reason
        timestamptz created_at
        timestamptz updated_at
    }

    order_items {
        uuid id PK
        varchar order_id FK
        varchar dish_id FK
        varchar dish_name
        int quantity
        numeric unit_price
        numeric item_subtotal
    }

    deliveries {
        uuid id PK
        varchar order_id FK, UK
        varchar status
        int prep_minutes
        int travel_minutes
        int total_minutes
        timestamptz estimated_delivery_at
        timestamptz accepted_at
        timestamptz preparing_at
        timestamptz out_for_delivery_at
        timestamptz delivered_at
        timestamptz cancelled_at
        varchar note
        timestamptz created_at
        timestamptz updated_at
    }

    users ||--o| user_profiles : "has profile"
    users ||--o{ addresses : "owns"
    addresses ||--o| user_profiles : "default_address_id"
    restaurants ||--o{ dishes : "serves"
    users ||--o{ carts : "owns (max 1 ACTIVE)"
    restaurants ||--o{ carts : "scoped to"
    carts ||--o{ cart_items : "contains"
    dishes ||--o{ cart_items : "referenced by"
    users ||--o{ order_confirmations : "owns"
    carts ||--o{ order_confirmations : "snapshots"
    users ||--o{ orders : "places"
    restaurants ||--o{ orders : "fulfills"
    order_confirmations ||--|| orders : "authorizes (single-use)"
    orders ||--o{ order_items : "contains snapshots"
    dishes ||--o{ order_items : "optional origin (SET NULL)"
    orders ||--|| deliveries : "tracked by"
```

## Key Cardinality & Delete-Behavior Notes

- **`users -> addresses` / `user_profiles` / `carts` / `order_confirmations`:** `ON DELETE CASCADE`.
- **`addresses(id, user_id) -> user_profiles(default_address_id, user_id)`:** composite FK prevents cross-user default addresses. Uses PostgreSQL 15+ `ON DELETE SET NULL (default_address_id)` in migration `0002` (SQLite uses `ON DELETE NO ACTION`, paired with `UserRepository.delete_address_for_user()`).
- **`carts(id, user_id) -> order_confirmations(cart_id, user_id)`:** composite FK (`ON DELETE RESTRICT`) blocks confirming another user's cart.
- **`order_confirmations(id, user_id) -> orders(confirmation_id, user_id)`:** composite FK (`ON DELETE RESTRICT`) blocks consuming another user's confirmation.
- **`carts(id, restaurant_id) -> cart_items(cart_id, restaurant_id)`** (`ON DELETE CASCADE`) and **`dishes(id, restaurant_id) -> cart_items(dish_id, restaurant_id)`** (`ON DELETE RESTRICT`): dual composite FKs prevent cross-restaurant dishes in carts.
- **`orders(id, status) -> deliveries(order_id, status)`:** composite FK (`ON DELETE CASCADE ON UPDATE CASCADE`) makes `orders.status` the single authoritative lifecycle status and prevents status drift.
- **`users / restaurants -> orders`:** `ON DELETE RESTRICT` preserves order history and auditability.
- **`restaurants -> dishes` / `carts`:** `ON DELETE RESTRICT`.
- **`dishes -> order_items`:** `ON DELETE SET NULL` preserves historical `dish_name` / `unit_price` / `item_subtotal` snapshots if a dish is later removed.
- **`orders -> order_items`:** `ON DELETE CASCADE`.
- **Partial unique indexes (not expressible in ER notation):**
  - `uq_addresses_user_default`: at most one default address per user (`is_default = true`).
  - `uq_carts_user_active`: at most one `ACTIVE` cart per user (`status = 'ACTIVE'`).
- **Intentional non-unique column pair:** `dishes (restaurant_id, name)` has **no** uniqueness constraint due to 739 legitimate repeated dish names in the v1 dataset.
