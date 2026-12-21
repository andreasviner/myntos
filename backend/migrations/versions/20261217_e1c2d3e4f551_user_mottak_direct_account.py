"""Add ``app_user.mottak_direct_account`` user preference column.

Stores whether a user prefers picking a ledger account number directly from the
company's chart of accounts (instead of the simplified cash-flow category list)
when booking incoming EHF, email, or uploaded documents under Mottatt
(``/innkommende/``).

Refuses to guess for existing accounts: defaults every existing user to
``false`` (the friendly Norwegian category picker remains the default until the
user opts in on ``/innkommende/`` or ``/konto/``).

Revision ID: e1c2d3e4f551
Revises: d0b1c2d3e450
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e1c2d3e4f551"
down_revision = "d0b1c2d3e450"
branch_labels = None
depends_on = None


def _existing_columns(table: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns("app_user")
    if "mottak_direct_account" not in cols:
        with op.batch_alter_table("app_user") as batch:
            batch.add_column(
                sa.Column(
                    "mottak_direct_account",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                )
            )


def downgrade() -> None:
    cols = _existing_columns("app_user")
    if "mottak_direct_account" in cols or op.get_context().as_sql:
        with op.batch_alter_table("app_user") as batch:
            batch.drop_column("mottak_direct_account")
