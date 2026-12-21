"""Add company-level recurring invoice defaults and setup completion timestamp.

Stores the company's recurring invoice settings configured under
``Faktura -> Innstillinger -> Faste fakturaer``:

- ``company.invoice_bcc_email``: optional default blind copy (BCC) inbox for
  outgoing recurring/document emails.
- ``company.recurring_default_channel``: default delivery channel for newly
  created recurring templates (``auto``, ``ehf``, ``epost``, ``ehf_og_epost``,
  or ``ingen``).
- ``company.recurring_setup_completed_at``: timestamp stamped when an owner or
  admin explicitly completes the recurring invoice setup prerequisites.

**What it infers:** every pre-existing company gets
``recurring_default_channel = 'auto'`` (backfilled via a temporary server
default dropped immediately so the SQLAlchemy model holds the only default),
``invoice_bcc_email = NULL``, and ``recurring_setup_completed_at = NULL``.

**What it refuses to guess:** whether an existing company wants blind copies or
has verified its reply-to email and delivery defaults for recurring invoices.

Revision ID: t0d1e2f3a440
Revises: s9c0d1e2f339
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "t0d1e2f3a440"
down_revision: str | Sequence[str] | None = "s9c0d1e2f339"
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
    if not _column_exists("company", "invoice_bcc_email"):
        op.add_column(
            "company",
            sa.Column("invoice_bcc_email", sa.String(length=320), nullable=True),
        )

    if not _column_exists("company", "recurring_default_channel"):
        op.add_column(
            "company",
            sa.Column(
                "recurring_default_channel",
                sa.String(length=24),
                nullable=False,
                server_default="auto",
            ),
        )
        with op.batch_alter_table("company") as batch:
            batch.alter_column("recurring_default_channel", server_default=None)

    if not _column_exists("company", "recurring_setup_completed_at"):
        op.add_column(
            "company",
            sa.Column(
                "recurring_setup_completed_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )


def downgrade() -> None:
    offline = op.get_context().as_sql
    if offline or _column_exists("company", "recurring_setup_completed_at"):
        with op.batch_alter_table("company") as batch:
            batch.drop_column("recurring_setup_completed_at")

    if offline or _column_exists("company", "recurring_default_channel"):
        with op.batch_alter_table("company") as batch:
            batch.drop_column("recurring_default_channel")

    if offline or _column_exists("company", "invoice_bcc_email"):
        with op.batch_alter_table("company") as batch:
            batch.drop_column("invoice_bcc_email")
