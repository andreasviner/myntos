"""Add targeted query indexes on ``gl_transaction`` and ``gl_transaction_line``.

Speeds up period-sliced ledger aggregations, Analyse charts/plots, ``sok``
queries, and customer/supplier rollups without adding denormalized total or
category columns that could drift from double-entry lines:

- ``ix_gl_transaction_journal_date`` on ``(journal_id, transaction_date)``
  filtered to posted vouchers (``posted_at IS NOT NULL``).
- ``ix_gl_transaction_line_account_tx`` on ``(account_id, transaction_pk)``
  for fast per-account and income/cost ``SUM(debit)`` / ``SUM(credit)``.
- ``ix_gl_transaction_line_party`` on ``(party_id, transaction_pk)`` filtered
  to lines carrying a party (``party_id IS NOT NULL``).

**What it infers:** nothing.

**What it refuses to guess:** nothing; indexes are derived strictly from
existing columns.

Revision ID: d4e5f6a7b874
Revises: c3d4e5f6a773
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b874"
down_revision: str | Sequence[str] | None = "c3d4e5f6a773"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_gl_transaction_journal_date",
        "gl_transaction",
        ["journal_id", "transaction_date"],
        sqlite_where=sa.text("posted_at IS NOT NULL"),
        postgresql_where=sa.text("posted_at IS NOT NULL"),
    )
    op.create_index(
        "ix_gl_transaction_line_account_tx",
        "gl_transaction_line",
        ["account_id", "transaction_pk"],
    )
    op.create_index(
        "ix_gl_transaction_line_party",
        "gl_transaction_line",
        ["party_id", "transaction_pk"],
        sqlite_where=sa.text("party_id IS NOT NULL"),
        postgresql_where=sa.text("party_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_gl_transaction_line_party", table_name="gl_transaction_line")
    op.drop_index("ix_gl_transaction_line_account_tx", table_name="gl_transaction_line")
    op.drop_index("ix_gl_transaction_journal_date", table_name="gl_transaction")
