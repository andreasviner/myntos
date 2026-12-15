"""Add MVA registration goal settings, supplemental VAT link, retroactive claims, and push toggle.

Supports the end-to-end Norwegian MVA registration workflow (merverdiavgiftsloven
§ 2-1 50 000 kr / 140 000 kr rolling 12-month threshold, etterfakturering av mva,
tilbakegående avgiftsoppgjør § 8-6, and mobile threshold push notifications):

- ``company.vat_registration_goal_hidden`` (bool, default false): allows
  permanently VAT-exempt companies (such as holding companies or medical
  clinics) to dismiss the overview progress bar without deleting any books.
- ``company.vat_threshold_charitable`` (bool, default false): enables the
  statutory 140 000 kr threshold for charitable/non-profit organisations
  (mval § 2-1 (1) second sentence) instead of the standard 50 000 kr threshold.
- ``sales_document.supplements_document_pk`` (nullable FK to ``sales_document.id``):
  links a replacement VAT invoice created during etterfakturering back to the
  original 0 % invoice so the workflow tracks completion cleanly.
- ``mva_retroactive_claim``: records each pre-registration purchase claimed in a
  posted ``MVAJ`` tilbakegående avgiftsoppgjør voucher so receipts cannot be
  double-claimed and automatically unlock if the claim voucher is reversed.
- ``notification_preference.mva_threshold`` (bool, default true): lets users
  toggle mobile push alerts when approaching (80 %) or crossing the VAT
  registration threshold.

**What it infers:** existing companies start with ``vat_registration_goal_hidden
= false`` and ``vat_threshold_charitable = false`` (standard 50 000 kr threshold;
already VAT-registered companies naturally see the registered state), existing
``sales_document`` rows have ``supplements_document_pk = NULL``, and existing
``notification_preference`` rows opt into ``mva_threshold = true`` by default.

**What it refuses to guess:** whether an existing association (``FLI``) qualifies
as charitable/non-profit under mval § 2-1 (left at ``false`` until the user
opts in on the MVA registration screen), whether any prior credit/reissue pairs
were VAT etterfakturering, or whether past ``MVAJ`` vouchers were § 8-6 claims.

Revision ID: q7a8b9c0d137
Revises: p6f7a8b9c036
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "q7a8b9c0d137"
down_revision: str | Sequence[str] | None = "p6f7a8b9c036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(table_name: str) -> bool:
    if op.get_context().as_sql:
        return False
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table_name)


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def _existing_indexes(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(idx["name"]) for idx in sa.inspect(bind).get_indexes(table_name)}


def upgrade() -> None:
    company_cols = _existing_columns("company")
    add_hidden = "vat_registration_goal_hidden" not in company_cols
    add_charitable = "vat_threshold_charitable" not in company_cols
    if add_hidden or add_charitable:
        with op.batch_alter_table("company") as batch:
            if add_hidden:
                batch.add_column(
                    sa.Column(
                        "vat_registration_goal_hidden",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    )
                )
            if add_charitable:
                batch.add_column(
                    sa.Column(
                        "vat_threshold_charitable",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    )
                )

    sales_cols = _existing_columns("sales_document")
    sales_indexes = _existing_indexes("sales_document")
    add_supplements = "supplements_document_pk" not in sales_cols
    add_supplements_idx = "ix_sales_document_supplements" not in sales_indexes
    if add_supplements or add_supplements_idx:
        with op.batch_alter_table("sales_document") as batch:
            if add_supplements:
                batch.add_column(sa.Column("supplements_document_pk", sa.Integer(), nullable=True))
                batch.create_foreign_key(
                    "fk_sales_document_supplements_document_pk_sales_document",
                    "sales_document",
                    ["supplements_document_pk"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if add_supplements_idx:
                batch.create_index("ix_sales_document_supplements", ["supplements_document_pk"])

    if not _table_exists("mva_retroactive_claim"):
        op.create_table(
            "mva_retroactive_claim",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("transaction_pk", sa.Integer(), nullable=False),
            sa.Column("source_transaction_pk", sa.Integer(), nullable=True),
            sa.Column("occurred_on", sa.Date(), nullable=False),
            sa.Column("account_number", sa.String(length=32), nullable=False),
            sa.Column("tax_code", sa.String(length=16), nullable=False),
            sa.Column("vat_amount", sa.Numeric(precision=38, scale=2), nullable=False),
            sa.Column("original_gross_amount", sa.Numeric(precision=38, scale=2), nullable=True),
            sa.Column("description", sa.String(length=255), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_mva_retroactive_claim_company_id_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["transaction_pk"],
                ["gl_transaction.id"],
                name="fk_mva_retroactive_claim_transaction_pk_gl_transaction",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["source_transaction_pk"],
                ["gl_transaction.id"],
                name="fk_mva_retroactive_claim_source_transaction_pk_gl_transaction",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_mva_retroactive_claim"),
        )
        op.create_index(
            "ix_mva_retroactive_claim_company_tx",
            "mva_retroactive_claim",
            ["company_id", "transaction_pk"],
        )
        op.create_index(
            "ix_mva_retroactive_claim_company_source",
            "mva_retroactive_claim",
            ["company_id", "source_transaction_pk"],
        )

    notif_cols = _existing_columns("notification_preference")
    if "mva_threshold" not in notif_cols:
        with op.batch_alter_table("notification_preference") as batch:
            batch.add_column(
                sa.Column(
                    "mva_threshold",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.true(),
                )
            )


def downgrade() -> None:
    as_sql = op.get_context().as_sql

    notif_cols = _existing_columns("notification_preference")
    if "mva_threshold" in notif_cols or as_sql:
        with op.batch_alter_table("notification_preference") as batch:
            batch.drop_column("mva_threshold")

    if _table_exists("mva_retroactive_claim") or as_sql:
        op.drop_index("ix_mva_retroactive_claim_company_source", table_name="mva_retroactive_claim")
        op.drop_index("ix_mva_retroactive_claim_company_tx", table_name="mva_retroactive_claim")
        op.drop_table("mva_retroactive_claim")

    sales_cols = _existing_columns("sales_document")
    sales_indexes = _existing_indexes("sales_document")
    drop_supplements = "supplements_document_pk" in sales_cols or as_sql
    drop_idx = "ix_sales_document_supplements" in sales_indexes or as_sql
    if drop_supplements or drop_idx:
        with op.batch_alter_table("sales_document") as batch:
            if drop_idx:
                batch.drop_index("ix_sales_document_supplements")
            if drop_supplements:
                batch.drop_constraint(
                    "fk_sales_document_supplements_document_pk_sales_document",
                    type_="foreignkey",
                )
                batch.drop_column("supplements_document_pk")

    company_cols = _existing_columns("company")
    drop_charitable = "vat_threshold_charitable" in company_cols or as_sql
    drop_hidden = "vat_registration_goal_hidden" in company_cols or as_sql
    if drop_charitable or drop_hidden:
        with op.batch_alter_table("company") as batch:
            if drop_charitable:
                batch.drop_column("vat_threshold_charitable")
            if drop_hidden:
                batch.drop_column("vat_registration_goal_hidden")
