"""Supplier prepayments, payroll travel/variable lines, and NAV refund tracking.

Adds:
1. ``supplier_prepayment`` and ``supplier_prepayment_application`` for advance
   payments to suppliers on NS 4102 accounts ``1480`` / ``1570`` and settlement
   against ``2400`` supplier invoices.
2. ``travel_claim.employee_id`` and ``travel_claim.payroll_run_id`` (both
   ``ON DELETE SET NULL``) so approved AS travel claims can be pulled into a
   ``PayrollRun`` once without double payment and reported on A-melding ``A02``.
3. ``payroll_variable_line`` plus travel/net-deduction totals on ``payroll_run``
   and ``payroll_run_line`` for itemized hourly wages, overtime, bonuses,
   commissions, supplements, and deductions.
4. ``nav_refund_claim`` for tracking employer sykepenger, foreldrepenger, and
   pleiepenger refund claims on accounts ``1579`` / ``5800`` / ``5820`` and
   corresponding ``2770`` / ``5400`` AGA reductions.

On SQLite, ``travel_claim``, ``payroll_run``, and ``payroll_run_line`` are
altered via ``batch_alter_table`` with ``copy_from`` so foreign keys and check
constraints match ``Base.metadata`` identically. On PostgreSQL batch mode alters
in place.

**What it infers:** nothing. Existing travel claims receive ``NULL`` for
``employee_id`` and ``payroll_run_id``; existing payroll runs and run lines
receive ``0.00`` for the new travel and net-deduction columns. No supplier
prepayments or NAV refund claims are synthesized from historical vouchers, and
NS 4102 accounts ``1480``, ``1570``, ``1579``, ``5800``, and ``5820`` are
created on demand when first used.

**What it refuses to guess:** matching historical ``travel_claim`` rows to
``employee`` rows by free-text ``claimant_name``, linking past ``1480``/``1570``
postings to supplier invoices, or reconstructing NAV refund claims from prior
``5800``/``5820`` manual vouchers.

Revision ID: b420e5d9c302
Revises: a410f3c8b201
Create Date: 2026-11-29 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from myntos.db.base import NAMING_CONVENTION

revision: str = "b420e5d9c302"
down_revision: str | Sequence[str] | None = "a410f3c8b201"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(38, 2)
AMOUNT = sa.Numeric(38, 2)
RATE = sa.Numeric(6, 4)
PERCENT = sa.Numeric(6, 2)


def _travel_claim_table(*extra_cols: sa.Column[object], include_new_fks: bool = False) -> sa.Table:
    """``travel_claim`` as ``e4b7c1a92f63`` left it, plus optional new columns/FKs."""
    constraints: list[sa.Constraint] = [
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
    ]
    if include_new_fks:
        constraints.extend(
            (
                sa.ForeignKeyConstraint(
                    ["employee_id"],
                    ["employee.id"],
                    name="fk_travel_claim_employee",
                    ondelete="SET NULL",
                ),
                sa.ForeignKeyConstraint(
                    ["payroll_run_id"],
                    ["payroll_run.id"],
                    name="fk_travel_claim_payroll_run",
                    ondelete="SET NULL",
                ),
            )
        )
    return sa.Table(
        "travel_claim",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("claim_number", sa.Integer(), nullable=False),
        sa.Column("claim_type", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        *extra_cols,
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
        *constraints,
    )


def _payroll_run_table(*extra_cols: sa.Column[object]) -> sa.Table:
    """``payroll_run`` as ``e9b4c7a12f80`` left it, plus optional new columns."""
    return sa.Table(
        "payroll_run",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("payday", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("is_june_settlement", sa.Boolean(), nullable=False),
        sa.Column("halv_skatt", sa.Boolean(), nullable=False),
        sa.Column("aga_zone", sa.String(length=4), nullable=False),
        sa.Column("aga_beregningsregel", sa.String(length=32), nullable=False),
        sa.Column("aga_rate", RATE, nullable=False),
        sa.Column("otp_rate", RATE, nullable=False),
        sa.Column("total_gross", AMOUNT, nullable=False),
        sa.Column("total_holiday_pay_payout", AMOUNT, nullable=False),
        sa.Column("total_vacation_deduction", AMOUNT, nullable=False),
        sa.Column("total_forskuddstrekk", AMOUNT, nullable=False),
        sa.Column("total_net", AMOUNT, nullable=False),
        sa.Column("total_aga", AMOUNT, nullable=False),
        sa.Column("total_feriepenger_accrued", AMOUNT, nullable=False),
        sa.Column("total_aga_feriepenger_accrued", AMOUNT, nullable=False),
        sa.Column("total_otp", AMOUNT, nullable=False),
        *extra_cols,
        sa.Column("transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_transaction_pk", sa.Integer(), nullable=True),
        sa.Column("reversal_reason", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posted_by_user_id", sa.Integer(), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by_user_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_payroll_run"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["transaction_pk"], ["gl_transaction.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["reversal_transaction_pk"], ["gl_transaction.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["posted_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reversed_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month"),
        sa.CheckConstraint("status IN ('utkast', 'bokfort', 'reversert')", name="status"),
        sa.CheckConstraint(
            "aga_zone IN ('1', '1a', '2', '3', '4', '4a', '5')",
            name="aga_zone",
        ),
    )


def _payroll_run_line_table(
    *extra_cols: sa.Column[object], include_new_checks: bool = False
) -> sa.Table:
    """``payroll_run_line`` as ``e9b4c7a12f80`` left it, plus optional new columns/checks."""
    constraints: list[sa.Constraint] = [
        sa.PrimaryKeyConstraint("id", name="pk_payroll_run_line"),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["payroll_run_id"], ["payroll_run.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["employment_id"], ["employment.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("payroll_run_id", "employee_id", name="uq_payroll_line_run_employee"),
        sa.CheckConstraint("base_salary >= 0", name="base_salary"),
        sa.CheckConstraint("bonus >= 0", name="bonus"),
        sa.CheckConstraint("other_taxable >= 0", name="other_taxable"),
        sa.CheckConstraint("vacation_deduction >= 0", name="vacation_deduction"),
        sa.CheckConstraint("holiday_pay_payout >= 0", name="holiday_pay_payout"),
        sa.CheckConstraint("forskuddstrekk >= 0", name="forskuddstrekk"),
    ]
    if include_new_checks:
        constraints.extend(
            (
                sa.CheckConstraint("travel_tax_free >= 0", name="travel_tax_free"),
                sa.CheckConstraint("travel_taxable >= 0", name="travel_taxable"),
                sa.CheckConstraint("net_deduction >= 0", name="net_deduction"),
            )
        )
    return sa.Table(
        "payroll_run_line",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("payroll_run_id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("employment_id", sa.Integer(), nullable=True),
        sa.Column("employee_name", sa.String(length=255), nullable=False),
        sa.Column("skattekort_type", sa.String(length=16), nullable=False),
        sa.Column("skattekort_tabell", sa.String(length=16), nullable=True),
        sa.Column("skattekort_prosent", PERCENT, nullable=True),
        sa.Column("base_salary", AMOUNT, nullable=False),
        sa.Column("bonus", AMOUNT, nullable=False),
        sa.Column("other_taxable", AMOUNT, nullable=False),
        sa.Column("vacation_deduction", AMOUNT, nullable=False),
        sa.Column("holiday_pay_payout", AMOUNT, nullable=False),
        sa.Column("gross_salary", AMOUNT, nullable=False),
        sa.Column("forskuddstrekk", AMOUNT, nullable=False),
        sa.Column("net_pay", AMOUNT, nullable=False),
        sa.Column("feriepenger_basis", AMOUNT, nullable=False),
        sa.Column("feriepenger_rate", RATE, nullable=False),
        sa.Column("feriepenger_accrued", AMOUNT, nullable=False),
        sa.Column("aga_basis", AMOUNT, nullable=False),
        sa.Column("aga_amount", AMOUNT, nullable=False),
        sa.Column("aga_feriepenger_accrued", AMOUNT, nullable=False),
        sa.Column("otp_basis", AMOUNT, nullable=False),
        sa.Column("otp_amount", AMOUNT, nullable=False),
        *extra_cols,
        sa.Column("payslip_storage_key", sa.String(length=255), nullable=True),
        sa.Column("payslip_sha256", sa.String(length=64), nullable=True),
        *constraints,
    )


def upgrade() -> None:
    # 1. Supplier prepayments & applications (1480 / 1570 -> 2400).
    op.create_table(
        "supplier_prepayment",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("party_id", sa.Integer(), nullable=False),
        sa.Column("prepayment_account_code", sa.String(length=32), nullable=False),
        sa.Column("payment_account_code", sa.String(length=32), nullable=False),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("reference", sa.String(length=128), nullable=True),
        sa.Column("voucher_id", sa.Integer(), nullable=False),
        sa.Column("reversed_by_voucher_id", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_supplier_prepayment"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_supp_prep_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["party.id"],
            name="fk_supp_prep_party",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["voucher_id"],
            ["gl_transaction.id"],
            name="fk_supp_prep_voucher",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_voucher_id"],
            ["gl_transaction.id"],
            name="fk_supp_prep_rev_voucher",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_supp_prep_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("amount > 0", name="pos_amount"),
        sa.CheckConstraint("prepayment_account_code IN ('1480', '1570')", name="prep_acct"),
    )
    op.create_index("ix_supplier_prepayment_company_id", "supplier_prepayment", ["company_id"])
    op.create_index("ix_supplier_prepayment_party_id", "supplier_prepayment", ["party_id"])

    op.create_table(
        "supplier_prepayment_application",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("prepayment_id", sa.Integer(), nullable=False),
        sa.Column("supplier_invoice_id", sa.Integer(), nullable=False),
        sa.Column("applied_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("applied_date", sa.Date(), nullable=False),
        sa.Column("voucher_id", sa.Integer(), nullable=False),
        sa.Column("reversed_by_voucher_id", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_supplier_prepayment_application"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_supp_prep_app_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["prepayment_id"],
            ["supplier_prepayment.id"],
            name="fk_supp_prep_app_prep",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_invoice_id"],
            ["supplier_invoice.id"],
            name="fk_supp_prep_app_inv",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["voucher_id"],
            ["gl_transaction.id"],
            name="fk_supp_prep_app_voucher",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_voucher_id"],
            ["gl_transaction.id"],
            name="fk_supp_prep_app_rev_voucher",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_supp_prep_app_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("applied_amount > 0", name="pos_applied"),
    )
    op.create_index(
        "ix_supplier_prepayment_application_company_id",
        "supplier_prepayment_application",
        ["company_id"],
    )
    op.create_index(
        "ix_supplier_prepayment_application_prepayment_id",
        "supplier_prepayment_application",
        ["prepayment_id"],
    )
    op.create_index(
        "ix_supplier_prepayment_application_supplier_invoice_id",
        "supplier_prepayment_application",
        ["supplier_invoice_id"],
    )

    # 2. Travel claim employee & payroll run links.
    with op.batch_alter_table("travel_claim", copy_from=_travel_claim_table()) as batch:
        batch.add_column(sa.Column("employee_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("payroll_run_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_travel_claim_employee", "employee", ["employee_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_travel_claim_payroll_run",
            "payroll_run",
            ["payroll_run_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_travel_claim_employee_id", "travel_claim", ["employee_id"])
    op.create_index("ix_travel_claim_payroll_run_id", "travel_claim", ["payroll_run_id"])

    # 3. Payroll run & run line travel/net-deduction columns + variable lines table.
    with op.batch_alter_table("payroll_run", copy_from=_payroll_run_table()) as batch:
        batch.add_column(
            sa.Column("total_travel_tax_free", AMOUNT, nullable=False, server_default="0.00")
        )
        batch.add_column(
            sa.Column("total_travel_taxable", AMOUNT, nullable=False, server_default="0.00")
        )
        batch.add_column(
            sa.Column("total_net_deduction", AMOUNT, nullable=False, server_default="0.00")
        )

    with op.batch_alter_table(
        "payroll_run_line",
        copy_from=_payroll_run_line_table(),
        naming_convention=NAMING_CONVENTION,
    ) as batch:
        batch.add_column(
            sa.Column("travel_tax_free", AMOUNT, nullable=False, server_default="0.00")
        )
        batch.add_column(sa.Column("travel_taxable", AMOUNT, nullable=False, server_default="0.00"))
        batch.add_column(sa.Column("net_deduction", AMOUNT, nullable=False, server_default="0.00"))
        batch.create_check_constraint("travel_tax_free", "travel_tax_free >= 0")
        batch.create_check_constraint("travel_taxable", "travel_taxable >= 0")
        batch.create_check_constraint("net_deduction", "net_deduction >= 0")

    op.create_table(
        "payroll_variable_line",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("payroll_run_id", sa.Integer(), nullable=False),
        sa.Column("payroll_run_line_id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("hours", sa.Numeric(10, 2), nullable=True),
        sa.Column("rate", sa.Numeric(18, 2), nullable=True),
        sa.Column("amount", AMOUNT, nullable=False),
        sa.Column("feriepenger_eligible", sa.Boolean(), nullable=False),
        sa.Column("is_net_deduction", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_payroll_variable_line"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_payroll_var_line_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["payroll_run_id"],
            ["payroll_run.id"],
            name="fk_payroll_var_line_run",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["payroll_run_line_id"],
            ["payroll_run_line.id"],
            name="fk_payroll_var_line_line",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employee.id"],
            name="fk_payroll_var_line_emp",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "kind IN ('timelonn', 'overtid', 'bonus', 'provisjon', 'tillegg', 'trekk')",
            name="kind",
        ),
        sa.CheckConstraint("amount > 0", name="pos_amount"),
        sa.CheckConstraint("hours IS NULL OR hours > 0", name="pos_hours"),
        sa.CheckConstraint("rate IS NULL OR rate >= 0", name="non_neg_rate"),
    )
    op.create_index(
        "ix_payroll_var_line_company_run",
        "payroll_variable_line",
        ["company_id", "payroll_run_id"],
    )
    op.create_index(
        "ix_payroll_var_line_run_line",
        "payroll_variable_line",
        ["payroll_run_line_id"],
    )

    # 4. NAV sykepenger / foreldrepenger / pleiepenger refund claims (1579 / 5800 / 5820).
    op.create_table(
        "nav_refund_claim",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("booked_date", sa.Date(), nullable=False),
        sa.Column("paid_date", sa.Date(), nullable=True),
        sa.Column("refund_amount", AMOUNT, nullable=False),
        sa.Column("feriepenger_refund_amount", AMOUNT, nullable=False),
        sa.Column("aga_rate", RATE, nullable=False),
        sa.Column("aga_refund_amount", AMOUNT, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("accrual_voucher_id", sa.Integer(), nullable=True),
        sa.Column("payout_voucher_id", sa.Integer(), nullable=True),
        sa.Column("reversed_by_voucher_id", sa.Integer(), nullable=True),
        sa.Column("payout_reversal_voucher_id", sa.Integer(), nullable=True),
        sa.Column("reference", sa.String(length=128), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_nav_refund_claim"),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name="fk_nav_refund_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employee.id"],
            name="fk_nav_refund_employee",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["accrual_voucher_id"],
            ["gl_transaction.id"],
            name="fk_nav_refund_accrual_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["payout_voucher_id"],
            ["gl_transaction.id"],
            name="fk_nav_refund_payout_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_voucher_id"],
            ["gl_transaction.id"],
            name="fk_nav_refund_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["payout_reversal_voucher_id"],
            ["gl_transaction.id"],
            name="fk_nav_refund_payout_rev_tx",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["app_user.id"],
            name="fk_nav_refund_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "kind IN ('sykepenger', 'foreldrepenger', 'pleiepenger')",
            name="kind",
        ),
        sa.CheckConstraint(
            "status IN ('registrert', 'bokfort', 'utbetalt', 'reversert')",
            name="status",
        ),
        sa.CheckConstraint("period_to >= period_from", name="period_order"),
        sa.CheckConstraint("refund_amount > 0", name="pos_refund"),
        sa.CheckConstraint("feriepenger_refund_amount >= 0", name="non_neg_fp"),
        sa.CheckConstraint("aga_rate >= 0 AND aga_rate <= 0.3000", name="aga_rate"),
        sa.CheckConstraint("aga_refund_amount >= 0", name="non_neg_aga"),
    )
    op.create_index("ix_nav_refund_claim_company_id", "nav_refund_claim", ["company_id"])
    op.create_index("ix_nav_refund_claim_employee_id", "nav_refund_claim", ["employee_id"])
    op.create_index(
        "ix_nav_refund_company_booked",
        "nav_refund_claim",
        ["company_id", "booked_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_nav_refund_company_booked", table_name="nav_refund_claim")
    op.drop_index("ix_nav_refund_claim_employee_id", table_name="nav_refund_claim")
    op.drop_index("ix_nav_refund_claim_company_id", table_name="nav_refund_claim")
    op.drop_table("nav_refund_claim")

    op.drop_index("ix_payroll_var_line_run_line", table_name="payroll_variable_line")
    op.drop_index("ix_payroll_var_line_company_run", table_name="payroll_variable_line")
    op.drop_table("payroll_variable_line")

    with op.batch_alter_table(
        "payroll_run_line",
        copy_from=_payroll_run_line_table(
            sa.Column("travel_tax_free", AMOUNT, nullable=False, server_default="0.00"),
            sa.Column("travel_taxable", AMOUNT, nullable=False, server_default="0.00"),
            sa.Column("net_deduction", AMOUNT, nullable=False, server_default="0.00"),
            include_new_checks=True,
        ),
        naming_convention=NAMING_CONVENTION,
    ) as batch:
        batch.drop_constraint("ck_payroll_run_line_net_deduction", type_="check")
        batch.drop_constraint("ck_payroll_run_line_travel_taxable", type_="check")
        batch.drop_constraint("ck_payroll_run_line_travel_tax_free", type_="check")
        batch.drop_column("net_deduction")
        batch.drop_column("travel_taxable")
        batch.drop_column("travel_tax_free")

    with op.batch_alter_table(
        "payroll_run",
        copy_from=_payroll_run_table(
            sa.Column("total_travel_tax_free", AMOUNT, nullable=False, server_default="0.00"),
            sa.Column("total_travel_taxable", AMOUNT, nullable=False, server_default="0.00"),
            sa.Column("total_net_deduction", AMOUNT, nullable=False, server_default="0.00"),
        ),
    ) as batch:
        batch.drop_column("total_net_deduction")
        batch.drop_column("total_travel_taxable")
        batch.drop_column("total_travel_tax_free")

    op.drop_index("ix_travel_claim_payroll_run_id", table_name="travel_claim")
    op.drop_index("ix_travel_claim_employee_id", table_name="travel_claim")
    with op.batch_alter_table(
        "travel_claim",
        copy_from=_travel_claim_table(
            sa.Column("employee_id", sa.Integer(), nullable=True),
            sa.Column("payroll_run_id", sa.Integer(), nullable=True),
            include_new_fks=True,
        ),
    ) as batch:
        batch.drop_constraint("fk_travel_claim_payroll_run", type_="foreignkey")
        batch.drop_constraint("fk_travel_claim_employee", type_="foreignkey")
        batch.drop_column("payroll_run_id")
        batch.drop_column("employee_id")

    op.drop_index(
        "ix_supplier_prepayment_application_supplier_invoice_id",
        table_name="supplier_prepayment_application",
    )
    op.drop_index(
        "ix_supplier_prepayment_application_prepayment_id",
        table_name="supplier_prepayment_application",
    )
    op.drop_index(
        "ix_supplier_prepayment_application_company_id",
        table_name="supplier_prepayment_application",
    )
    op.drop_table("supplier_prepayment_application")

    op.drop_index("ix_supplier_prepayment_party_id", table_name="supplier_prepayment")
    op.drop_index("ix_supplier_prepayment_company_id", table_name="supplier_prepayment")
    op.drop_table("supplier_prepayment")
