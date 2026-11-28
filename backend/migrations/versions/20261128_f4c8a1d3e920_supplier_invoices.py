"""Supplier invoices and accounts payable (leverandørreskontro).

Creates ``supplier_invoice`` for unpaid supplier invoices and supplier credit
notes booked onto account 2400 (Leverandørgjeld), and adds
``gl_transaction_line.settles_supplier_invoice_pk`` so payments on 2400 link
back to the supplier invoice they settle.

Payment state is never stored on ``supplier_invoice``: paid amount, remaining
balance and status are always derived from posted 2400 lines carrying
``settles_supplier_invoice_pk`` and from whether the purchase voucher
(``transaction_pk``) has been reversed.

Explicit FK name ``fk_gl_line_settles_supplier_invoice`` keeps the identifier
within PostgreSQL's 63-byte limit. RESTRICT prevents deleting a supplier
invoice out from under a posted payment or voucher; company purge clears
``settles_supplier_invoice_pk`` before deleting ``supplier_invoice`` and
``gl_transaction`` (``myntos.domain.identity.closure``).

**What it infers:** nothing. Every existing ``gl_transaction_line`` gets NULL,
and no ``supplier_invoice`` rows are created from historical ledger entries.

**What it refuses to guess:** which historical 2400 postings or bank payments
represent unpaid supplier invoices. Matching old 2400 entries to supplier
bills by amount, date or text would link the wrong bills whenever a supplier
has recurring invoices of the same amount. Existing vouchers stay untouched;
open supplier payables registered going forward live in ``supplier_invoice``.

On SQLite ``gl_transaction_line`` is rebuilt from ``copy_from``, since SQLite
cannot add a foreign key in place. On PostgreSQL batch mode alters in place.

Revision ID: f4c8a1d3e920
Revises: f1d8c3a64b92
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from myntos.db.base import NAMING_CONVENTION

revision: str = "f4c8a1d3e920"
down_revision: str | None = "f1d8c3a64b92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMN = "settles_supplier_invoice_pk"
SETTLES_SUPPLIER_FK = "fk_gl_line_settles_supplier_invoice"
SETTLES_SUPPLIER_INDEX = "ix_gl_transaction_line_settles_supplier_invoice_pk"

MONEY = sa.Numeric(38, 2)


def _gl_transaction_line(*extra: sa.Column[object]) -> sa.Table:
    """``gl_transaction_line`` as ``6ad191291425`` left it, plus ``extra``."""
    return sa.Table(
        "gl_transaction_line",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("party_id", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("debit", MONEY, nullable=False),
        sa.Column("credit", MONEY, nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("currency_amount", MONEY, nullable=True),
        sa.Column("exchange_rate", sa.Numeric(18, 8), nullable=True),
        sa.Column("tax_code_id", sa.Integer(), nullable=True),
        sa.Column("tax_rate", sa.Numeric(9, 6), nullable=True),
        sa.Column("tax_base", MONEY, nullable=True),
        sa.Column("debit_tax_amount", MONEY, nullable=True),
        sa.Column("credit_tax_amount", MONEY, nullable=True),
        sa.Column("vat_specification", sa.String(length=64), nullable=True),
        sa.Column("entry_type", sa.String(length=64), nullable=True),
        sa.Column("settles_document_pk", sa.Integer(), nullable=True, index=True),
        *extra,
        sa.PrimaryKeyConstraint("id", name="pk_gl_transaction_line"),
        sa.CheckConstraint("debit >= 0 AND credit >= 0", name="amounts_are_non_negative"),
        sa.CheckConstraint("NOT (debit > 0 AND credit > 0)", name="one_side_only"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["account.id"],
            name="fk_gl_transaction_line_account_id_account",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["party.id"],
            name="fk_gl_transaction_line_party_id_party",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tax_code_id"],
            ["tax_code.id"],
            name="fk_gl_transaction_line_tax_code_id_tax_code",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_gl_transaction_line_transaction_pk_gl_transaction",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["settles_document_pk"],
            ["sales_document.id"],
            name="fk_gl_transaction_line_settles_document_pk_sales_document",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "transaction_pk", "record_id", name="uq_gl_transaction_line_transaction_pk"
        ),
    )


def _settles_supplier_column() -> sa.Column[object]:
    return sa.Column(COLUMN, sa.Integer(), nullable=True)


def upgrade() -> None:
    op.create_table(
        "supplier_invoice",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("party_id", sa.Integer(), nullable=False),
        sa.Column("invoice_number", sa.String(length=128), nullable=False),
        sa.Column("invoice_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("payment_reference", sa.String(length=64), nullable=True),
        sa.Column("supplier_bank_account", sa.String(length=11), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("gross_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("is_credit_note", sa.Boolean(), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_supplier_invoice"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_supplier_invoice_company_id_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["party.id"],
            name="fk_supplier_invoice_party_id_party",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_supplier_invoice_transaction_pk_gl_transaction",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_supplier_invoice_created_by_user_id_app_user",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("transaction_pk", name="uq_supplier_invoice_transaction_pk"),
    )
    op.create_index("ix_supplier_invoice_company_id", "supplier_invoice", ["company_id"])
    op.create_index("ix_supplier_invoice_party_id", "supplier_invoice", ["party_id"])
    op.create_index("ix_supplier_invoice_due_date", "supplier_invoice", ["due_date"])
    op.create_index(
        "ix_supplier_invoice_payment_reference", "supplier_invoice", ["payment_reference"]
    )

    with op.batch_alter_table("gl_transaction_line", copy_from=_gl_transaction_line()) as batch:
        batch.add_column(_settles_supplier_column())
        batch.create_foreign_key(
            SETTLES_SUPPLIER_FK, "supplier_invoice", [COLUMN], ["id"], ondelete="RESTRICT"
        )
    op.create_index(SETTLES_SUPPLIER_INDEX, "gl_transaction_line", [COLUMN])


def downgrade() -> None:
    op.drop_index(SETTLES_SUPPLIER_INDEX, table_name="gl_transaction_line")
    with op.batch_alter_table(
        "gl_transaction_line", copy_from=_gl_transaction_line(_settles_supplier_column())
    ) as batch:
        batch.drop_column(COLUMN)

    op.drop_index("ix_supplier_invoice_payment_reference", table_name="supplier_invoice")
    op.drop_index("ix_supplier_invoice_due_date", table_name="supplier_invoice")
    op.drop_index("ix_supplier_invoice_party_id", table_name="supplier_invoice")
    op.drop_index("ix_supplier_invoice_company_id", table_name="supplier_invoice")
    op.drop_table("supplier_invoice")
