"""Harden cross-user, cross-restaurant, and order/delivery lifecycle integrity.

Revision ID: 0002_integrity_hardening
Revises: 0001_initial_schema
Create Date: 2026-12-22 00:40:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_integrity_hardening"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_postgresql() -> bool:
    return op.get_context().dialect.name == "postgresql"


def upgrade() -> None:
    is_pg = _is_postgresql()

    # 1. Parent composite unique keys enabling composite FKs below.
    with op.batch_alter_table("addresses") as batch_op:
        batch_op.create_unique_constraint("uq_addresses_id_user", ["id", "user_id"])

    with op.batch_alter_table("dishes") as batch_op:
        batch_op.create_unique_constraint("uq_dishes_id_restaurant", ["id", "restaurant_id"])

    with op.batch_alter_table("carts") as batch_op:
        batch_op.create_unique_constraint("uq_carts_id_user", ["id", "user_id"])
        batch_op.create_unique_constraint("uq_carts_id_restaurant", ["id", "restaurant_id"])

    with op.batch_alter_table("order_confirmations") as batch_op:
        batch_op.create_unique_constraint("uq_order_confirmations_id_user", ["id", "user_id"])

    with op.batch_alter_table("orders") as batch_op:
        batch_op.create_unique_constraint("uq_orders_id_status", ["id", "status"])

    # 2. Prevent user_profiles.default_address_id from referencing another user's address.
    # PostgreSQL 15+ supports column-scoped ON DELETE SET NULL (default_address_id) so
    # deleting an address leaves user_id untouched; SQLite falls back to NO ACTION.
    profile_fk_ondelete = "SET NULL (default_address_id)" if is_pg else "NO ACTION"
    with op.batch_alter_table("user_profiles") as batch_op:
        batch_op.drop_constraint(
            "fk_user_profiles_default_address_id_addresses",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            "fk_user_profiles_default_address_user",
            "addresses",
            ["default_address_id", "user_id"],
            ["id", "user_id"],
            ondelete=profile_fk_ondelete,
        )

    # 3. Prevent order_confirmations from referencing another user's cart.
    with op.batch_alter_table("order_confirmations") as batch_op:
        batch_op.drop_constraint("fk_order_confirmations_cart_id_carts", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_order_confirmations_cart_user",
            "carts",
            ["cart_id", "user_id"],
            ["id", "user_id"],
            ondelete="RESTRICT",
        )

    # 4. Prevent orders from referencing another user's confirmation.
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint(
            "fk_orders_confirmation_id_order_confirmations",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            "fk_orders_confirmation_user",
            "order_confirmations",
            ["confirmation_id", "user_id"],
            ["id", "user_id"],
            ondelete="RESTRICT",
        )

    # 5. Prevent cart_items from referencing a dish belonging to a different restaurant.
    with op.batch_alter_table("cart_items") as batch_op:
        batch_op.add_column(sa.Column("restaurant_id", sa.String(length=32), nullable=True))

    # Backfill restaurant_id for any pre-existing cart_items rows before enforcing NOT NULL.
    op.execute(
        sa.text(
            "UPDATE cart_items SET restaurant_id = ("
            "SELECT carts.restaurant_id FROM carts WHERE carts.id = cart_items.cart_id"
            ") WHERE restaurant_id IS NULL"
        )
    )

    with op.batch_alter_table("cart_items") as batch_op:
        batch_op.alter_column(
            "restaurant_id",
            existing_type=sa.String(length=32),
            nullable=False,
        )
        batch_op.drop_constraint("fk_cart_items_cart_id_carts", type_="foreignkey")
        batch_op.drop_constraint("fk_cart_items_dish_id_dishes", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_cart_items_cart_restaurant",
            "carts",
            ["cart_id", "restaurant_id"],
            ["id", "restaurant_id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            "fk_cart_items_dish_restaurant",
            "dishes",
            ["dish_id", "restaurant_id"],
            ["id", "restaurant_id"],
            ondelete="RESTRICT",
        )

    # 6. Lock deliveries.status to authoritative orders.status via ON UPDATE CASCADE.
    with op.batch_alter_table("deliveries") as batch_op:
        batch_op.drop_constraint("fk_deliveries_order_id_orders", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_deliveries_order_status",
            "orders",
            ["order_id", "status"],
            ["id", "status"],
            ondelete="CASCADE",
            onupdate="CASCADE",
        )


def downgrade() -> None:
    with op.batch_alter_table("deliveries") as batch_op:
        batch_op.drop_constraint("fk_deliveries_order_status", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_deliveries_order_id_orders",
            "orders",
            ["order_id"],
            ["id"],
            ondelete="CASCADE",
        )

    with op.batch_alter_table("cart_items") as batch_op:
        batch_op.drop_constraint("fk_cart_items_dish_restaurant", type_="foreignkey")
        batch_op.drop_constraint("fk_cart_items_cart_restaurant", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_cart_items_cart_id_carts",
            "carts",
            ["cart_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            "fk_cart_items_dish_id_dishes",
            "dishes",
            ["dish_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.drop_column("restaurant_id")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("fk_orders_confirmation_user", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_orders_confirmation_id_order_confirmations",
            "order_confirmations",
            ["confirmation_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("order_confirmations") as batch_op:
        batch_op.drop_constraint("fk_order_confirmations_cart_user", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_order_confirmations_cart_id_carts",
            "carts",
            ["cart_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("user_profiles") as batch_op:
        batch_op.drop_constraint("fk_user_profiles_default_address_user", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_user_profiles_default_address_id_addresses",
            "addresses",
            ["default_address_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("uq_orders_id_status", type_="unique")

    with op.batch_alter_table("order_confirmations") as batch_op:
        batch_op.drop_constraint("uq_order_confirmations_id_user", type_="unique")

    with op.batch_alter_table("carts") as batch_op:
        batch_op.drop_constraint("uq_carts_id_restaurant", type_="unique")
        batch_op.drop_constraint("uq_carts_id_user", type_="unique")

    with op.batch_alter_table("dishes") as batch_op:
        batch_op.drop_constraint("uq_dishes_id_restaurant", type_="unique")

    with op.batch_alter_table("addresses") as batch_op:
        batch_op.drop_constraint("uq_addresses_id_user", type_="unique")
