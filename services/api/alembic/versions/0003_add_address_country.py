"""Add country column to addresses table with safe default for existing rows.

Revision ID: 0003_add_address_country
Revises: 0002_integrity_hardening
Create Date: 2026-12-22 22:40:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_add_address_country"
down_revision: str | Sequence[str] | None = "0002_integrity_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("addresses") as batch_op:
        batch_op.add_column(
            sa.Column(
                "country",
                sa.String(length=64),
                nullable=False,
                server_default="India",
            )
        )
        batch_op.create_check_constraint(
            "country_nonblank",
            "length(trim(country)) > 0",
        )


def downgrade() -> None:
    with op.batch_alter_table("addresses") as batch_op:
        batch_op.drop_constraint("country_nonblank", type_="check")
        batch_op.drop_column("country")
