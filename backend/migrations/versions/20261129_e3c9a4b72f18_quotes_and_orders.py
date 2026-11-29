"""Quotes and order confirmations (tilbud og ordrebekreftelse).

Creates two strictly company-scoped tables for pre-sale commercial offers and
confirmed customer orders that convert into normal draft sales invoices without
posting ledger vouchers:

1. ``quote``: quote/order header with sequential per-company ``quote_number``,
   ``kind`` (``tilbud`` or ``ordrebekreftelse``), lifecycle ``status``, buyer
   snapshot, dates (``issue_date``, ``valid_until``, ``delivery_date``), PDF
   language (``nb`` or ``en``), optional document-level discounts, intro and
   terms text, optional ``converted_invoice_id`` (``SET NULL``), and optional
   ``created_by_user_id`` (``SET NULL``, non-statutory so no user tombstone).
2. ``quote_line``: line items referencing ``quote`` (``CASCADE``), ``company``
   (``CASCADE``), and optionally ``product`` (``SET NULL``), storing exact
   Decimal quantity, unit, unit price, discount percent, snapshotted VAT code
   and rate, income account number, and rounded line net/VAT amounts.

**What it infers:**

- Nothing. Both tables are purely additive and empty on upgrade.

**What it refuses to guess:**

- Any historical quotes or order confirmations from existing draft or issued
  sales documents.

Revision ID: e3c9a4b72f18
Revises: d8a3f5c21e70
Create Date: 2026-11-29 03:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3c9a4b72f18"
down_revision: str | Sequence[str] | None = "d8a3f5c21e70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "quote",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("quote_number", sa.String(length=32), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("tilbud", "ordrebekreftelse", name="quote_kind"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "utkast",
                "sendt",
                "akseptert",
                "avslatt",
                "utlopt",
                "fakturert",
                name="quote_status",
            ),
            nullable=False,
        ),
        sa.Column(
            "party_id",
            sa.Integer(),
            sa.ForeignKey("party.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("buyer_name", sa.String(length=255), nullable=False),
        sa.Column("buyer_orgnr", sa.String(length=9), nullable=True),
        sa.Column("buyer_address_line", sa.String(length=255), nullable=True),
        sa.Column("buyer_postal_code", sa.String(length=16), nullable=True),
        sa.Column("buyer_city", sa.String(length=128), nullable=True),
        sa.Column("buyer_country", sa.String(length=2), nullable=False),
        sa.Column("buyer_is_business", sa.Boolean(), nullable=False),
        sa.Column("buyer_reference", sa.String(length=128), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("delivery_date", sa.Date(), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("document_discount_rate", sa.Numeric(9, 6), nullable=False),
        sa.Column("document_discount_amount", sa.Numeric(38, 2), nullable=False),
        sa.Column("intro_text", sa.Text(), nullable=True),
        sa.Column("terms_text", sa.Text(), nullable=True),
        sa.Column(
            "converted_invoice_id",
            sa.Integer(),
            sa.ForeignKey("sales_document.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("declined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "quote_number", name="uq_quote_company_id"),
        sa.CheckConstraint(
            "document_discount_rate >= 0 AND document_discount_rate <= 1",
            name="document_discount_rate_range",
        ),
        sa.CheckConstraint(
            "document_discount_amount >= 0",
            name="document_discount_amount_non_negative",
        ),
        sa.CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
    )
    op.create_index("ix_quote_company_status", "quote", ["company_id", "status"])

    op.create_table(
        "quote_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "quote_id",
            sa.Integer(),
            sa.ForeignKey("quote.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column(
            "product_id",
            sa.Integer(),
            sa.ForeignKey("product.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 6), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("unit_price", sa.Numeric(38, 4), nullable=False),
        sa.Column("discount_percent", sa.Numeric(9, 4), nullable=False),
        sa.Column("tax_code", sa.String(length=32), nullable=False),
        sa.Column("tax_rate", sa.Numeric(9, 6), nullable=False),
        sa.Column("income_account_number", sa.String(length=32), nullable=False),
        sa.Column("net_amount", sa.Numeric(38, 2), nullable=False),
        sa.Column("vat_amount", sa.Numeric(38, 2), nullable=False),
        sa.UniqueConstraint("quote_id", "line_no", name="uq_quote_line_quote_id"),
        sa.CheckConstraint("quantity > 0", name="quantity_is_positive"),
        sa.CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        sa.CheckConstraint(
            "discount_percent >= 0 AND discount_percent <= 100",
            name="discount_percent_range",
        ),
        sa.CheckConstraint("net_amount >= 0 AND vat_amount >= 0", name="amounts_are_non_negative"),
    )
    op.create_index("ix_quote_line_company_id", "quote_line", ["company_id"])


def downgrade() -> None:
    op.drop_index("ix_quote_line_company_id", table_name="quote_line")
    op.drop_table("quote_line")

    op.drop_index("ix_quote_company_status", table_name="quote")
    op.drop_table("quote")

    sa.Enum(
        "utkast",
        "sendt",
        "akseptert",
        "avslatt",
        "utlopt",
        "fakturert",
        name="quote_status",
    ).drop(op.get_bind(), checkfirst=True)
    sa.Enum("tilbud", "ordrebekreftelse", name="quote_kind").drop(op.get_bind(), checkfirst=True)
