"""Add PSD2 pay-per-payment fee agreement and idempotent transaction fee ledger tables.

Creates two strictly company-scoped tables for transparent pay-per-use billing
on completed outgoing PSD2 bank payments:

- ``bank_payment_fee_agreement``: stores each company's explicit human billing
  consent (timestamp, nullable ``accepted_by_user_id`` with ``ON DELETE SET NULL``,
  terms version, snapshotted per-transaction NOK rates excl. VAT, monthly
  invoicing threshold, and optional billing email) per *ehandelsloven* §§ 11-12.
- ``bank_payment_fee_entry``: idempotent per-transaction fee ledger keyed by
  ``(company_id, transaction_ref)`` so webhook retries and background status
  polling can never double-bill a completed payment or employee salary transfer.
  Unbilled closed-month entries roll over until reaching the monthly threshold.

**What it infers:** nothing. Both tables start empty; existing companies must
explicitly accept the current PSD2 fee agreement before initiating or approving
outgoing live payments in production.

**What it refuses to guess:** retroactive billing consent or transaction fees
for historical PSD2 instructions created before this ledger existed.

Revision ID: e5a6b7c8d925
Revises: d4f5a6b7c824
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5a6b7c8d925"
down_revision: str | Sequence[str] | None = "d4f5a6b7c824"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    if op.get_context().as_sql:
        return False
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _table_exists("bank_payment_fee_agreement"):
        op.create_table(
            "bank_payment_fee_agreement",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("accepted", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("accepted_by_user_id", sa.Integer(), nullable=True),
            sa.Column("terms_version", sa.String(length=32), nullable=True),
            sa.Column("domestic_fee_nok", sa.Numeric(precision=38, scale=2), nullable=False),
            sa.Column("payroll_fee_nok", sa.Numeric(precision=38, scale=2), nullable=False),
            sa.Column("international_fee_nok", sa.Numeric(precision=38, scale=2), nullable=False),
            sa.Column("billing_threshold_nok", sa.Numeric(precision=38, scale=2), nullable=False),
            sa.Column("billing_email", sa.String(length=320), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "domestic_fee_nok >= 0 AND payroll_fee_nok >= 0 "
                "AND international_fee_nok >= 0 AND billing_threshold_nok >= 0",
                name="non_neg_rates",
            ),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_bank_fee_agree_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["accepted_by_user_id"],
                ["app_user.id"],
                name="fk_bank_fee_agree_user",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_bank_payment_fee_agreement"),
            sa.UniqueConstraint("company_id", name="uq_bank_fee_agree_company"),
        )

    if not _table_exists("bank_payment_fee_entry"):
        op.create_table(
            "bank_payment_fee_entry",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("instruction_id", sa.Integer(), nullable=True),
            sa.Column("transaction_ref", sa.String(length=128), nullable=False),
            sa.Column("kind", sa.String(length=20), nullable=False),
            sa.Column("unit_price_excl_vat", sa.Numeric(precision=38, scale=2), nullable=False),
            sa.Column("currency", sa.String(length=3), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("invoiced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("billing_invoice_ref", sa.String(length=64), nullable=True),
            sa.Column("billing_period_month", sa.String(length=7), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "kind IN ('domestic','payroll','cross_border')",
                name="kind",
            ),
            sa.CheckConstraint(
                "unit_price_excl_vat >= 0",
                name="non_neg_fee",
            ),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_bank_fee_entry_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["instruction_id"],
                ["bank_payment_instruction.id"],
                name="fk_bank_fee_entry_instr",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_bank_payment_fee_entry"),
            sa.UniqueConstraint(
                "company_id",
                "transaction_ref",
                name="uq_bank_fee_company_txref",
            ),
        )
        op.create_index(
            "ix_bank_fee_entry_unbilled",
            "bank_payment_fee_entry",
            ["company_id", "invoiced_at", "occurred_at"],
        )
        op.create_index(
            "ix_bank_fee_entry_instr",
            "bank_payment_fee_entry",
            ["instruction_id"],
        )


def downgrade() -> None:
    if _table_exists("bank_payment_fee_entry") or op.get_context().as_sql:
        op.drop_index("ix_bank_fee_entry_instr", table_name="bank_payment_fee_entry")
        op.drop_index("ix_bank_fee_entry_unbilled", table_name="bank_payment_fee_entry")
        op.drop_table("bank_payment_fee_entry")
    if _table_exists("bank_payment_fee_agreement") or op.get_context().as_sql:
        op.drop_table("bank_payment_fee_agreement")
