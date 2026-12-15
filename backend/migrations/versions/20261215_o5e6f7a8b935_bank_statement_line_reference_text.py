"""Widen bank_statement_line.bank_reference from VARCHAR(128) to TEXT.

Open Banking / PSD2 aggregators (such as ZTL Payment for SpareBank 1 accounts)
issue opaque encrypted ``enc!!`` transaction identifiers that exceed 128
characters. Truncating ``bank_reference`` to 128 characters broke live
``GET /api/v2/accounts/{accountId}/entries/{transactionId}/details`` lookups
(HTTP 400 "Failed to get transaction details").

**What it infers:** every existing value in ``bank_statement_line.bank_reference``
is preserved verbatim; widening ``VARCHAR(128)`` to ``TEXT`` is lossless and
metadata-only on PostgreSQL and lossless on SQLite. Previously truncated PSD2
rows self-heal on re-sync or from their archived ``ztl-v2`` statement snapshot.

**What it refuses to guess:** on downgrade, how to shorten any stored
``bank_reference`` that exceeds 128 characters. Downgrade raises if any row in
``bank_statement_line`` has ``LENGTH(bank_reference) > 128``.

Revision ID: o5e6f7a8b935
Revises: n4d5e6f7a834
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "o5e6f7a8b935"
down_revision: str | Sequence[str] | None = "n4d5e6f7a834"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("bank_statement_line") as batch:
        batch.alter_column(
            "bank_reference",
            existing_type=sa.String(length=128),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    oversized = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM bank_statement_line "
            "WHERE bank_reference IS NOT NULL AND LENGTH(bank_reference) > 128"
        )
    ).scalar()
    if oversized:
        raise RuntimeError(
            "Cannot narrow bank_statement_line.bank_reference back to VARCHAR(128): "
            f"{oversized} row(s) exceed 128 characters."
        )

    with op.batch_alter_table("bank_statement_line") as batch:
        batch.alter_column(
            "bank_reference",
            existing_type=sa.Text(),
            type_=sa.String(length=128),
            existing_nullable=True,
        )
