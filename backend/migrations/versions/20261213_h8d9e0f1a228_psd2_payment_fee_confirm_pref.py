"""Add ``app_user.hide_psd2_payment_fee_confirm`` user preference column.

Remembers when a user checks "Ikke vis denne igjen" ("Don't show this again")
on the per-payment PSD2 transaction fee confirmation popup shown after the
company has already accepted the PSD2 fee agreement.

**What it infers:** every pre-existing user starts with ``false`` so the
per-payment cost confirmation popup is shown until the user explicitly chooses
to hide it.

**What it refuses to guess:** never assumes that a user who previously accepted
a company fee agreement or dismissed another warning wants to skip per-payment
cost confirmations. Never bypasses the mandatory company fee agreement gate or
BankID approval.

Revision ID: h8d9e0f1a228
Revises: g7c8d9e0f127
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "h8d9e0f1a228"
down_revision: str | Sequence[str] | None = "g7c8d9e0f127"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    if "hide_psd2_payment_fee_confirm" not in _existing_columns("app_user"):
        with op.batch_alter_table("app_user") as batch:
            batch.add_column(
                sa.Column(
                    "hide_psd2_payment_fee_confirm",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                )
            )


def downgrade() -> None:
    as_sql = op.get_context().as_sql
    if as_sql or "hide_psd2_payment_fee_confirm" in _existing_columns("app_user"):
        with op.batch_alter_table("app_user") as batch:
            batch.drop_column("hide_psd2_payment_fee_confirm")
