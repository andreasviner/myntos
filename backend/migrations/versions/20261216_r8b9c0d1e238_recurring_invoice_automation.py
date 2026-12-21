"""Add recurring invoice customization, automatic sending settings, and run audit log.

Extends ``recurring_invoice`` with custom-invoice parity fields (PDF style,
currency, bank account, automatic KID preference, buyer business flag, reverse
charge, project reference) and opt-in scheduled automation settings
(``automation_mode``, ``delivery_channel``, EEA email recipient/subject/message,
customer portal link toggle, and last-run status tracking), plus a new
``recurring_invoice_run`` table recording every manual or scheduled execution.

**What it infers:** every existing ``recurring_invoice`` row stays strictly
manual and draft-only (``automation_mode = 'manuell'``,
``delivery_channel = 'auto'``, ``currency_code = 'NOK'``,
``buyer_is_business = true``, ``reverse_charge = false``,
``include_share_link = true``, ``failure_count = 0``), so upgrading never
starts issuing or sending any existing template automatically.

**What it refuses to guess:** whether an existing template should auto-issue
or auto-send, which email address a customer uses, which custom PDF style or
bank account override applies (all left ``NULL`` so they follow the company
defaults until edited).

Revision ID: r8b9c0d1e238
Revises: q7a8b9c0d137
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "r8b9c0d1e238"
down_revision: str | Sequence[str] | None = "q7a8b9c0d137"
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
    cols = _existing_columns("recurring_invoice")
    indexes = _existing_indexes("recurring_invoice")

    new_columns: list[sa.Column[object]] = [
        sa.Column("pdf_style", sa.String(length=24), nullable=True),
        sa.Column(
            "currency_code",
            sa.String(length=3),
            nullable=False,
            server_default="NOK",
        ),
        sa.Column("bank_account_id", sa.Integer(), nullable=True),
        sa.Column("payment_reference_auto", sa.Boolean(), nullable=True),
        sa.Column(
            "buyer_is_business",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "reverse_charge",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("project_reference", sa.String(length=128), nullable=True),
        sa.Column(
            "automation_mode",
            sa.String(length=24),
            nullable=False,
            server_default="manuell",
        ),
        sa.Column(
            "delivery_channel",
            sa.String(length=24),
            nullable=False,
            server_default="auto",
        ),
        sa.Column("recipient_email", sa.String(length=255), nullable=True),
        sa.Column("email_subject", sa.String(length=255), nullable=True),
        sa.Column("email_message", sa.Text(), nullable=True),
        sa.Column(
            "include_share_link",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_status", sa.String(length=24), nullable=True),
        sa.Column("last_run_error", sa.String(length=500), nullable=True),
        sa.Column("last_document_id", sa.Integer(), nullable=True),
        sa.Column("last_attempt_on", sa.Date(), nullable=True),
        sa.Column(
            "failure_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    ]

    missing = [col for col in new_columns if col.name not in cols]
    need_auto_idx = "ix_recurring_invoice_auto_due" not in indexes
    if missing or need_auto_idx:
        with op.batch_alter_table("recurring_invoice") as batch:
            for col in missing:
                batch.add_column(col)
            if "bank_account_id" in {col.name for col in missing}:
                batch.create_foreign_key(
                    "fk_recurring_invoice_bank_account_id_company_bank_account",
                    "company_bank_account",
                    ["bank_account_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "last_document_id" in {col.name for col in missing}:
                batch.create_foreign_key(
                    "fk_recurring_invoice_last_document_id_sales_document",
                    "sales_document",
                    ["last_document_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if "automation_mode" in {col.name for col in missing}:
                batch.create_check_constraint(
                    "automation_mode",
                    "automation_mode IN ('manuell', 'auto_utkast', 'auto_send')",
                )
            if "delivery_channel" in {col.name for col in missing}:
                batch.create_check_constraint(
                    "delivery_channel",
                    "delivery_channel IN ('auto', 'ehf', 'epost', 'ehf_og_epost', 'ingen')",
                )
            if "failure_count" in {col.name for col in missing}:
                batch.create_check_constraint(
                    "failure_count_non_neg",
                    "failure_count >= 0",
                )
            if need_auto_idx:
                batch.create_index(
                    "ix_recurring_invoice_auto_due",
                    ["active", "automation_mode", "next_issue_date"],
                )

    if not _table_exists("recurring_invoice_run"):
        op.create_table(
            "recurring_invoice_run",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("recurring_invoice_id", sa.Integer(), nullable=False),
            sa.Column("sales_document_id", sa.Integer(), nullable=True),
            sa.Column("scheduled_for", sa.Date(), nullable=False),
            sa.Column("trigger", sa.String(length=16), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("delivery_summary", sa.String(length=255), nullable=True),
            sa.Column("error_message", sa.String(length=500), nullable=True),
            sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                "trigger IN ('manuell', 'automatisk')",
                name="trigger",
            ),
            sa.CheckConstraint(
                "status IN ('utkast', 'utstedt', 'sendt', 'delvis_sendt', 'feilet')",
                name="status",
            ),
            sa.ForeignKeyConstraint(
                ["company_id"],
                ["company.id"],
                name="fk_recurring_invoice_run_company_id_company",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["recurring_invoice_id"],
                ["recurring_invoice.id"],
                name="fk_rec_inv_run_template",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["sales_document_id"],
                ["sales_document.id"],
                name="fk_recurring_invoice_run_sales_document_id_sales_document",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_recurring_invoice_run"),
        )
        op.create_index(
            "ix_rec_inv_run_company_tpl",
            "recurring_invoice_run",
            ["company_id", "recurring_invoice_id", "executed_at"],
        )
        op.create_index(
            "ix_rec_inv_run_doc",
            "recurring_invoice_run",
            ["sales_document_id"],
        )


def downgrade() -> None:
    offline = op.get_context().as_sql
    if offline or _table_exists("recurring_invoice_run"):
        op.drop_index("ix_rec_inv_run_doc", table_name="recurring_invoice_run")
        op.drop_index("ix_rec_inv_run_company_tpl", table_name="recurring_invoice_run")
        op.drop_table("recurring_invoice_run")

    cols = _existing_columns("recurring_invoice")
    indexes = _existing_indexes("recurring_invoice")
    drop_names = [
        "failure_count",
        "last_attempt_on",
        "last_document_id",
        "last_run_error",
        "last_run_status",
        "last_sent_at",
        "include_share_link",
        "email_message",
        "email_subject",
        "recipient_email",
        "delivery_channel",
        "automation_mode",
        "project_reference",
        "reverse_charge",
        "buyer_is_business",
        "payment_reference_auto",
        "bank_account_id",
        "currency_code",
        "pdf_style",
    ]
    present = drop_names if offline else [name for name in drop_names if name in cols]
    if present or offline or "ix_recurring_invoice_auto_due" in indexes:
        with op.batch_alter_table("recurring_invoice") as batch:
            if offline or "ix_recurring_invoice_auto_due" in indexes:
                batch.drop_index("ix_recurring_invoice_auto_due")
            if "bank_account_id" in present:
                batch.drop_constraint(
                    "fk_recurring_invoice_bank_account_id_company_bank_account",
                    type_="foreignkey",
                )
            if "last_document_id" in present:
                batch.drop_constraint(
                    "fk_recurring_invoice_last_document_id_sales_document",
                    type_="foreignkey",
                )
            if "automation_mode" in present:
                batch.drop_constraint("automation_mode", type_="check")
            if "delivery_channel" in present:
                batch.drop_constraint("delivery_channel", type_="check")
            if "failure_count" in present:
                batch.drop_constraint("failure_count_non_neg", type_="check")
            for name in present:
                batch.drop_column(name)
