"""Add optional blind copy (BCC) email address on recurring_invoice templates.

Lets companies receive a blind copy of every automatically emailed recurring
invoice in their own inbox without exposing the address to the customer.

**What it infers:** every existing ``recurring_invoice`` row gets
``bcc_email = NULL`` (no blind copy), so upgrading never starts copying emails
without explicit user opt-in.

**What it refuses to guess:** which inbox (if any) should receive blind copies
of outgoing invoices.

Revision ID: s9c0d1e2f339
Revises: r8b9c0d1e238
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s9c0d1e2f339"
down_revision: str | Sequence[str] | None = "r8b9c0d1e238"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def upgrade() -> None:
    if "bcc_email" not in _existing_columns("recurring_invoice"):
        with op.batch_alter_table("recurring_invoice") as batch:
            batch.add_column(sa.Column("bcc_email", sa.String(length=255), nullable=True))


def downgrade() -> None:
    if op.get_context().as_sql or "bcc_email" in _existing_columns("recurring_invoice"):
        with op.batch_alter_table("recurring_invoice") as batch:
            batch.drop_column("bcc_email")
