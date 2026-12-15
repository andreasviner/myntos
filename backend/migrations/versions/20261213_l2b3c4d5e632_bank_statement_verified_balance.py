"""Add ``has_verified_balance`` boolean column to ``bank_statement``.

CSV bank exports do not always carry a running balance (``Saldo``) column, and
some PSD2 AIS syncs return transactions when the bank's balance endpoint is
temporarily unavailable. Marking whether ``opening_balance`` and
``closing_balance`` were actually reported and verified lets ``/avstemming/``
and bank-to-GL reconciliation ignore unverified placeholder ``0.00`` balances
while still surfacing all imported transactions and unmatched bank lines.

**What it infers:** every pre-existing ``bank_statement`` row receives
``has_verified_balance = true``, because prior statements came exclusively from
arithmetically verified ``camt.053`` files or PSD2 syncs that already populated
closing balances.

**What it refuses to guess:** whether a future CSV file without a balance column
has any particular closing balance; those rows store ``has_verified_balance = false``.

Revision ID: l2b3c4d5e632
Revises: k1a2b3c4d531
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "l2b3c4d5e632"
down_revision: str | Sequence[str] | None = "k1a2b3c4d531"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("bank_statement")
    if "has_verified_balance" not in existing:
        with op.batch_alter_table("bank_statement") as batch:
            batch.add_column(
                sa.Column(
                    "has_verified_balance",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.true(),
                )
            )


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    existing = set() if as_sql else _existing_columns("bank_statement")
    if as_sql or "has_verified_balance" in existing:
        with op.batch_alter_table("bank_statement") as batch:
            batch.drop_column("has_verified_balance")
