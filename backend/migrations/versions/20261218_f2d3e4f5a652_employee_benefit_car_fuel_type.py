"""Add ``employee_benefit.car_fuel_type`` for the enacted 2027 Norwegian firmabil model.

From 1 January 2027 (Prop. 1 LS 2026-2027 / Stortinget December 2026),
Norwegian company-car taxation switches from the progressive 30 % / 20 %
list-price bracket to a two-part model: a flat 20 % list-price component (with
the 75 % > 3-year reduction applied only to that component) plus a fixed annual
drivetrain surcharge (``elbil``, ``ladbar_hybrid``, ``diesel``, or ``bensin``).

**What it infers:** every existing row in ``employee_benefit`` receives
``NULL`` for ``car_fuel_type`` so historical 2025/2026 firmabil benefits and
non-car benefits remain untouched.

**What it refuses to guess:** never assigns a default drivetrain to existing
company-car rows on upgrade, because drivetrain changes annual taxable benefit
by up to 23 500 kr/year from 2027. On downgrade, refuses to drop
``car_fuel_type`` if any row has a non-null drivetrain stored.

Revision ID: f2d3e4f5a652
Revises: e1c2d3e4f551
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f2d3e4f5a652"
down_revision = "e1c2d3e4f551"
branch_labels = None
depends_on = None

_TABLE = "employee_benefit"
_COLUMN = "car_fuel_type"
_CHECK_NAME = "car_fuel_type"
_CHECK_EXPR = (
    "car_fuel_type IS NULL OR car_fuel_type IN ('elbil', 'ladbar_hybrid', 'diesel', 'bensin')"
)


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns(_TABLE)
    if _COLUMN not in cols:
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column(_COLUMN, sa.String(20), nullable=True))
            batch.create_check_constraint(_CHECK_NAME, _CHECK_EXPR)


def downgrade() -> None:
    cols = _existing_columns(_TABLE)
    if not op.get_context().as_sql and _COLUMN in cols:
        bind = op.get_bind()
        non_null_count = bind.execute(
            sa.text("SELECT COUNT(*) FROM employee_benefit WHERE car_fuel_type IS NOT NULL")
        ).scalar_one()
        if non_null_count:
            raise RuntimeError(
                f"Cannot downgrade f2d3e4f5a652: {non_null_count} employee_benefit row(s) store "
                "car_fuel_type values required for 2027+ company-car taxation."
            )
    if _COLUMN in cols or op.get_context().as_sql:
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_constraint(_CHECK_NAME, type_="check")
            batch.drop_column(_COLUMN)
