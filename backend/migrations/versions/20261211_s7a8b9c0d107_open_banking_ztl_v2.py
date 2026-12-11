"""Add ZTL V2 Open Banking / PSD2 tables and consent metadata columns.

Extends ``bank_consent`` with bank BIC, display name, branch, business/private
usage, raw provider status, SCA method, ``last_ztl_request_id``, and
``revoked_at`` so live PSD2 consents track full ZTL V2 lifecycle state.

Creates four new tables:
- ``bank_onboarding``: per-company KYC/agreement onboarding and signer status.
- ``bank_connected_account``: per-consent bank-assigned AIS account IDs,
  real-time booked/available balances, and ``CompanyBankAccount`` links.
- ``bank_payment_instruction``: persisted domestic, cross-border/FX, and
  payroll instructions with separate BankID SCA approval and cancellation state.
- ``bank_webhook_event``: idempotency ledger for verified inbound ZTL webhooks.

**What it infers:** every existing row in ``bank_consent`` receives
``usage = 'BUSINESS'`` and ``NULL`` for the new optional bank/SCA/revocation
columns, which preserves all existing consents untouched.

**What it refuses to guess:** on downgrade, how to preserve live onboarding,
connected-account, payment-instruction, or webhook records once those tables
are dropped. Downgrade raises if any of the four new tables contains rows.

Revision ID: s7a8b9c0d107
Revises: r6f7a8b9c006
Create Date: 2026-12-11 12:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "s7a8b9c0d107"
down_revision: str | Sequence[str] | None = "r6f7a8b9c006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_PAYLOAD = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
_MONEY = sa.Numeric(14, 2)


def upgrade() -> None:
    with op.batch_alter_table("bank_consent") as batch:
        batch.add_column(sa.Column("bic", sa.String(length=11), nullable=True))
        batch.add_column(sa.Column("bank_name", sa.String(length=140), nullable=True))
        batch.add_column(sa.Column("bank_branch", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column(
                "usage",
                sa.String(length=16),
                nullable=False,
                server_default="BUSINESS",
            )
        )
        batch.add_column(sa.Column("provider_status", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("sca_type", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("last_ztl_request_id", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "bank_onboarding",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_onboard_company"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=24), nullable=False, server_default="ztl"),
        sa.Column("country_code", sa.String(length=2), nullable=False, server_default="NO"),
        sa.Column("organization_number", sa.String(length=32), nullable=False),
        sa.Column("external_onboarding_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="Created"),
        sa.Column("signing_status", sa.String(length=32), nullable=True),
        sa.Column("signers_json", _JSON_PAYLOAD, nullable=False),
        sa.Column("onboarding_url", sa.String(length=1024), nullable=True),
        sa.Column("redirect_url", sa.String(length=1024), nullable=True),
        sa.Column("international_payments_status", sa.String(length=32), nullable=True),
        sa.Column("international_payments_url", sa.String(length=1024), nullable=True),
        sa.Column("last_ztl_request_id", sa.String(length=64), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_onboard_user"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
    )
    op.create_index(
        "ix_bank_onboarding_company_prov", "bank_onboarding", ["company_id", "provider"]
    )
    op.create_index("ix_bank_onboarding_ext_id", "bank_onboarding", ["external_onboarding_id"])

    op.create_table(
        "bank_connected_account",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_conn_acct_company"),
            nullable=False,
        ),
        sa.Column(
            "consent_id",
            sa.Integer(),
            sa.ForeignKey("bank_consent.id", ondelete="CASCADE", name="fk_bank_conn_acct_consent"),
            nullable=False,
        ),
        sa.Column(
            "company_bank_account_id",
            sa.Integer(),
            sa.ForeignKey(
                "company_bank_account.id", ondelete="SET NULL", name="fk_bank_conn_acct_ba"
            ),
            nullable=True,
        ),
        sa.Column("provider", sa.String(length=24), nullable=False, server_default="ztl"),
        sa.Column("external_account_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=140), nullable=True),
        sa.Column("bic", sa.String(length=11), nullable=True),
        sa.Column("bban", sa.String(length=34), nullable=True),
        sa.Column("iban", sa.String(length=34), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("account_type", sa.String(length=64), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="NOK"),
        sa.Column("owner_name", sa.String(length=140), nullable=True),
        sa.Column("booked_balance", _MONEY, nullable=True),
        sa.Column("available_balance", _MONEY, nullable=True),
        sa.Column("balance_currency", sa.String(length=3), nullable=True),
        sa.Column("balance_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
        sa.UniqueConstraint("consent_id", "external_account_id", name="uq_bank_conn_acct_ext"),
    )
    op.create_index(
        "ix_bank_conn_acct_company", "bank_connected_account", ["company_id", "provider"]
    )

    op.create_table(
        "bank_payment_instruction",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_pay_instr_company"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=24), nullable=False, server_default="ztl"),
        sa.Column("kind", sa.String(length=20), nullable=False, server_default="domestic"),
        sa.Column("basket_group_id", sa.String(length=64), nullable=True),
        sa.Column(
            "payment_batch_id",
            sa.Integer(),
            sa.ForeignKey("payment_batch.id", ondelete="SET NULL", name="fk_bank_pay_instr_batch"),
            nullable=True,
        ),
        sa.Column(
            "payment_batch_item_id",
            sa.Integer(),
            sa.ForeignKey(
                "payment_batch_item.id", ondelete="SET NULL", name="fk_bank_pay_instr_bitem"
            ),
            nullable=True,
        ),
        sa.Column(
            "consent_id",
            sa.Integer(),
            sa.ForeignKey("bank_consent.id", ondelete="SET NULL", name="fk_bank_pay_instr_consent"),
            nullable=True,
        ),
        sa.Column(
            "connected_account_id",
            sa.Integer(),
            sa.ForeignKey(
                "bank_connected_account.id", ondelete="SET NULL", name="fk_bank_pay_instr_acct"
            ),
            nullable=True,
        ),
        sa.Column(
            "payroll_run_id",
            sa.Integer(),
            sa.ForeignKey("payroll_run.id", ondelete="SET NULL", name="fk_bank_pay_instr_prun"),
            nullable=True,
        ),
        sa.Column("external_payment_id", sa.String(length=128), nullable=True),
        sa.Column("external_approval_id", sa.String(length=128), nullable=True),
        sa.Column("external_cancellation_id", sa.String(length=128), nullable=True),
        sa.Column("end_to_end_id", sa.String(length=64), nullable=False),
        sa.Column("source_account", sa.String(length=34), nullable=False),
        sa.Column("source_currency", sa.String(length=3), nullable=False, server_default="NOK"),
        sa.Column("creditor_name", sa.String(length=140), nullable=False),
        sa.Column("creditor_account", sa.String(length=34), nullable=False),
        sa.Column("creditor_bic", sa.String(length=11), nullable=True),
        sa.Column("creditor_country", sa.String(length=2), nullable=False, server_default="NO"),
        sa.Column("amount", _MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="NOK"),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column(
            "remittance_type", sa.String(length=20), nullable=False, server_default="message"
        ),
        sa.Column("kid", sa.String(length=25), nullable=True),
        sa.Column("message", sa.String(length=255), nullable=True),
        sa.Column("purpose_code", sa.String(length=8), nullable=True),
        sa.Column("cost_amount", _MONEY, nullable=True),
        sa.Column("cost_currency", sa.String(length=3), nullable=True),
        sa.Column("exchange_rate", sa.String(length=32), nullable=True),
        sa.Column("quote_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_forward", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("fx_terms_accepted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "insufficient_balance_warned", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="Unsigned"),
        sa.Column("status_reason", sa.String(length=64), nullable=True),
        sa.Column("status_reason_text", sa.String(length=500), nullable=True),
        sa.Column("approval_status", sa.String(length=32), nullable=True),
        sa.Column("approval_url", sa.String(length=1024), nullable=True),
        sa.Column("cancellation_status", sa.String(length=32), nullable=True),
        sa.Column("cancellation_url", sa.String(length=1024), nullable=True),
        sa.Column("payroll_transactions_json", _JSON_PAYLOAD, nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.String(length=500), nullable=True),
        sa.Column("last_ztl_request_id", sa.String(length=64), nullable=True),
        sa.Column("last_status_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_pay_instr_user"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
        sa.CheckConstraint("kind IN ('domestic','cross_border','payroll')", name="kind"),
        sa.CheckConstraint("amount > 0", name="pos_amount"),
    )
    op.create_index(
        "ix_bank_pay_instr_company_at", "bank_payment_instruction", ["company_id", "created_at"]
    )
    op.create_index("ix_bank_pay_instr_ext_id", "bank_payment_instruction", ["external_payment_id"])

    op.create_table(
        "bank_webhook_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=24), nullable=False, server_default="ztl"),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("delivery_id", sa.String(length=128), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("provider", "event_id", name="uq_bank_webhook_event_id"),
    )
    op.create_index("ix_bank_webhook_event_res", "bank_webhook_event", ["provider", "resource_id"])


def downgrade() -> None:
    bind = op.get_bind()
    for table in (
        "bank_webhook_event",
        "bank_payment_instruction",
        "bank_connected_account",
        "bank_onboarding",
    ):
        count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one()  # noqa: S608
        if count:
            raise RuntimeError(
                f"Cannot downgrade s7a8b9c0d107: {table} holds {count} row(s) that would be lost."
            )

    op.drop_index("ix_bank_webhook_event_res", table_name="bank_webhook_event")
    op.drop_table("bank_webhook_event")
    op.drop_index("ix_bank_pay_instr_ext_id", table_name="bank_payment_instruction")
    op.drop_index("ix_bank_pay_instr_company_at", table_name="bank_payment_instruction")
    op.drop_table("bank_payment_instruction")
    op.drop_index("ix_bank_conn_acct_company", table_name="bank_connected_account")
    op.drop_table("bank_connected_account")
    op.drop_index("ix_bank_onboarding_ext_id", table_name="bank_onboarding")
    op.drop_index("ix_bank_onboarding_company_prov", table_name="bank_onboarding")
    op.drop_table("bank_onboarding")

    with op.batch_alter_table("bank_consent") as batch:
        batch.drop_column("revoked_at")
        batch.drop_column("last_ztl_request_id")
        batch.drop_column("sca_type")
        batch.drop_column("provider_status")
        batch.drop_column("usage")
        batch.drop_column("bank_branch")
        batch.drop_column("bank_name")
        batch.drop_column("bic")
