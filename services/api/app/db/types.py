"""Cross-dialect SQLAlchemy column types for PostgreSQL 16 and SQLite tests."""

from __future__ import annotations

from sqlalchemy import JSON, Numeric
from sqlalchemy.dialects import postgresql

# Uses native JSONB on PostgreSQL 16 and standard JSON on SQLite unit tests.
JsonStringList = JSON().with_variant(postgresql.JSONB(astext_type=None), "postgresql")

# Exact Decimal money representation: matches Pydantic max_digits=12, decimal_places=2.
MoneyNumeric = Numeric(precision=12, scale=2, asdecimal=True)
