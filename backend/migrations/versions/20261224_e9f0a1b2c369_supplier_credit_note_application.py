"""Add supplier_credit_note_application table for offsetting open supplier credit notes on 2400.

Creates ``supplier_credit_note_application`` linking an open supplier credit note
(``credit_note_id`` -> ``supplier_invoice.id``, ``ON DELETE RESTRICT``) to an open
supplier invoice (``supplier_invoice_id`` -> ``supplier_invoice.id``,
``ON DELETE RESTRICT``), backed by an immutable balanced VAT-free ``KJOP``
voucher (``voucher_id`` -> ``gl_transaction.id``, ``ON DELETE RESTRICT``) and
optional audit-trail reversal link (``reversed_by_voucher_id`` ->
``gl_transaction.id``, ``ON DELETE SET NULL``).

**What it infers:** nothing. Existing open supplier credit notes and supplier
invoices remain unchanged; no offset applications are synthesized from historical
vouchers.

**What it refuses to guess:** pairing pre-existing open supplier credit notes
against open supplier invoices automatically, since matching the wrong invoice
or applying into a past/closed accounting period would alter subledger ageing
and audit history without user confirmation.

Revision ID: e9f0a1b2c369
Revises: d8e9f0a1b268
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9f0a1b2c369"
down_revision: str | Sequence[str] | None = "d8e9f0a1b268"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "supplier_credit_note_application",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("credit_note_id", sa.Integer(), nullable=False),
        sa.Column("supplier_invoice_id", sa.Integer(), nullable=False),
        sa.Column("applied_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("applied_date", sa.Date(), nullable=False),
        sa.Column("voucher_id", sa.Integer(), nullable=False),
        sa.Column("reversed_by_voucher_id", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_supplier_credit_note_application"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_supp_cn_app_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["credit_note_id"],
            ["supplier_invoice.id"],
            name="fk_supp_cn_app_cn",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_invoice_id"],
            ["supplier_invoice.id"],
            name="fk_supp_cn_app_inv",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["voucher_id"],
            ["gl_transaction.id"],
            name="fk_supp_cn_app_voucher",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_voucher_id"],
            ["gl_transaction.id"],
            name="fk_supp_cn_app_rev_voucher",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_supp_cn_app_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("applied_amount > 0", name="pos_applied"),
    )
    op.create_index(
        "ix_supp_cn_app_company_cn",
        "supplier_credit_note_application",
        ["company_id", "credit_note_id"],
    )
    op.create_index(
        "ix_supp_cn_app_company_inv",
        "supplier_credit_note_application",
        ["company_id", "supplier_invoice_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_supp_cn_app_company_inv", table_name="supplier_credit_note_application")
    op.drop_index("ix_supp_cn_app_company_cn", table_name="supplier_credit_note_application")
    op.drop_table("supplier_credit_note_application")
