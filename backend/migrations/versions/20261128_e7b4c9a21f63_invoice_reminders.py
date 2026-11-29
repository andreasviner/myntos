"""Invoice reminders, purringer, and inkassovarsel archive table.

Creates ``invoice_reminder`` to record issued payment reminders
(``betalingspaminnelse``), formal fee-bearing reminders (``purring``), and
collection warnings (``inkassovarsel``, inkassoloven § 9) on overdue issued
sales invoices. Each row snapshots the principal, fee, statutory interest
(forsinkelsesrenteloven), new payment deadline, optional ledger voucher link
(when fee or interest was booked), and append-only PDF archive pointer
(bokføringsloven § 13).

**What it infers:** nothing. No historical reminders exist in the database
before this revision.

**What it refuses to guess:** reconstructing prior reminders sent outside
Myntos or backfilling statutory interest on already-overdue invoices.

Revision ID: e7b4c9a21f63
Revises: c7e3b91a4d52
Create Date: 2026-11-28 23:55:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b4c9a21f63"
down_revision: str | Sequence[str] | None = "c7e3b91a4d52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
RATE = sa.Numeric(9, 6)

REMINDER_KIND = sa.Enum(
    "betalingspaminnelse",
    "purring",
    "inkassovarsel",
    name="invoice_reminder_kind",
)


def upgrade() -> None:
    op.create_table(
        "invoice_reminder",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("sales_document_id", sa.Integer(), nullable=False),
        sa.Column("kind", REMINDER_KIND, nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("sent_date", sa.Date(), nullable=False),
        sa.Column("new_due_date", sa.Date(), nullable=False),
        sa.Column("principal_amount", MONEY, nullable=False),
        sa.Column("fee_amount", MONEY, nullable=False),
        sa.Column("interest_amount", MONEY, nullable=False),
        sa.Column("interest_rate", RATE, nullable=False),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("pdf_storage_key", sa.String(length=255), nullable=False),
        sa.Column("pdf_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sequence_no > 0", name="sequence_positive"),
        sa.CheckConstraint(
            "principal_amount >= 0 AND fee_amount >= 0 AND interest_amount >= 0 "
            "AND interest_rate >= 0 AND total_amount >= 0",
            name="amounts_non_negative",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sales_document_id"], ["sales_document.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["transaction_pk"], ["gl_transaction.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "sales_document_id",
            "sequence_no",
            name="uq_invoice_reminder_sales_document_id",
        ),
    )
    op.create_index("ix_invoice_reminder_company_id", "invoice_reminder", ["company_id"])
    op.create_index(
        "ix_invoice_reminder_sales_document_id", "invoice_reminder", ["sales_document_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_invoice_reminder_sales_document_id", table_name="invoice_reminder")
    op.drop_index("ix_invoice_reminder_company_id", table_name="invoice_reminder")
    op.drop_table("invoice_reminder")
    sa.Enum(name="invoice_reminder_kind").drop(op.get_bind(), checkfirst=True)
