"""Add ais_only flag on bank_onboarding for optional AIS-only registration.

Adds ``bank_onboarding.ais_only`` (boolean, default ``false``) so companies that
explicitly opt into Account Information Services only (balances and statement
sync without direct outgoing payments) via ZTL's ``POST /onboarding/registration``
are distinguished from full AIS + PIS onboardings (``POST /onboarding``), and can
still upgrade to full bank integration later.

**What it infers:** every pre-existing ``bank_onboarding`` row gets
``ais_only = false`` because prior versions of Myntos only initiated full
AIS + PIS onboarding via ``POST /onboarding``.

**What it refuses to guess:** nothing.

Revision ID: f6b7c8d9e026
Revises: e5a6b7c8d925
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6b7c8d9e026"
down_revision: str | Sequence[str] | None = "e5a6b7c8d925"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _column_exists(table: str, column: str) -> bool:
    if op.get_context().as_sql:
        return False
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    if not _column_exists("bank_onboarding", "ais_only"):
        op.add_column(
            "bank_onboarding",
            sa.Column(
                "ais_only",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _column_exists("bank_onboarding", "ais_only"):
        with op.batch_alter_table("bank_onboarding") as batch_op:
            batch_op.drop_column("ais_only")
