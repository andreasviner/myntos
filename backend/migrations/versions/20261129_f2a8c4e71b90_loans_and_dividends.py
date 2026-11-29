"""Add company loan register, loan event, and AS dividend tables.

Creates ``company_loan``, ``company_loan_event``, ``dividend_decision``, and
``dividend_payout`` for tracking Norwegian business loans (annuity, serial,
and interest-only schedules with drawdown and instalment booking) and AS
dividend resolutions (provision ``8920``/``2800`` and payout ``2800``/``1920``)
in the dedicated ``LAAN`` journal.

Explicit short constraint names keep every database identifier inside
PostgreSQL's 63-byte limit. Links to ``gl_transaction``, ``party``, and
``app_user`` use ``ON DELETE SET NULL`` so company retention purge deletes
expired books cleanly without RESTRICT deadlocks, while ``company_id``,
``loan_id``, and ``decision_id`` cascade.

**What it infers:** nothing. Existing companies keep their existing vouchers
and accounts untouched; loan and dividend NS 4102 accounts (2240, 2255, 2290,
2380, 2800, 8920) are created on demand when first used.

**What it refuses to guess:** reconstructing loan contracts, interest rates,
amortization schedules, or generalforsamling dividend resolutions from
historical vouchers on 2220/8150 or 2800/8920. Free-text vouchers do not carry
nominal rates, repayment method, term length, or statutory dividend kind, so
guessing structured contracts from them would fabricate financial agreements.

Revision ID: f2a8c4e71b90
Revises: f1a8b3d24e91
Create Date: 2026-11-29 04:40:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2a8c4e71b90"
down_revision: str | Sequence[str] | None = "f1a8b3d24e91"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
INTEREST_RATE = sa.Numeric(8, 4)


def upgrade() -> None:
    op.create_table(
        "company_loan",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("lender_name", sa.String(length=200), nullable=False),
        sa.Column("party_id", sa.Integer(), nullable=True),
        sa.Column("loan_type", sa.String(length=24), nullable=False),
        sa.Column("liability_account_number", sa.String(length=32), nullable=False),
        sa.Column("principal_amount", MONEY, nullable=False),
        sa.Column("annual_interest_rate", INTEREST_RATE, nullable=False),
        sa.Column("term_months", sa.Integer(), nullable=False),
        sa.Column("repayment_type", sa.String(length=24), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("first_payment_date", sa.Date(), nullable=False),
        sa.Column("monthly_fee", MONEY, nullable=False),
        sa.Column("drawdown_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_company_loan"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_company_loan_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["party.id"],
            name="fk_company_loan_party",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["drawdown_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_company_loan_drawdown_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_company_loan_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("principal_amount > 0", name="positive_principal"),
        sa.CheckConstraint("annual_interest_rate >= 0", name="non_neg_rate"),
        sa.CheckConstraint("term_months >= 1 AND term_months <= 600", name="valid_term"),
        sa.CheckConstraint("monthly_fee >= 0", name="non_neg_fee"),
    )
    op.create_index("ix_company_loan_company_id", "company_loan", ["company_id"])

    op.create_table(
        "company_loan_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("loan_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("principal_amount", MONEY, nullable=False),
        sa.Column("interest_amount", MONEY, nullable=False),
        sa.Column("fee_amount", MONEY, nullable=False),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_company_loan_event"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_loan_event_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["loan_id"],
            ["company_loan.id"],
            name="fk_loan_event_loan",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_loan_event_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_loan_event_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_loan_event_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("principal_amount >= 0", name="non_neg_principal"),
        sa.CheckConstraint("interest_amount >= 0", name="non_neg_interest"),
        sa.CheckConstraint("fee_amount >= 0", name="non_neg_fee"),
        sa.CheckConstraint("total_amount > 0", name="positive_total"),
    )
    op.create_index("ix_company_loan_event_company_id", "company_loan_event", ["company_id"])
    op.create_index("ix_company_loan_event_loan_id", "company_loan_event", ["loan_id"])
    op.create_index(
        "ix_loan_event_company_date",
        "company_loan_event",
        ["company_id", "event_date"],
    )

    op.create_table(
        "dividend_decision",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("decision_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("provision_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("provision_reversal_pk", sa.Integer(), nullable=True),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_dividend_decision"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_div_decision_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["provision_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_div_decision_prov_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["provision_reversal_pk"],
            ["gl_transaction.id"],
            name="fk_div_decision_prov_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_div_decision_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("fiscal_year >= 2000 AND fiscal_year <= 2100", name="valid_year"),
        sa.CheckConstraint("total_amount > 0", name="positive_amount"),
    )
    op.create_index("ix_dividend_decision_company_id", "dividend_decision", ["company_id"])

    op.create_table(
        "dividend_payout",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("payment_account", sa.String(length=32), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_dividend_payout"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_div_payout_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["dividend_decision.id"],
            name="fk_div_payout_decision",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_div_payout_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_div_payout_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_div_payout_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("amount > 0", name="positive_amount"),
    )
    op.create_index("ix_dividend_payout_company_id", "dividend_payout", ["company_id"])
    op.create_index("ix_dividend_payout_decision_id", "dividend_payout", ["decision_id"])
    op.create_index(
        "ix_div_payout_company_date",
        "dividend_payout",
        ["company_id", "paid_on"],
    )


def downgrade() -> None:
    op.drop_index("ix_div_payout_company_date", table_name="dividend_payout")
    op.drop_index("ix_dividend_payout_decision_id", table_name="dividend_payout")
    op.drop_index("ix_dividend_payout_company_id", table_name="dividend_payout")
    op.drop_table("dividend_payout")

    op.drop_index("ix_dividend_decision_company_id", table_name="dividend_decision")
    op.drop_table("dividend_decision")

    op.drop_index("ix_loan_event_company_date", table_name="company_loan_event")
    op.drop_index("ix_company_loan_event_loan_id", table_name="company_loan_event")
    op.drop_index("ix_company_loan_event_company_id", table_name="company_loan_event")
    op.drop_table("company_loan_event")

    op.drop_index("ix_company_loan_company_id", table_name="company_loan")
    op.drop_table("company_loan")
