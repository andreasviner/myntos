"""Keep the count list from every stocktake.

Creates ``lager_stock_count``: one row per stocktake (varetelling) with the day,
the warehouse, who counted, and each item with quantity, unit, value and how the
value was calculated (bokføringsforskriften § 6-1). Until now only the
differences were stored, as ``lager_stock_movement`` rows, so a count where
everything was right left no trace.

**What it infers:** nothing.

**What it refuses to guess:** lists for earlier counts. The movements say what
differed, not what else was counted or that a count without differences took
place, so no earlier list is made up.

Revision ID: b2c3d4e5f672
Revises: a1b2c3d4e571
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b2c3d4e5f672"
down_revision: str | Sequence[str] | None = "a1b2c3d4e571"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "lager_stock_count"
_INDEX = "ix_lager_count_company_date"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), nullable=True),
        sa.Column("warehouse_name", sa.String(160), nullable=False),
        sa.Column("counted_on", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column(
            "lines",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column("book_value_nok", sa.Numeric(38, 2), nullable=False),
        sa.Column("counted_value_nok", sa.Numeric(38, 2), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_lager_stock_count"),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name="fk_lager_count_company", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["warehouse_id"],
            ["lager_warehouse.id"],
            name="fk_lager_count_warehouse",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_lager_count_transaction",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_lager_count_created_by",
            ondelete="SET NULL",
        ),
    )
    op.create_index(_INDEX, _TABLE, ["company_id", "counted_on"])


def downgrade() -> None:
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_table(_TABLE)
