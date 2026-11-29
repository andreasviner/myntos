"""Add travel claims, employee outlays, and ENK kjørebok tables.

Creates ``travel_claim`` and ``travel_claim_item`` for recording Norwegian
reiseregninger (mileage, diett, unsubstantiated nattillegg, receipt outlays),
employee outlays (utlegg), and ENK kjørebok entries in the dedicated ``REISE``
journal.

Explicit short foreign-key constraint names keep every database identifier
within PostgreSQL's 63-byte limit. Links to ``gl_transaction`` and ``app_user``
use ``ON DELETE SET NULL`` so company retention purge deletes expired books
cleanly without RESTRICT deadlocks, while ``company_id`` and ``claim_id``
cascade.

**What it infers:** nothing. Existing companies keep their existing vouchers
and accounts untouched; travel NS 4102 accounts (7100, 7130, 7150, 7160, 7080,
2910) are created on demand when first used.

**What it refuses to guess:** reconstructing travel claims or ENK mileage logs
from historical 7140 or 7000 vouchers. Free-text cashflow vouchers do not carry
structured routes, passenger/trailer supplements, meal deductions, or tax-free
vs taxable splits, so guessing claims from them would fabricate tax records.

Revision ID: e4b7c1a92f63
Revises: d8a3f5c21e70
Create Date: 2026-11-29 03:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e4b7c1a92f63"
down_revision: str | Sequence[str] | None = "e3c9a4b72f18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
KM_TYPE = sa.Numeric(12, 2)


def upgrade() -> None:
    op.create_table(
        "travel_claim",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("claim_number", sa.Integer(), nullable=False),
        sa.Column("claim_type", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("claimant_name", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("purpose", sa.String(length=500), nullable=True),
        sa.Column("departure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("return_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destination", sa.String(length=255), nullable=True),
        sa.Column("rate_scheme", sa.String(length=32), nullable=False),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("tax_free_amount", MONEY, nullable=False),
        sa.Column("taxable_amount", MONEY, nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("payout_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("payout_reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("approved_by_user_id", sa.Integer(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_travel_claim"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_travel_claim_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_travel_claim_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["payout_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_travel_claim_payout_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_travel_claim_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["payout_reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_travel_claim_payout_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["app_user.id"],
            name="fk_travel_claim_approved_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_travel_claim_created_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("company_id", "claim_number", name="uq_travel_claim_company_no"),
        sa.CheckConstraint("claim_number >= 1", name="positive_claim_no"),
        sa.CheckConstraint("total_amount >= 0", name="non_negative_total"),
        sa.CheckConstraint("tax_free_amount >= 0", name="non_negative_tax_free"),
        sa.CheckConstraint("taxable_amount >= 0", name="non_negative_taxable"),
    )
    op.create_index("ix_travel_claim_company_id", "travel_claim", ["company_id"])

    op.create_table(
        "travel_claim_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim_id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("item_kind", sa.String(length=24), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("from_place", sa.String(length=255), nullable=True),
        sa.Column("to_place", sa.String(length=255), nullable=True),
        sa.Column("vehicle_reg", sa.String(length=32), nullable=True),
        sa.Column("km", KM_TYPE, nullable=True),
        sa.Column("passengers", sa.Integer(), nullable=False),
        sa.Column("trailer", sa.Boolean(), nullable=False),
        sa.Column("off_road", sa.Boolean(), nullable=False),
        sa.Column("diett_type", sa.String(length=32), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("breakfast_covered", sa.Boolean(), nullable=False),
        sa.Column("lunch_covered", sa.Boolean(), nullable=False),
        sa.Column("dinner_covered", sa.Boolean(), nullable=False),
        sa.Column("gross_amount", MONEY, nullable=False),
        sa.Column("tax_code", sa.String(length=16), nullable=True),
        sa.Column("account_number", sa.String(length=32), nullable=False),
        sa.Column("tax_free_amount", MONEY, nullable=False),
        sa.Column("taxable_amount", MONEY, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_travel_claim_item"),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["travel_claim.id"],
            name="fk_travel_claim_item_claim",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_travel_claim_item_company",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("claim_id", "line_no", name="uq_travel_item_claim_line"),
        sa.CheckConstraint("line_no >= 1", name="positive_line_no"),
        sa.CheckConstraint("passengers >= 0", name="non_negative_passengers"),
        sa.CheckConstraint("quantity >= 1", name="positive_quantity"),
        sa.CheckConstraint("gross_amount > 0", name="positive_gross"),
        sa.CheckConstraint("tax_free_amount >= 0", name="non_negative_tax_free"),
        sa.CheckConstraint("taxable_amount >= 0", name="non_negative_taxable"),
    )
    op.create_index("ix_travel_claim_item_claim_id", "travel_claim_item", ["claim_id"])
    op.create_index("ix_travel_claim_item_company_id", "travel_claim_item", ["company_id"])
    op.create_index(
        "ix_travel_item_company_date",
        "travel_claim_item",
        ["company_id", "occurred_on"],
    )


def downgrade() -> None:
    op.drop_index("ix_travel_item_company_date", table_name="travel_claim_item")
    op.drop_index("ix_travel_claim_item_company_id", table_name="travel_claim_item")
    op.drop_index("ix_travel_claim_item_claim_id", table_name="travel_claim_item")
    op.drop_table("travel_claim_item")
    op.drop_index("ix_travel_claim_company_id", table_name="travel_claim")
    op.drop_table("travel_claim")
