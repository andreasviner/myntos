"""Add ENK farm tax cards (farm_tax_card) and annual budgets (budget, budget_line).

Creates three strictly company-scoped tables:

1. ``farm_tax_card``: per-year ENK farm tax configuration and balances for
   ``jordbrukskonto`` (skatteloven § 14-82), ``skogOgToemmerkonto`` (§ 14-81),
   and ``jordbruksfradrag`` (§ 8-1) with optional spouse split.
2. ``budget``: one annual budget header per ``(company_id, financial_year)``.
3. ``budget_line``: monthly expected amounts per P&L account (months 1-12),
   cascading from both ``budget`` and ``company``.

**What it infers:** nothing. Existing companies start with no saved farm tax
cards (the API computes live estimates from the ledger and carries forward
previous-year closing balances once saved) and no budgets.

**What it refuses to guess:** statutory jordbrukskonto or tømmerkonto elections
or opening balances from prior systems, or automatic budgets from historical
postings before a user chooses to copy them.

Revision ID: d8f3a1c57e24
Revises: b4e7d2c19a53
Create Date: 2026-11-29 02:10:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8f3a1c57e24"
down_revision: str | Sequence[str] | None = "b4e7d2c19a53"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "farm_tax_card",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("financial_year", sa.Integer(), nullable=False),
        sa.Column("driftsenhet", sa.String(length=120), nullable=False),
        sa.Column("kommunenummer", sa.String(length=4), nullable=True),
        sa.Column("jordbrukskonto_aktiv", sa.Boolean(), nullable=False),
        sa.Column("jordbruk_inngaaende_saldo", sa.Numeric(18, 2), nullable=False),
        sa.Column("jordbruk_overfoert_fra_drift", sa.Numeric(18, 2), nullable=False),
        sa.Column("jordbruk_sats", sa.Numeric(7, 4), nullable=True),
        sa.Column("toemmerkonto_aktiv", sa.Boolean(), nullable=False),
        sa.Column("toemmer_inngaaende_saldo", sa.Numeric(18, 2), nullable=False),
        sa.Column("toemmer_overfoert_fra_skogbruk", sa.Numeric(18, 2), nullable=False),
        sa.Column("toemmer_sats", sa.Numeric(7, 4), nullable=True),
        sa.Column("jordbruksfradrag_vilkaar_oppfylt", sa.Boolean(), nullable=False),
        sa.Column("jordbruksfradrag_grunnlag_overstyrt", sa.Numeric(18, 2), nullable=True),
        sa.Column("ektefelle_andel_prosent", sa.Numeric(5, 2), nullable=False),
        sa.Column(
            "updated_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("company_id", "financial_year", name="uq_farm_tax_card_company_year"),
        sa.CheckConstraint("financial_year BETWEEN 2000 AND 2100", name="year_is_valid"),
        sa.CheckConstraint("ektefelle_andel_prosent BETWEEN 0 AND 100", name="spouse_share_valid"),
    )

    op.create_table(
        "budget",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("financial_year", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("notes", sa.String(length=2000), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("company_id", "financial_year", name="uq_budget_company_year"),
        sa.CheckConstraint("financial_year BETWEEN 2000 AND 2100", name="year_is_valid"),
    )

    op.create_table(
        "budget_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "budget_id",
            sa.Integer(),
            sa.ForeignKey("budget.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("account_number", sa.String(length=32), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.UniqueConstraint(
            "budget_id", "account_number", "month", name="uq_budget_line_acct_month"
        ),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month_is_valid"),
    )
    op.create_index("ix_budget_line_company_budget", "budget_line", ["company_id", "budget_id"])


def downgrade() -> None:
    op.drop_index("ix_budget_line_company_budget", table_name="budget_line")
    op.drop_table("budget_line")
    op.drop_table("budget")
    op.drop_table("farm_tax_card")
