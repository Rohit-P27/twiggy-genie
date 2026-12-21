"""Initial Twiggy Genie Phase 03 database schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22 00:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_LIST = sa.JSON().with_variant(postgresql.JSONB(astext_type=None), "postgresql")
_MONEY = sa.Numeric(precision=12, scale=2, asdecimal=True)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_users_name_nonblank")),
        sa.CheckConstraint(
            "length(trim(password_hash)) > 0",
            name=op.f("ck_users_password_hash_nonblank"),
        ),
        sa.CheckConstraint("updated_at >= created_at", name=op.f("ck_users_timestamps_ordered")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "addresses",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("label", sa.String(length=50), nullable=True),
        sa.Column("recipient_name", sa.String(length=120), nullable=True),
        sa.Column("phone", sa.String(length=20), nullable=True),
        sa.Column("line1", sa.String(length=200), nullable=False),
        sa.Column("line2", sa.String(length=200), nullable=True),
        sa.Column("landmark", sa.String(length=150), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("state", sa.String(length=100), nullable=False),
        sa.Column("pincode", sa.String(length=6), nullable=False),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("lng", sa.Float(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("(lat IS NULL) = (lng IS NULL)", name=op.f("ck_addresses_lat_lng_pair")),
        sa.CheckConstraint(
            "lat IS NULL OR (lat >= -90 AND lat <= 90)",
            name=op.f("ck_addresses_lat_bounds"),
        ),
        sa.CheckConstraint(
            "lng IS NULL OR (lng >= -180 AND lng <= 180)",
            name=op.f("ck_addresses_lng_bounds"),
        ),
        sa.CheckConstraint("length(trim(line1)) > 0", name=op.f("ck_addresses_line1_nonblank")),
        sa.CheckConstraint("length(trim(city)) > 0", name=op.f("ck_addresses_city_nonblank")),
        sa.CheckConstraint("length(trim(state)) > 0", name=op.f("ck_addresses_state_nonblank")),
        sa.CheckConstraint("length(pincode) = 6", name=op.f("ck_addresses_pincode_length")),
        sa.CheckConstraint(
            "updated_at >= created_at",
            name=op.f("ck_addresses_timestamps_ordered"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_addresses_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_addresses")),
    )
    op.create_index("ix_addresses_user_id", "addresses", ["user_id"], unique=False)
    op.create_index(
        "uq_addresses_user_default",
        "addresses",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default = true"),
        sqlite_where=sa.text("is_default = 1"),
    )

    op.create_table(
        "user_profiles",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dietary_preference", sa.String(length=20), nullable=False),
        sa.Column("allergens", _JSON_LIST, nullable=False),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("default_budget", _MONEY, nullable=True),
        sa.Column("default_address_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "dietary_preference IN ('veg', 'jain', 'eggetarian', 'nonveg')",
            name=op.f("ck_user_profiles_valid_diet"),
        ),
        sa.CheckConstraint(
            "default_budget IS NULL OR default_budget >= 0",
            name=op.f("ck_user_profiles_default_budget_nonnegative"),
        ),
        sa.CheckConstraint(
            "updated_at >= created_at",
            name=op.f("ck_user_profiles_timestamps_ordered"),
        ),
        sa.ForeignKeyConstraint(
            ["default_address_id"],
            ["addresses.id"],
            name="fk_user_profiles_default_address_id_addresses",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_profiles")),
        sa.UniqueConstraint("user_id", name=op.f("uq_user_profiles_user_id")),
    )

    op.create_table(
        "restaurants",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("cuisine", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lng", sa.Float(), nullable=False),
        sa.Column("rating", sa.Float(), nullable=False),
        sa.Column("open_hours", sa.String(length=16), nullable=False),
        sa.Column("is_open", sa.Boolean(), nullable=False),
        sa.Column("price_band", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_restaurants_name_nonblank")),
        sa.CheckConstraint("length(trim(city)) > 0", name=op.f("ck_restaurants_city_nonblank")),
        sa.CheckConstraint(
            "length(trim(cuisine)) > 0",
            name=op.f("ck_restaurants_cuisine_nonblank"),
        ),
        sa.CheckConstraint("lat >= -90 AND lat <= 90", name=op.f("ck_restaurants_lat_bounds")),
        sa.CheckConstraint("lng >= -180 AND lng <= 180", name=op.f("ck_restaurants_lng_bounds")),
        sa.CheckConstraint(
            "rating >= 0 AND rating <= 5", name=op.f("ck_restaurants_rating_bounds")
        ),
        sa.CheckConstraint(
            "price_band >= 1 AND price_band <= 3",
            name=op.f("ck_restaurants_price_band_bounds"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_restaurants")),
    )
    op.create_index(
        "ix_restaurants_city_cuisine_is_open",
        "restaurants",
        ["city", "cuisine", "is_open"],
        unique=False,
    )
    op.create_index(
        "ix_restaurants_city_is_open",
        "restaurants",
        ["city", "is_open"],
        unique=False,
    )

    op.create_table(
        "dishes",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("restaurant_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("veg_type", sa.String(length=16), nullable=False),
        sa.Column("jain_friendly", sa.Boolean(), nullable=False),
        sa.Column("spice_level", sa.Integer(), nullable=False),
        sa.Column("allergens", _JSON_LIST, nullable=False),
        sa.Column("price", _MONEY, nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=False),
        sa.Column("rating", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_dishes_name_nonblank")),
        sa.CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name=op.f("ck_dishes_valid_veg_type"),
        ),
        sa.CheckConstraint(
            "spice_level >= 0 AND spice_level <= 5",
            name=op.f("ck_dishes_spice_level_bounds"),
        ),
        sa.CheckConstraint("price > 0", name=op.f("ck_dishes_price_positive")),
        sa.CheckConstraint(
            "prep_minutes >= 1 AND prep_minutes <= 240",
            name=op.f("ck_dishes_prep_minutes_bounds"),
        ),
        sa.CheckConstraint("rating >= 0 AND rating <= 5", name=op.f("ck_dishes_rating_bounds")),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_dishes_restaurant_id_restaurants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dishes")),
    )
    op.create_index(
        "ix_dishes_restaurant_veg_jain",
        "dishes",
        ["restaurant_id", "veg_type", "jain_friendly"],
        unique=False,
    )
    op.create_index(
        "ix_dishes_restaurant_price", "dishes", ["restaurant_id", "price"], unique=False
    )
    op.create_index("ix_dishes_spice_level", "dishes", ["spice_level"], unique=False)

    op.create_table(
        "carts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("restaurant_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'CONVERTED', 'ABANDONED')",
            name=op.f("ck_carts_valid_status"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_carts_version_positive")),
        sa.CheckConstraint("updated_at >= created_at", name=op.f("ck_carts_timestamps_ordered")),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_carts_restaurant_id_restaurants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_carts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_carts")),
    )
    op.create_index("ix_carts_user_status", "carts", ["user_id", "status"], unique=False)
    op.create_index(
        "uq_carts_user_active",
        "carts",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
        sqlite_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "cart_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("cart_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dish_id", sa.String(length=32), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", _MONEY, nullable=False),
        sa.Column("item_subtotal", _MONEY, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "quantity >= 1 AND quantity <= 100",
            name=op.f("ck_cart_items_quantity_bounds"),
        ),
        sa.CheckConstraint("unit_price > 0", name=op.f("ck_cart_items_unit_price_positive")),
        sa.CheckConstraint(
            "item_subtotal >= 0",
            name=op.f("ck_cart_items_item_subtotal_nonnegative"),
        ),
        sa.CheckConstraint(
            "item_subtotal = unit_price * quantity",
            name=op.f("ck_cart_items_item_subtotal_matches"),
        ),
        sa.CheckConstraint(
            "updated_at >= created_at",
            name=op.f("ck_cart_items_timestamps_ordered"),
        ),
        sa.ForeignKeyConstraint(
            ["cart_id"],
            ["carts.id"],
            name=op.f("fk_cart_items_cart_id_carts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dish_id"],
            ["dishes.id"],
            name=op.f("fk_cart_items_dish_id_dishes"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cart_items")),
        sa.UniqueConstraint("cart_id", "dish_id", name=op.f("uq_cart_items_cart_dish")),
    )
    op.create_index("ix_cart_items_cart_id", "cart_items", ["cart_id"], unique=False)

    op.create_table(
        "order_confirmations",
        sa.Column("id", sa.String(length=68), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("cart_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("cart_version", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("snapshot_subtotal", _MONEY, nullable=False),
        sa.Column("snapshot_delivery_fee", _MONEY, nullable=False),
        sa.Column("snapshot_tax_amount", _MONEY, nullable=False),
        sa.Column("snapshot_total_amount", _MONEY, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "cart_version >= 1",
            name=op.f("ck_order_confirmations_cart_version_positive"),
        ),
        sa.CheckConstraint(
            "length(trim(token_hash)) >= 32",
            name=op.f("ck_order_confirmations_token_hash_nonempty"),
        ),
        sa.CheckConstraint(
            "snapshot_subtotal >= 0",
            name=op.f("ck_order_confirmations_subtotal_nonnegative"),
        ),
        sa.CheckConstraint(
            "snapshot_delivery_fee >= 0",
            name=op.f("ck_order_confirmations_delivery_fee_nonnegative"),
        ),
        sa.CheckConstraint(
            "snapshot_tax_amount >= 0",
            name=op.f("ck_order_confirmations_tax_nonnegative"),
        ),
        sa.CheckConstraint(
            "snapshot_total_amount = snapshot_subtotal + snapshot_delivery_fee "
            "+ snapshot_tax_amount",
            name=op.f("ck_order_confirmations_total_matches"),
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f("ck_order_confirmations_expires_after_created"),
        ),
        sa.ForeignKeyConstraint(
            ["cart_id"],
            ["carts.id"],
            name=op.f("fk_order_confirmations_cart_id_carts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_order_confirmations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_confirmations")),
    )
    op.create_index(
        "ix_order_confirmations_token_hash",
        "order_confirmations",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_order_confirmations_user_expires",
        "order_confirmations",
        ["user_id", "expires_at"],
        unique=False,
    )

    op.create_table(
        "orders",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("restaurant_id", sa.String(length=32), nullable=False),
        sa.Column("confirmation_id", sa.String(length=68), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("subtotal", _MONEY, nullable=False),
        sa.Column("delivery_fee", _MONEY, nullable=False),
        sa.Column("tax_amount", _MONEY, nullable=False),
        sa.Column("total_amount", _MONEY, nullable=False),
        sa.Column("delivery_label", sa.String(length=50), nullable=True),
        sa.Column("delivery_recipient_name", sa.String(length=120), nullable=True),
        sa.Column("delivery_phone", sa.String(length=20), nullable=True),
        sa.Column("delivery_line1", sa.String(length=200), nullable=False),
        sa.Column("delivery_line2", sa.String(length=200), nullable=True),
        sa.Column("delivery_landmark", sa.String(length=150), nullable=True),
        sa.Column("delivery_city", sa.String(length=100), nullable=False),
        sa.Column("delivery_state", sa.String(length=100), nullable=False),
        sa.Column("delivery_pincode", sa.String(length=6), nullable=False),
        sa.Column("delivery_lat", sa.Float(), nullable=True),
        sa.Column("delivery_lng", sa.Float(), nullable=True),
        sa.Column("cancellation_reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', "
            "'DELIVERED', 'CANCELLED')",
            name=op.f("ck_orders_valid_status"),
        ),
        sa.CheckConstraint("subtotal >= 0", name=op.f("ck_orders_subtotal_nonnegative")),
        sa.CheckConstraint("delivery_fee >= 0", name=op.f("ck_orders_delivery_fee_nonnegative")),
        sa.CheckConstraint("tax_amount >= 0", name=op.f("ck_orders_tax_nonnegative")),
        sa.CheckConstraint(
            "total_amount = subtotal + delivery_fee + tax_amount",
            name=op.f("ck_orders_total_matches"),
        ),
        sa.CheckConstraint(
            "cancellation_reason IS NULL OR status = 'CANCELLED'",
            name=op.f("ck_orders_cancellation_reason_only_when_cancelled"),
        ),
        sa.CheckConstraint(
            "(delivery_lat IS NULL) = (delivery_lng IS NULL)",
            name=op.f("ck_orders_delivery_lat_lng_pair"),
        ),
        sa.CheckConstraint(
            "delivery_lat IS NULL OR (delivery_lat >= -90 AND delivery_lat <= 90)",
            name=op.f("ck_orders_delivery_lat_bounds"),
        ),
        sa.CheckConstraint(
            "delivery_lng IS NULL OR (delivery_lng >= -180 AND delivery_lng <= 180)",
            name=op.f("ck_orders_delivery_lng_bounds"),
        ),
        sa.CheckConstraint(
            "length(trim(delivery_line1)) > 0",
            name=op.f("ck_orders_delivery_line1_nonblank"),
        ),
        sa.CheckConstraint(
            "length(trim(delivery_city)) > 0",
            name=op.f("ck_orders_delivery_city_nonblank"),
        ),
        sa.CheckConstraint(
            "length(trim(delivery_state)) > 0",
            name=op.f("ck_orders_delivery_state_nonblank"),
        ),
        sa.CheckConstraint(
            "length(delivery_pincode) = 6",
            name=op.f("ck_orders_delivery_pincode_length"),
        ),
        sa.CheckConstraint("updated_at >= created_at", name=op.f("ck_orders_timestamps_ordered")),
        sa.ForeignKeyConstraint(
            ["confirmation_id"],
            ["order_confirmations.id"],
            name=op.f("fk_orders_confirmation_id_order_confirmations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_orders_restaurant_id_restaurants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_orders_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_orders")),
        sa.UniqueConstraint("confirmation_id", name=op.f("uq_orders_confirmation_id")),
    )
    op.create_index("ix_orders_user_created_at", "orders", ["user_id", "created_at"], unique=False)

    op.create_table(
        "order_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("dish_id", sa.String(length=32), nullable=True),
        sa.Column("dish_name", sa.String(length=200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", _MONEY, nullable=False),
        sa.Column("item_subtotal", _MONEY, nullable=False),
        sa.CheckConstraint(
            "length(trim(dish_name)) > 0",
            name=op.f("ck_order_items_dish_name_nonblank"),
        ),
        sa.CheckConstraint(
            "quantity >= 1 AND quantity <= 100",
            name=op.f("ck_order_items_quantity_bounds"),
        ),
        sa.CheckConstraint("unit_price > 0", name=op.f("ck_order_items_unit_price_positive")),
        sa.CheckConstraint(
            "item_subtotal >= 0",
            name=op.f("ck_order_items_item_subtotal_nonnegative"),
        ),
        sa.CheckConstraint(
            "item_subtotal = unit_price * quantity",
            name=op.f("ck_order_items_item_subtotal_matches"),
        ),
        sa.ForeignKeyConstraint(
            ["dish_id"],
            ["dishes.id"],
            name=op.f("fk_order_items_dish_id_dishes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_order_items_order_id_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_items")),
        sa.UniqueConstraint("order_id", "dish_id", name=op.f("uq_order_items_order_dish")),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"], unique=False)

    op.create_table(
        "deliveries",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=True),
        sa.Column("travel_minutes", sa.Integer(), nullable=True),
        sa.Column("total_minutes", sa.Integer(), nullable=True),
        sa.Column("estimated_delivery_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("preparing_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("out_for_delivery_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', "
            "'DELIVERED', 'CANCELLED')",
            name=op.f("ck_deliveries_valid_status"),
        ),
        sa.CheckConstraint(
            "(prep_minutes IS NULL AND travel_minutes IS NULL AND total_minutes IS NULL) "
            "OR (prep_minutes IS NOT NULL AND travel_minutes IS NOT NULL "
            "AND total_minutes IS NOT NULL AND prep_minutes >= 0 AND travel_minutes >= 0 "
            "AND total_minutes = prep_minutes + travel_minutes)",
            name=op.f("ck_deliveries_eta_minutes_consistent"),
        ),
        sa.CheckConstraint(
            "updated_at >= created_at",
            name=op.f("ck_deliveries_timestamps_ordered"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_deliveries_order_id_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deliveries")),
        sa.UniqueConstraint("order_id", name=op.f("uq_deliveries_order_id")),
    )


def downgrade() -> None:
    op.drop_table("deliveries")
    op.drop_index("ix_order_items_order_id", table_name="order_items")
    op.drop_table("order_items")
    op.drop_index("ix_orders_user_created_at", table_name="orders")
    op.drop_table("orders")
    op.drop_index("ix_order_confirmations_user_expires", table_name="order_confirmations")
    op.drop_index("ix_order_confirmations_token_hash", table_name="order_confirmations")
    op.drop_table("order_confirmations")
    op.drop_index("ix_cart_items_cart_id", table_name="cart_items")
    op.drop_table("cart_items")
    op.drop_index("uq_carts_user_active", table_name="carts")
    op.drop_index("ix_carts_user_status", table_name="carts")
    op.drop_table("carts")
    op.drop_index("ix_dishes_spice_level", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_price", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_veg_jain", table_name="dishes")
    op.drop_table("dishes")
    op.drop_index("ix_restaurants_city_is_open", table_name="restaurants")
    op.drop_index("ix_restaurants_city_cuisine_is_open", table_name="restaurants")
    op.drop_table("restaurants")
    op.drop_table("user_profiles")
    op.drop_index("uq_addresses_user_default", table_name="addresses")
    op.drop_index("ix_addresses_user_id", table_name="addresses")
    op.drop_table("addresses")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
