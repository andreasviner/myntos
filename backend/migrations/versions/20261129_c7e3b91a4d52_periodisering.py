"""Add accrual schedules and monthly installments (periodisering).

Creates ``accrual_schedule`` and ``accrual_installment`` for spreading prepaid
costs (forskuddsbetalt kostnad) and deferred income (forskuddsfakturert
inntekt) across 2 to 60 monthly periods in the dedicated ``PERIOD`` journal.

Explicit short foreign-key constraint names keep every database identifier
within PostgreSQL's 63-byte limit. Links to ``gl_transaction``, ``party`` and
``app_user`` use ``ON DELETE SET NULL`` so company retention purge deletes
expired books cleanly without RESTRICT deadlocks, while ``company_id`` and
``schedule_id`` cascade.

**What it infers:** nothing. Existing companies keep their existing vouchers
and accounts untouched; default accrual balance accounts (1700, 2900, 2970)
are created on demand when first used.

**What it refuses to guess:** reconstructing accrual schedules from historical
manual vouchers or 1700/2900/2970 postings. Historical manual accruals carry
free-text descriptions with no structured installment count or linkage, so
guessing schedules from them would invent plans that may already be finished
or partially reversed.

Revision ID: c7e3b91a4d52
Revises: a9c4e2b71f38
Create Date: 2026-11-29 00:45:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7e3b91a4d52"
down_revision: str | Sequence[str] | None = "a9c4e2b71f38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
_JSON_LIST = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "accrual_schedule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("result_account_number", sa.String(length=32), nullable=False),
        sa.Column("balance_account_number", sa.String(length=32), nullable=False),
        sa.Column("start_year", sa.Integer(), nullable=False),
        sa.Column("start_month", sa.Integer(), nullable=False),
        sa.Column("months", sa.Integer(), nullable=False),
        sa.Column("for_omklassifisering", sa.Boolean(), nullable=False),
        sa.Column("reclassification_date", sa.Date(), nullable=True),
        sa.Column("reclassification_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reclassification_reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("source_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("party_id", sa.Integer(), nullable=True),
        sa.Column("dimension_value_ids", _JSON_LIST, nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.String(length=500), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_accrual_schedule"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_accrual_schedule_company_id_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reclassification_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_accrual_sched_reclass_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reclassification_reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_accrual_sched_reclass_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_accrual_sched_source_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["party.id"],
            name="fk_accrual_sched_party",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_accrual_sched_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("total_amount > 0", name="positive_amount"),
        sa.CheckConstraint("start_month >= 1 AND start_month <= 12", name="valid_start_month"),
        sa.CheckConstraint("months >= 2 AND months <= 60", name="valid_months"),
    )
    op.create_index("ix_accrual_schedule_company_id", "accrual_schedule", ["company_id"])

    op.create_table(
        "accrual_installment",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("schedule_id", sa.Integer(), nullable=False),
        sa.Column("installment_no", sa.Integer(), nullable=False),
        sa.Column("period_year", sa.Integer(), nullable=False),
        sa.Column("period_month", sa.Integer(), nullable=False),
        sa.Column("posting_date", sa.Date(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_accrual_installment"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_accrual_inst_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["schedule_id"],
            ["accrual_schedule.id"],
            name="fk_accrual_inst_schedule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_accrual_inst_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_accrual_inst_rev_tx",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("schedule_id", "installment_no", name="uq_accrual_inst_schedule_no"),
        sa.CheckConstraint("amount > 0", name="positive_amount"),
        sa.CheckConstraint("period_month >= 1 AND period_month <= 12", name="valid_month"),
        sa.CheckConstraint("installment_no >= 1", name="positive_no"),
    )
    op.create_index("ix_accrual_installment_company_id", "accrual_installment", ["company_id"])
    op.create_index("ix_accrual_installment_schedule_id", "accrual_installment", ["schedule_id"])
    op.create_index(
        "ix_accrual_inst_company_date",
        "accrual_installment",
        ["company_id", "posting_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_accrual_inst_company_date", table_name="accrual_installment")
    op.drop_index("ix_accrual_installment_schedule_id", table_name="accrual_installment")
    op.drop_index("ix_accrual_installment_company_id", table_name="accrual_installment")
    op.drop_table("accrual_installment")
    op.drop_index("ix_accrual_schedule_company_id", table_name="accrual_schedule")
    op.drop_table("accrual_schedule")
