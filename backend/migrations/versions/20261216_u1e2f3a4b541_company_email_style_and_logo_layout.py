"""Add company-level email visual style and email logo layout settings.

Stores the company's dedicated outbound email presentation preferences under
``Faktura -> Innstillinger -> Utseende på e-post`` and
``Selskapet -> Tilpasning -> Utseende på e-post``:

- ``company.invoice_email_style``: optional visual theme override for outgoing
  invoice, quote, and payment reminder HTML emails (``standard``, ``moderne``,
  ``klassisk``, ``minimalistisk``, or ``kontrast``).
- ``company.email_logo_layout``: optional logo header arrangement for outgoing
  emails (``side_by_side``, ``stacked``, ``compact_name``, or ``none``).

**What it infers:** nothing forced — both columns start ``NULL`` on existing
companies so emails seamlessly inherit the company's existing invoice style and
PDF logo layout until an explicit email choice is saved.

**What it refuses to guess:** whether an existing company wants a different
theme or logo placement in customer emails than on its PDF documents.

Revision ID: u1e2f3a4b541
Revises: t0d1e2f3a440
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "u1e2f3a4b541"
down_revision: str | Sequence[str] | None = "t0d1e2f3a440"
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
    if not _column_exists("company", "invoice_email_style"):
        op.add_column(
            "company",
            sa.Column("invoice_email_style", sa.String(length=32), nullable=True),
        )

    if not _column_exists("company", "email_logo_layout"):
        op.add_column(
            "company",
            sa.Column("email_logo_layout", sa.String(length=32), nullable=True),
        )


def downgrade() -> None:
    offline = op.get_context().as_sql
    if offline or _column_exists("company", "email_logo_layout"):
        with op.batch_alter_table("company") as batch:
            batch.drop_column("email_logo_layout")

    if offline or _column_exists("company", "invoice_email_style"):
        with op.batch_alter_table("company") as batch:
            batch.drop_column("invoice_email_style")
