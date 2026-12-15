"""Add PSD2 unattended auto-sync tracking and accounting payment links.

Extends three existing ZTL V2 Open Banking tables so background PSD2 sweeps
can obey PSD2 RTS Art. 36(5) (at most 4 unattended AIS accesses per 24h per
account without the PSU present) and payment instructions can link directly
to supplier invoices, MVA filings, and settled general ledger vouchers:

- ``bank_consent.auto_sync_enabled`` (``Boolean NOT NULL DEFAULT true``):
  allows an administrator or owner to pause or resume unattended background
  AIS transaction/balance syncing per consent without revoking the consent.
- ``bank_connected_account.last_auto_sync_at``, ``auto_sync_window_date``,
  ``auto_sync_window_count``: tracks the Oslo-timezone calendar day and daily
  count of unattended AIS calls per connected bank account.
- ``bank_payment_instruction.supplier_invoice_id``, ``mva_filing_id``,
  ``settled_transaction_pk`` (all nullable FKs with ``ON DELETE SET NULL``)
  plus company-scoped indexes on ``(company_id, supplier_invoice_id)``,
  ``(company_id, mva_filing_id)``, and ``(company_id, end_to_end_id)``.

**What it infers:** every existing ``bank_consent`` row gets
``auto_sync_enabled = true`` (matching the expected default for active PSD2
consents), and every existing ``bank_connected_account`` row starts with
``auto_sync_window_count = 0`` and ``NULL`` timestamps.

**What it refuses to guess:** historical unattended AIS access counts prior to
this migration, and which pre-existing ``bank_payment_instruction`` rows
correspond to a specific ``supplier_invoice``, ``mva_filing``, or
``gl_transaction``. Those foreign-key columns remain ``NULL`` on existing rows
rather than matching heuristically by amount or payee name.

Revision ID: e9a0b1c2d319
Revises: d8f9a0b1c218
Create Date: 2026-12-12 22:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9a0b1c2d319"
down_revision: str | Sequence[str] | None = "d8f9a0b1c218"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(col["name"]) for col in sa.inspect(bind).get_columns(table_name)}


def _existing_foreign_keys(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {
        str(fk["name"]) for fk in sa.inspect(bind).get_foreign_keys(table_name) if fk.get("name")
    }


def _existing_indexes(table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    return {str(idx["name"]) for idx in sa.inspect(bind).get_indexes(table_name) if idx.get("name")}


def upgrade() -> None:
    consent_cols = _existing_columns("bank_consent")
    if "auto_sync_enabled" not in consent_cols:
        with op.batch_alter_table("bank_consent") as batch:
            batch.add_column(
                sa.Column(
                    "auto_sync_enabled",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.true(),
                )
            )

    acct_cols = _existing_columns("bank_connected_account")
    if any(
        col not in acct_cols
        for col in ("last_auto_sync_at", "auto_sync_window_date", "auto_sync_window_count")
    ):
        with op.batch_alter_table("bank_connected_account") as batch:
            if "last_auto_sync_at" not in acct_cols:
                batch.add_column(
                    sa.Column("last_auto_sync_at", sa.DateTime(timezone=True), nullable=True)
                )
            if "auto_sync_window_date" not in acct_cols:
                batch.add_column(sa.Column("auto_sync_window_date", sa.Date(), nullable=True))
            if "auto_sync_window_count" not in acct_cols:
                batch.add_column(
                    sa.Column(
                        "auto_sync_window_count",
                        sa.Integer(),
                        nullable=False,
                        server_default="0",
                    )
                )

    instr_cols = _existing_columns("bank_payment_instruction")
    instr_fks = _existing_foreign_keys("bank_payment_instruction")
    if any(
        col not in instr_cols
        for col in ("supplier_invoice_id", "mva_filing_id", "settled_transaction_pk")
    ) or any(
        fk not in instr_fks
        for fk in (
            "fk_bank_pay_instr_supp_inv",
            "fk_bank_pay_instr_mva",
            "fk_bank_pay_instr_settled_tx",
        )
    ):
        with op.batch_alter_table("bank_payment_instruction") as batch:
            if "supplier_invoice_id" not in instr_cols:
                batch.add_column(sa.Column("supplier_invoice_id", sa.Integer(), nullable=True))
            if "mva_filing_id" not in instr_cols:
                batch.add_column(sa.Column("mva_filing_id", sa.Integer(), nullable=True))
            if "settled_transaction_pk" not in instr_cols:
                batch.add_column(sa.Column("settled_transaction_pk", sa.Integer(), nullable=True))
            if "fk_bank_pay_instr_supp_inv" not in instr_fks:
                batch.create_foreign_key(
                    "fk_bank_pay_instr_supp_inv",
                    "supplier_invoice",
                    ["supplier_invoice_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "fk_bank_pay_instr_mva" not in instr_fks:
                batch.create_foreign_key(
                    "fk_bank_pay_instr_mva",
                    "mva_filing",
                    ["mva_filing_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "fk_bank_pay_instr_settled_tx" not in instr_fks:
                batch.create_foreign_key(
                    "fk_bank_pay_instr_settled_tx",
                    "gl_transaction",
                    ["settled_transaction_pk"],
                    ["id"],
                    ondelete="SET NULL",
                )

    instr_idxs = _existing_indexes("bank_payment_instruction")
    if "ix_bank_pay_instr_supp_inv" not in instr_idxs:
        op.create_index(
            "ix_bank_pay_instr_supp_inv",
            "bank_payment_instruction",
            ["company_id", "supplier_invoice_id"],
        )
    if "ix_bank_pay_instr_mva" not in instr_idxs:
        op.create_index(
            "ix_bank_pay_instr_mva",
            "bank_payment_instruction",
            ["company_id", "mva_filing_id"],
        )
    if "ix_bank_pay_instr_e2e" not in instr_idxs:
        op.create_index(
            "ix_bank_pay_instr_e2e",
            "bank_payment_instruction",
            ["company_id", "end_to_end_id"],
        )


def downgrade() -> None:
    instr_idxs = _existing_indexes("bank_payment_instruction")
    if "ix_bank_pay_instr_e2e" in instr_idxs or op.get_context().as_sql:
        op.drop_index("ix_bank_pay_instr_e2e", table_name="bank_payment_instruction")
    if "ix_bank_pay_instr_mva" in instr_idxs or op.get_context().as_sql:
        op.drop_index("ix_bank_pay_instr_mva", table_name="bank_payment_instruction")
    if "ix_bank_pay_instr_supp_inv" in instr_idxs or op.get_context().as_sql:
        op.drop_index("ix_bank_pay_instr_supp_inv", table_name="bank_payment_instruction")

    instr_cols = _existing_columns("bank_payment_instruction")
    instr_fks = _existing_foreign_keys("bank_payment_instruction")
    with op.batch_alter_table("bank_payment_instruction") as batch:
        if "fk_bank_pay_instr_settled_tx" in instr_fks or op.get_context().as_sql:
            batch.drop_constraint("fk_bank_pay_instr_settled_tx", type_="foreignkey")
        if "fk_bank_pay_instr_mva" in instr_fks or op.get_context().as_sql:
            batch.drop_constraint("fk_bank_pay_instr_mva", type_="foreignkey")
        if "fk_bank_pay_instr_supp_inv" in instr_fks or op.get_context().as_sql:
            batch.drop_constraint("fk_bank_pay_instr_supp_inv", type_="foreignkey")
        if "settled_transaction_pk" in instr_cols or op.get_context().as_sql:
            batch.drop_column("settled_transaction_pk")
        if "mva_filing_id" in instr_cols or op.get_context().as_sql:
            batch.drop_column("mva_filing_id")
        if "supplier_invoice_id" in instr_cols or op.get_context().as_sql:
            batch.drop_column("supplier_invoice_id")

    acct_cols = _existing_columns("bank_connected_account")
    with op.batch_alter_table("bank_connected_account") as batch:
        if "auto_sync_window_count" in acct_cols or op.get_context().as_sql:
            batch.drop_column("auto_sync_window_count")
        if "auto_sync_window_date" in acct_cols or op.get_context().as_sql:
            batch.drop_column("auto_sync_window_date")
        if "last_auto_sync_at" in acct_cols or op.get_context().as_sql:
            batch.drop_column("last_auto_sync_at")

    consent_cols = _existing_columns("bank_consent")
    if "auto_sync_enabled" in consent_cols or op.get_context().as_sql:
        with op.batch_alter_table("bank_consent") as batch:
            batch.drop_column("auto_sync_enabled")
