"""Invoicing Suite v2: products register, document discounts, partial credit notes,
invoice language, company logo metadata, and recurring invoice templates.

Creates two strictly company-scoped tables and extends three existing tables:

1. ``product``: company-scoped products register (produktregister) for reusable
   invoice line items with net price, optional cost price, SAF-T VAT code, and
   default revenue account.
2. ``recurring_invoice``: company-scoped recurring invoice templates (faste
   fakturaer / abonnement) that generate normal draft invoices on schedule.
3. ``company``: nullable ``logo_storage_key`` and ``logo_content_type`` for
   embedding an optional company logo on rendered invoice and credit-note PDFs.
4. ``party``: nullable ``invoice_language`` default (``"nb"`` or ``"en"``) for
   customers that prefer English invoices.
5. ``sales_document``:
   - replaces unique index ``uq_sales_document_credits`` with non-unique index
     ``ix_sales_document_credits`` so multiple partial credit notes may refer
     to the same issued invoice (cumulative cap enforced in domain service);
   - adds ``document_discount_rate`` (default ``0.000000``),
     ``document_discount_amount`` (default ``0.00``), and ``language``
     (default ``"nb"``) with matching check constraints.

**What it infers:**

- Existing sales documents had no document-level discount (``0.000000`` /
  ``0.00``) and were rendered in Norwegian Bokmål (``"nb"``). Both defaults
  reproduce the exact pre-migration rendering and totals.

**What it refuses to guess:**

- Company logos (left ``NULL`` until uploaded), customer default invoice
  languages (left ``NULL`` until chosen), product catalogues, or recurring
  invoice schedules.

Revision ID: d8a3f5c21e70
Revises: d8f3a1c57e24
Create Date: 2026-11-29 02:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from myntos.db.base import NAMING_CONVENTION

revision: str = "d8a3f5c21e70"
down_revision: str | Sequence[str] | None = "d8f3a1c57e24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_CREDIT_INDEX = "uq_sales_document_credits"
_NEW_CREDIT_INDEX = "ix_sales_document_credits"


def _sales_document_table(*, include_new: bool) -> sa.Table:
    """Explicit ``sales_document`` shape for SQLite batch rebuilds.

    SQLite does not preserve CHECK constraint names during reflection, so
    declaring the table with ``NAMING_CONVENTION`` keeps every constraint name
    identical to ``Base.metadata``.
    """
    columns: list[sa.SchemaItem] = [
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column(
            "document_type",
            sa.Enum("faktura", "kreditnota", name="sales_document_type"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("utkast", "utstedt", name="sales_document_status"),
            nullable=False,
        ),
        sa.Column("document_number", sa.String(length=32), nullable=True),
        sa.Column("party_id", sa.Integer(), nullable=True),
        sa.Column("buyer_name", sa.String(length=255), nullable=False),
        sa.Column("buyer_orgnr", sa.String(length=9), nullable=True),
        sa.Column("buyer_address_line", sa.String(length=255), nullable=True),
        sa.Column("buyer_postal_code", sa.String(length=16), nullable=True),
        sa.Column("buyer_city", sa.String(length=128), nullable=True),
        sa.Column("buyer_country", sa.String(length=2), nullable=False),
        sa.Column("buyer_is_business", sa.Boolean(), nullable=False),
        sa.Column("seller_name", sa.String(length=255), nullable=False),
        sa.Column("seller_orgnr", sa.String(length=9), nullable=False),
        sa.Column("seller_address_line", sa.String(length=255), nullable=True),
        sa.Column("seller_postal_code", sa.String(length=16), nullable=True),
        sa.Column("seller_city", sa.String(length=128), nullable=True),
        sa.Column("seller_country", sa.String(length=2), nullable=False),
        sa.Column("seller_vat_registered", sa.Boolean(), nullable=False),
        sa.Column("seller_in_foretaksregisteret", sa.Boolean(), nullable=False),
        sa.Column("seller_organisation_form", sa.String(length=16), nullable=True),
        sa.Column("seller_bank_account", sa.String(length=34), nullable=True),
        sa.Column("bank_account_id", sa.Integer(), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=True),
        sa.Column("delivery_date", sa.Date(), nullable=True),
        sa.Column("delivery_place", sa.String(length=255), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("payment_reference", sa.String(length=32), nullable=True),
        sa.Column("payment_reference_auto", sa.Boolean(), nullable=False),
        sa.Column("buyer_reference", sa.String(length=128), nullable=True),
        sa.Column("order_reference", sa.String(length=128), nullable=True),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("reverse_charge", sa.Boolean(), nullable=False),
    ]
    if include_new:
        columns.extend(
            [
                sa.Column("document_discount_rate", sa.Numeric(9, 6), nullable=False),
                sa.Column("document_discount_amount", sa.Numeric(38, 2), nullable=False),
                sa.Column("language", sa.String(length=8), nullable=False),
            ]
        )
    columns.extend(
        [
            sa.Column("transaction_pk", sa.Integer(), nullable=True),
            sa.Column("credits_document_pk", sa.Integer(), nullable=True),
            sa.Column("ehf_xml", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "(status = 'utkast' AND document_number IS NULL AND issued_at IS NULL) "
                "OR (status = 'utstedt' AND document_number IS NOT NULL AND issued_at IS NOT NULL)",
                name="number_iff_issued",
            ),
            sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["party_id"], ["party.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(
                ["bank_account_id"], ["company_bank_account.id"], ondelete="SET NULL"
            ),
            sa.ForeignKeyConstraint(["transaction_pk"], ["gl_transaction.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(
                ["credits_document_pk"], ["sales_document.id"], ondelete="RESTRICT"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "company_id", "document_number", name="uq_sales_document_company_id"
            ),
        ]
    )
    if include_new:
        columns.extend(
            [
                sa.CheckConstraint(
                    "document_discount_rate >= 0 AND document_discount_rate <= 1",
                    name="document_discount_rate_range",
                ),
                sa.CheckConstraint(
                    "document_discount_amount >= 0",
                    name="document_discount_amount_non_negative",
                ),
                sa.CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
            ]
        )
    return sa.Table("sales_document", sa.MetaData(naming_convention=NAMING_CONVENTION), *columns)


def upgrade() -> None:
    op.create_table(
        "product",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("product_number", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("unit_price", sa.Numeric(38, 2), nullable=False),
        sa.Column("cost_price", sa.Numeric(38, 2), nullable=True),
        sa.Column("tax_code", sa.String(length=16), nullable=False),
        sa.Column("sales_account_number", sa.String(length=32), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "product_number", name="uq_product_company_id"),
        sa.CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        sa.CheckConstraint("cost_price IS NULL OR cost_price >= 0", name="cost_price_non_negative"),
    )
    op.create_index("ix_product_company_active", "product", ["company_id", "active"])

    op.create_table(
        "recurring_invoice",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "party_id",
            sa.Integer(),
            sa.ForeignKey("party.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "interval",
            sa.Enum(
                "maanedlig",
                "kvartalsvis",
                "halvaarlig",
                "aarlig",
                name="recurring_invoice_interval",
            ),
            nullable=False,
        ),
        sa.Column("next_issue_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("payment_terms_days", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("delivery_place", sa.String(length=255), nullable=True),
        sa.Column("buyer_reference", sa.String(length=128), nullable=True),
        sa.Column("order_reference", sa.String(length=128), nullable=True),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("document_discount_rate", sa.Numeric(9, 6), nullable=False),
        sa.Column("document_discount_amount", sa.Numeric(38, 2), nullable=False),
        sa.Column("lines_json", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("last_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "payment_terms_days >= 0 AND payment_terms_days <= 365",
            name="payment_terms_days_range",
        ),
        sa.CheckConstraint(
            "document_discount_rate >= 0 AND document_discount_rate <= 1",
            name="document_discount_rate_range",
        ),
        sa.CheckConstraint(
            "document_discount_amount >= 0", name="document_discount_amount_non_negative"
        ),
        sa.CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
    )
    op.create_index(
        "ix_recurring_invoice_company_due",
        "recurring_invoice",
        ["company_id", "active", "next_issue_date"],
    )

    op.add_column("company", sa.Column("logo_storage_key", sa.String(length=255), nullable=True))
    op.add_column("company", sa.Column("logo_content_type", sa.String(length=64), nullable=True))
    op.add_column("party", sa.Column("invoice_language", sa.String(length=8), nullable=True))

    op.drop_index(_OLD_CREDIT_INDEX, table_name="sales_document")
    with op.batch_alter_table(
        "sales_document", copy_from=_sales_document_table(include_new=False)
    ) as batch:
        batch.add_column(
            sa.Column(
                "document_discount_rate",
                sa.Numeric(9, 6),
                nullable=False,
                server_default=sa.text("0.000000"),
            )
        )
        batch.add_column(
            sa.Column(
                "document_discount_amount",
                sa.Numeric(38, 2),
                nullable=False,
                server_default=sa.text("0.00"),
            )
        )
        batch.add_column(
            sa.Column(
                "language",
                sa.String(length=8),
                nullable=False,
                server_default="nb",
            )
        )
        batch.create_check_constraint(
            "document_discount_rate_range",
            "document_discount_rate >= 0 AND document_discount_rate <= 1",
        )
        batch.create_check_constraint(
            "document_discount_amount_non_negative",
            "document_discount_amount >= 0",
        )
        batch.create_check_constraint("language_is_valid", "language IN ('nb', 'en')")
    with op.batch_alter_table(
        "sales_document", copy_from=_sales_document_table(include_new=True)
    ) as batch:
        batch.alter_column("document_discount_rate", server_default=None)
        batch.alter_column("document_discount_amount", server_default=None)
        batch.alter_column("language", server_default=None)
    op.create_index(_NEW_CREDIT_INDEX, "sales_document", ["credits_document_pk"], unique=False)


def downgrade() -> None:
    op.drop_index(_NEW_CREDIT_INDEX, table_name="sales_document")
    with op.batch_alter_table(
        "sales_document", copy_from=_sales_document_table(include_new=True)
    ) as batch:
        batch.drop_constraint("language_is_valid", type_="check")
        batch.drop_constraint("document_discount_amount_non_negative", type_="check")
        batch.drop_constraint("document_discount_rate_range", type_="check")
        batch.drop_column("language")
        batch.drop_column("document_discount_amount")
        batch.drop_column("document_discount_rate")
    op.create_index(_OLD_CREDIT_INDEX, "sales_document", ["credits_document_pk"], unique=True)

    op.drop_column("party", "invoice_language")
    op.drop_column("company", "logo_content_type")
    op.drop_column("company", "logo_storage_key")

    op.drop_index("ix_recurring_invoice_company_due", table_name="recurring_invoice")
    op.drop_table("recurring_invoice")
    sa.Enum(
        "maanedlig",
        "kvartalsvis",
        "halvaarlig",
        "aarlig",
        name="recurring_invoice_interval",
    ).drop(op.get_bind(), checkfirst=True)

    op.drop_index("ix_product_company_active", table_name="product")
    op.drop_table("product")
