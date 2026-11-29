"""Add company VAT end date, multi-voucher bank matching, and fixed-asset accounting events.

Four schema changes for Wave 4 Track 4A:

1. ``company.vat_registered_until``: nullable ``Date`` recording the last day
   a deregistered (or deregistering) company was registered in
   Merverdiavgiftsregisteret so entries and late invoices dated on or before
   that day keep VAT codes.
2. ``bank_line_voucher_match``: join table linking one ``bank_statement_line``
   to two or more existing posted ``gl_transaction`` vouchers whose
   bank-account movements sum to the bank line to the exact øre. Unique on
   ``transaction_pk`` so a voucher cannot be matched twice.
3. ``fixed_asset`` accounting depreciation columns:
   ``accounting_depreciation_method`` (``'saldo'`` default or
   ``'linear_monthly'``), ``useful_life_months``, ``residual_value``
   (default ``0.00``), and ``depreciation_start_date``, with check constraints.
4. ``fixed_asset_accounting_event``: audit table linking posted monthly
   straight-line accounting depreciation and impairment write-down
   (``nedskrivning``) vouchers in journal ``AVSKR`` to their ``fixed_asset``
   rows, with a partial unique index preventing duplicate standing monthly
   depreciation for the same ``(asset_id, period_year, period_month)``.

All foreign keys use ``ON DELETE CASCADE`` or ``ON DELETE SET NULL`` so GDPR
company retention purge deletes expired companies cleanly without RESTRICT
deadlocks. Explicit short constraint names keep every identifier within
PostgreSQL's 63-byte limit.

**What it infers:**

- Existing ``fixed_asset`` rows receive ``accounting_depreciation_method =
  'saldo'`` and ``residual_value = 0.00``, preserving their existing tax-saldo
  accounting behaviour unchanged.

**What it refuses to guess:**

- ``company.vat_registered_until`` for existing companies (left ``NULL``:
  whether an unregistered company was previously VAT-registered, or when a
  registered company will deregister, is a fact only the user or
  Merverdiavgiftsregisteret knows).
- Straight-line useful life in months, residual values, or historical
  impairment write-downs for existing fixed assets (left ``NULL`` / empty).
- Multi-voucher reconciliations for previously unmatched bank statement lines
  (table starts empty).

Revision ID: a410f3c8b201
Revises: f2a8c4e71b90
Create Date: 2026-11-29 11:45:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from myntos.db.base import NAMING_CONVENTION

revision: str = "a410f3c8b201"
down_revision: str | Sequence[str] | None = "f2a8c4e71b90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
_FIXED_ASSET_INDEX = "ix_fixed_asset_company"
_MONTHLY_ACTIVE_WHERE = "event_type = 'linear_monthly' AND reversal_transaction_pk IS NULL"


def _fixed_asset_table(*, include_new: bool) -> sa.Table:
    """Explicit ``fixed_asset`` shape for SQLite batch rebuilds.

    SQLite does not preserve CHECK constraint names during reflection, so
    declaring the table with ``NAMING_CONVENTION`` keeps every constraint name
    identical to ``Base.metadata``.
    """
    items: list[sa.SchemaItem] = [
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("saldogruppe", sa.String(length=16), nullable=False),
        sa.Column("rate_variant", sa.String(length=32), nullable=True),
        sa.Column("account_number", sa.String(length=32), nullable=False),
        sa.Column("acquired_on", sa.Date(), nullable=False),
        sa.Column("cost", MONEY, nullable=False),
        sa.Column("grant", MONEY, nullable=False),
        sa.Column("grant_reduces_cost", sa.Boolean(), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("building_id", sa.Integer(), nullable=True),
        sa.Column("opening_year", sa.Integer(), nullable=True),
        sa.Column("opening_value", MONEY, nullable=True),
        sa.Column("useful_life_years", sa.Integer(), nullable=True),
    ]
    if include_new:
        items.extend(
            [
                sa.Column(
                    "accounting_depreciation_method",
                    sa.String(length=24),
                    nullable=False,
                    server_default="saldo",
                ),
                sa.Column("useful_life_months", sa.Integer(), nullable=True),
                sa.Column(
                    "residual_value",
                    MONEY,
                    nullable=False,
                    server_default="0.00",
                ),
                sa.Column("depreciation_start_date", sa.Date(), nullable=True),
            ]
        )
    items.extend(
        [
            sa.Column("disposed_on", sa.Date(), nullable=True),
            sa.Column("disposal_proceeds", MONEY, nullable=True),
            sa.Column("note", sa.String(length=1000), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("created_by_user_id", sa.Integer(), nullable=True),
            sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["transaction_pk"], ["gl_transaction.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["building_id"], ["fixed_asset.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        ]
    )
    if include_new:
        items.extend(
            [
                sa.CheckConstraint(
                    "accounting_depreciation_method IN ('saldo', 'linear_monthly')",
                    name="valid_acct_method",
                ),
                sa.CheckConstraint(
                    "useful_life_months IS NULL OR "
                    "(useful_life_months >= 1 AND useful_life_months <= 1200)",
                    name="valid_life_months",
                ),
                sa.CheckConstraint("residual_value >= 0", name="residual_non_neg"),
            ]
        )
    return sa.Table("fixed_asset", sa.MetaData(naming_convention=NAMING_CONVENTION), *items)


def upgrade() -> None:
    # 1. Company VAT deregistration end date
    op.add_column("company", sa.Column("vat_registered_until", sa.Date(), nullable=True))

    # 2. Multi-voucher bank matching join table
    op.create_table(
        "bank_line_voucher_match",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("bank_line_id", sa.Integer(), nullable=False),
        sa.Column("transaction_pk", sa.Integer(), nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("matched_by_user_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["bank_line_id"], ["bank_statement_line.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["transaction_pk"], ["gl_transaction.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["matched_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transaction_pk", name="uq_bank_line_voucher_match_tx"),
    )
    op.create_index("ix_bank_line_voucher_match_company", "bank_line_voucher_match", ["company_id"])
    op.create_index("ix_bank_line_voucher_match_line", "bank_line_voucher_match", ["bank_line_id"])

    # 3. Fixed asset accounting depreciation fields & check constraints
    op.drop_index(_FIXED_ASSET_INDEX, table_name="fixed_asset")
    with op.batch_alter_table(
        "fixed_asset", copy_from=_fixed_asset_table(include_new=False)
    ) as batch:
        batch.add_column(
            sa.Column(
                "accounting_depreciation_method",
                sa.String(length=24),
                nullable=False,
                server_default="saldo",
            )
        )
        batch.add_column(sa.Column("useful_life_months", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("residual_value", MONEY, nullable=False, server_default="0.00"))
        batch.add_column(sa.Column("depreciation_start_date", sa.Date(), nullable=True))
        batch.create_check_constraint(
            "valid_acct_method",
            "accounting_depreciation_method IN ('saldo', 'linear_monthly')",
        )
        batch.create_check_constraint(
            "valid_life_months",
            "useful_life_months IS NULL OR "
            "(useful_life_months >= 1 AND useful_life_months <= 1200)",
        )
        batch.create_check_constraint("residual_non_neg", "residual_value >= 0")
    op.create_index(_FIXED_ASSET_INDEX, "fixed_asset", ["company_id"])

    # 4. Fixed asset accounting depreciation and write-down event table
    op.create_table(
        "fixed_asset_accounting_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("asset_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("period_year", sa.Integer(), nullable=False),
        sa.Column("period_month", sa.Integer(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("expense_account_number", sa.String(length=32), nullable=False),
        sa.Column("asset_account_number", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=True),
        sa.Column("transaction_pk", sa.Integer(), nullable=False),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_reason", sa.String(length=1000), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_fa_acct_event_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["fixed_asset.id"],
            name="fk_fa_acct_event_asset",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_pk"],
            ["gl_transaction.id"],
            name="fk_fa_acct_event_tx",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"],
            ["gl_transaction.id"],
            name="fk_fa_acct_event_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_fa_acct_event_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "event_type IN ('linear_monthly', 'nedskrivning')",
            name="valid_event_type",
        ),
        sa.CheckConstraint("amount > 0", name="amount_positive"),
        sa.CheckConstraint("period_month >= 1 AND period_month <= 12", name="valid_month"),
    )
    op.create_index(
        "uq_fa_acct_monthly_active",
        "fixed_asset_accounting_event",
        ["asset_id", "period_year", "period_month"],
        unique=True,
        sqlite_where=sa.text(_MONTHLY_ACTIVE_WHERE),
        postgresql_where=sa.text(_MONTHLY_ACTIVE_WHERE),
    )
    op.create_index(
        "ix_fa_acct_event_company_ym",
        "fixed_asset_accounting_event",
        ["company_id", "period_year", "period_month"],
    )
    op.create_index(
        "ix_fa_acct_event_asset",
        "fixed_asset_accounting_event",
        ["asset_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_fa_acct_event_asset", table_name="fixed_asset_accounting_event")
    op.drop_index("ix_fa_acct_event_company_ym", table_name="fixed_asset_accounting_event")
    op.drop_index("uq_fa_acct_monthly_active", table_name="fixed_asset_accounting_event")
    op.drop_table("fixed_asset_accounting_event")

    op.drop_index(_FIXED_ASSET_INDEX, table_name="fixed_asset")
    with op.batch_alter_table(
        "fixed_asset", copy_from=_fixed_asset_table(include_new=True)
    ) as batch:
        batch.drop_constraint("residual_non_neg", type_="check")
        batch.drop_constraint("valid_life_months", type_="check")
        batch.drop_constraint("valid_acct_method", type_="check")
        batch.drop_column("depreciation_start_date")
        batch.drop_column("residual_value")
        batch.drop_column("useful_life_months")
        batch.drop_column("accounting_depreciation_method")
    op.create_index(_FIXED_ASSET_INDEX, "fixed_asset", ["company_id"])

    op.drop_index("ix_bank_line_voucher_match_line", table_name="bank_line_voucher_match")
    op.drop_index("ix_bank_line_voucher_match_company", table_name="bank_line_voucher_match")
    op.drop_table("bank_line_voucher_match")

    op.drop_column("company", "vat_registered_until")
