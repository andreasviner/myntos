"""Foreign-currency invoicing and bank account IBAN/BIC fields.

Extends two existing tables for international invoicing (bokføringsforskriften
§ 5-1-1 nr. 6 NOK VAT restatement, EHF/Peppol BIS Billing 3.0 dual TaxTotal,
and international wire details):

1. ``company_bank_account``: adds optional ``iban`` (String(34), compact
   ISO 13616 uppercase) and ``bic`` (String(11), ISO 9362 SWIFT/BIC).
2. ``sales_document``: adds optional ``seller_iban`` (String(34)),
   ``seller_bic`` (String(11)), ``exchange_rate`` (Numeric(18, 8) with check
   constraint ``exchange_rate IS NULL OR exchange_rate > 0``), and
   ``exchange_rate_date`` (Date).

**What it infers:**

- Existing ``NOK`` sales documents carry ``exchange_rate = 1`` and
  ``exchange_rate_date = NULL``. Every pre-migration document was in NOK.

**What it refuses to guess:**

- IBAN and BIC/SWIFT codes on existing bank accounts or issued invoices
  (left ``NULL``: a Norwegian BBAN does not imply which BIC a bank uses, nor
  whether the seller wants an IBAN printed on old documents).
- Exchange rates or quote dates for any non-NOK document (left ``NULL``).

Revision ID: e4b7c9d2f1a8
Revises: e4b9c1a73f20
Create Date: 2026-11-29 03:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from myntos.db.base import NAMING_CONVENTION

revision: str = "e4b7c9d2f1a8"
down_revision: str | Sequence[str] | None = "e4b9c1a73f20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CREDIT_INDEX = "ix_sales_document_credits"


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
    ]
    if include_new:
        columns.extend(
            [
                sa.Column("seller_iban", sa.String(length=34), nullable=True),
                sa.Column("seller_bic", sa.String(length=11), nullable=True),
            ]
        )
    columns.extend(
        [
            sa.Column("bank_account_id", sa.Integer(), nullable=True),
            sa.Column("issue_date", sa.Date(), nullable=True),
            sa.Column("delivery_date", sa.Date(), nullable=True),
            sa.Column("delivery_place", sa.String(length=255), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("currency_code", sa.String(length=3), nullable=False),
        ]
    )
    if include_new:
        columns.extend(
            [
                sa.Column("exchange_rate", sa.Numeric(18, 8), nullable=True),
                sa.Column("exchange_rate_date", sa.Date(), nullable=True),
            ]
        )
    columns.extend(
        [
            sa.Column("payment_reference", sa.String(length=32), nullable=True),
            sa.Column("payment_reference_auto", sa.Boolean(), nullable=False),
            sa.Column("buyer_reference", sa.String(length=128), nullable=True),
            sa.Column("order_reference", sa.String(length=128), nullable=True),
            sa.Column("note", sa.String(length=1000), nullable=True),
            sa.Column("reverse_charge", sa.Boolean(), nullable=False),
            sa.Column("document_discount_rate", sa.Numeric(9, 6), nullable=False),
            sa.Column("document_discount_amount", sa.Numeric(38, 2), nullable=False),
            sa.Column("language", sa.String(length=8), nullable=False),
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
            sa.CheckConstraint(
                "document_discount_rate >= 0 AND document_discount_rate <= 1",
                name="document_discount_rate_range",
            ),
            sa.CheckConstraint(
                "document_discount_amount >= 0",
                name="document_discount_amount_non_negative",
            ),
            sa.CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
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
        columns.append(
            sa.CheckConstraint(
                "exchange_rate IS NULL OR exchange_rate > 0",
                name="exchange_rate_positive",
            )
        )
    return sa.Table("sales_document", sa.MetaData(naming_convention=NAMING_CONVENTION), *columns)


def upgrade() -> None:
    op.add_column("company_bank_account", sa.Column("iban", sa.String(length=34), nullable=True))
    op.add_column("company_bank_account", sa.Column("bic", sa.String(length=11), nullable=True))

    op.drop_index(_CREDIT_INDEX, table_name="sales_document")
    with op.batch_alter_table(
        "sales_document", copy_from=_sales_document_table(include_new=False)
    ) as batch:
        batch.add_column(sa.Column("seller_iban", sa.String(length=34), nullable=True))
        batch.add_column(sa.Column("seller_bic", sa.String(length=11), nullable=True))
        batch.add_column(sa.Column("exchange_rate", sa.Numeric(18, 8), nullable=True))
        batch.add_column(sa.Column("exchange_rate_date", sa.Date(), nullable=True))
        batch.create_check_constraint(
            "exchange_rate_positive",
            "exchange_rate IS NULL OR exchange_rate > 0",
        )
    op.create_index(_CREDIT_INDEX, "sales_document", ["credits_document_pk"], unique=False)
    # Existing NOK documents carry an implicit 1:1 rate; foreign documents (none
    # exist pre-migration) and IBAN/BIC stay NULL.
    op.execute(sa.text("UPDATE sales_document SET exchange_rate = 1 WHERE currency_code = 'NOK'"))


def downgrade() -> None:
    op.drop_index(_CREDIT_INDEX, table_name="sales_document")
    with op.batch_alter_table(
        "sales_document", copy_from=_sales_document_table(include_new=True)
    ) as batch:
        batch.drop_constraint("exchange_rate_positive", type_="check")
        batch.drop_column("exchange_rate_date")
        batch.drop_column("exchange_rate")
        batch.drop_column("seller_bic")
        batch.drop_column("seller_iban")
    op.create_index(_CREDIT_INDEX, "sales_document", ["credits_document_pk"], unique=False)

    op.drop_column("company_bank_account", "bic")
    op.drop_column("company_bank_account", "iban")
