"""Add ``company.invoice_pdf_style`` and ``sales_document.pdf_style`` for invoice PDF looks.

Lets each company pick a default visual style for outgoing sales invoice PDFs
(``standard``, ``moderne``, ``klassisk``, ``minimalistisk``, or ``kontrast``)
and snapshots the chosen style onto every ``sales_document`` so previously
issued invoices always render with the look they were issued with.

**What it infers:** every pre-existing company and sales document starts on
``standard`` (the incumbent Myntos monochrome layout), backfilled via a
temporary server default that is dropped immediately so the models hold the
only defaults.

**What it refuses to guess:** whether an existing company prefers one of the
alternative visual styles; users can switch per invoice under «Avansert» or
change the company default under «Faktura -> Innstillinger».

Revision ID: g7c8d9e0f127
Revises: f6b7c8d9e026
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "g7c8d9e0f127"
down_revision: str | Sequence[str] | None = "f6b7c8d9e026"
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
    if not _column_exists("company", "invoice_pdf_style"):
        op.add_column(
            "company",
            sa.Column(
                "invoice_pdf_style",
                sa.String(length=32),
                nullable=False,
                server_default="standard",
            ),
        )
        with op.batch_alter_table("company") as batch:
            batch.alter_column("invoice_pdf_style", server_default=None)

    if not _column_exists("sales_document", "pdf_style"):
        op.add_column(
            "sales_document",
            sa.Column(
                "pdf_style",
                sa.String(length=32),
                nullable=False,
                server_default="standard",
            ),
        )
        with op.batch_alter_table("sales_document") as batch:
            batch.alter_column("pdf_style", server_default=None)


def downgrade() -> None:
    if _column_exists("sales_document", "pdf_style"):
        with op.batch_alter_table("sales_document") as batch:
            batch.drop_column("pdf_style")

    if _column_exists("company", "invoice_pdf_style"):
        with op.batch_alter_table("company") as batch:
            batch.drop_column("invoice_pdf_style")
