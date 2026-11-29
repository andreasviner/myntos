"""Payroll (lønn) and A-melding (A02/A03/A07) tables.

Creates seven strictly company-scoped tables (every ``company_id`` is
``NOT NULL`` with ``ON DELETE CASCADE`` and every ``app_user`` actor FK is
nullable with ``ON DELETE SET NULL``):

1. ``payroll_settings``: per-company underenhet orgnr, AGA zone (1, 1a, 2, 3,
   4, 4a, 5) and rule (generelleNaeringer / landbruk), default feriepenger rate,
   OTP rate/provider, and default payday day.
2. ``employee``: company employees with Fernet-encrypted fødselsnummer
   (``fnr_encrypted``), keyed per-company HMAC-SHA256 digest (``fnr_hmac``),
   masked display string (``fnr_masked``), optional payout bank account, and
   electronic/manual tax-card snapshot. Plaintext ``fnr`` is never stored.
3. ``employment``: A-melding employment relationships (arbeidsforhold) with
   STYRK-08 occupation code, FTE%, weekly hours, fixed monthly salary, and
   start/end dates.
4. ``payroll_run``: monthly payroll runs (``utkast`` / ``bokfort`` /
   ``reversert``), snapshotted AGA/OTP rates and totals, and immutable links to
   the posted and reversed ``LONN`` vouchers.
5. ``payroll_run_line``: per-employee calculated line items inside a payroll
   run, plus archived payslip PDF storage key and SHA-256 checksum.
6. ``amelding_submission``: monthly A02 submissions to Skatteetaten, A03 status
   and payment details (KID, account ``76940524802``, due dates), and archived
   A02/A03 storage keys.
7. ``amelding_reconciliation``: persisted A07 avstemmingsrapport comparisons
   against posted ``LONN`` ledger accounts 5000, 2600, and 2770.

**What it infers:**

- Nothing about existing companies. Zero-employee companies receive no
  ``payroll_settings`` row, no payroll accounts (created on demand via
  ``LONN_ACCOUNTS``), and no monthly A-melding deadlines on ``/frister/``.

**What it refuses to guess:**

- Underenhet organisation numbers, employee national IDs, tax cards, salaries,
  AGA zones, or historical A-melding filings prior to Myntos.

Revision ID: e9b4c7a12f80
Revises: e4b7c9d2f1a8
Create Date: 2026-11-29 03:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9b4c7a12f80"
down_revision: str | Sequence[str] | None = "e4b7c9d2f1a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AMOUNT = sa.Numeric(38, 2)
RATE = sa.Numeric(6, 4)
PERCENT = sa.Numeric(6, 2)


def upgrade() -> None:
    op.create_table(
        "payroll_settings",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("underenhet_orgnr", sa.String(length=9), nullable=True),
        sa.Column("aga_zone", sa.String(length=4), nullable=False),
        sa.Column("aga_beregningsregel", sa.String(length=32), nullable=False),
        sa.Column("default_feriepenger_rate", RATE, nullable=False),
        sa.Column("otp_rate", RATE, nullable=False),
        sa.Column("otp_provider_name", sa.String(length=128), nullable=True),
        sa.Column("otp_provider_orgnr", sa.String(length=9), nullable=True),
        sa.Column("default_payday_day", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.UniqueConstraint("company_id", name="uq_payroll_settings_company_id"),
        sa.CheckConstraint(
            "aga_zone IN ('1', '1a', '2', '3', '4', '4a', '5')",
            name="aga_zone",
        ),
        sa.CheckConstraint(
            "aga_beregningsregel IN ('generelleNaeringer', 'landbruk')",
            name="aga_rule",
        ),
        sa.CheckConstraint(
            "default_feriepenger_rate >= 0 AND default_feriepenger_rate <= 0.3000",
            name="feriepenger_rate",
        ),
        sa.CheckConstraint("otp_rate >= 0 AND otp_rate <= 0.2500", name="otp_rate"),
        sa.CheckConstraint("default_payday_day BETWEEN 1 AND 31", name="payday_day"),
    )

    op.create_table(
        "employee",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("employee_number", sa.String(length=32), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("bank_account", sa.String(length=11), nullable=True),
        sa.Column("fnr_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("fnr_hmac", sa.String(length=64), nullable=False),
        sa.Column("fnr_masked", sa.String(length=16), nullable=False),
        sa.Column("birth_date", sa.Date(), nullable=True),
        sa.Column("address_line", sa.String(length=255), nullable=True),
        sa.Column("postal_code", sa.String(length=16), nullable=True),
        sa.Column("city", sa.String(length=128), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("skattekort_type", sa.String(length=16), nullable=False),
        sa.Column("skattekort_year", sa.Integer(), nullable=True),
        sa.Column("skattekort_tabell", sa.String(length=16), nullable=True),
        sa.Column("skattekort_prosent", PERCENT, nullable=True),
        sa.Column("skattekort_frikort_belop", AMOUNT, nullable=True),
        sa.Column("skattekort_frikort_brukt", AMOUNT, nullable=False),
        sa.Column("skattekort_source", sa.String(length=16), nullable=True),
        sa.Column("skattekort_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("skattekort_identifikator", sa.String(length=64), nullable=True),
        sa.Column("feriepenger_rate", RATE, nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "fnr_hmac", name="uq_employee_company_fnr_hmac"),
        sa.CheckConstraint(
            "skattekort_type IN ('mangler', 'tabellkort', 'prosentkort', 'frikort', 'kildeskatt')",
            name="skattekort_type",
        ),
        sa.CheckConstraint(
            "skattekort_prosent IS NULL OR (skattekort_prosent >= 0 AND skattekort_prosent <= 100)",
            name="skattekort_prosent",
        ),
        sa.CheckConstraint("skattekort_frikort_brukt >= 0", name="frikort_brukt"),
    )
    op.create_index("ix_employee_company_active", "employee", ["company_id", "is_active"])

    op.create_table(
        "employment",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.Integer(),
            sa.ForeignKey("employee.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("arbeidsforhold_id", sa.String(length=64), nullable=False),
        sa.Column("employment_type", sa.String(length=64), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("end_reason", sa.String(length=64), nullable=True),
        sa.Column("occupation_code", sa.String(length=7), nullable=False),
        sa.Column("fte_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("hours_per_week", sa.Numeric(5, 2), nullable=False),
        sa.Column("salary_type", sa.String(length=16), nullable=False),
        sa.Column("monthly_salary", AMOUNT, nullable=False),
        sa.Column("remuneration_type", sa.String(length=32), nullable=False),
        sa.Column("working_time_scheme", sa.String(length=32), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "arbeidsforhold_id", name="uq_employment_company_af_id"),
        sa.CheckConstraint("fte_percent >= 0 AND fte_percent <= 100", name="fte_percent"),
        sa.CheckConstraint("hours_per_week > 0 AND hours_per_week <= 168", name="hours_per_week"),
        sa.CheckConstraint("monthly_salary >= 0", name="monthly_salary"),
        sa.CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates_order"),
    )
    op.create_index("ix_employment_company_employee", "employment", ["company_id", "employee_id"])

    op.create_table(
        "payroll_run",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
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
        sa.Column(
            "transaction_pk",
            sa.Integer(),
            sa.ForeignKey("gl_transaction.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "reversal_transaction_pk",
            sa.Integer(),
            sa.ForeignKey("gl_transaction.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("reversal_reason", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "posted_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "reversed_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month"),
        sa.CheckConstraint("status IN ('utkast', 'bokfort', 'reversert')", name="status"),
        sa.CheckConstraint(
            "aga_zone IN ('1', '1a', '2', '3', '4', '4a', '5')",
            name="aga_zone",
        ),
    )
    op.create_index("ix_payroll_run_company_period", "payroll_run", ["company_id", "year", "month"])

    op.create_table(
        "payroll_run_line",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "payroll_run_id",
            sa.Integer(),
            sa.ForeignKey("payroll_run.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.Integer(),
            sa.ForeignKey("employee.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "employment_id",
            sa.Integer(),
            sa.ForeignKey("employment.id", ondelete="SET NULL"),
            nullable=True,
        ),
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
        sa.Column("payslip_storage_key", sa.String(length=255), nullable=True),
        sa.Column("payslip_sha256", sa.String(length=64), nullable=True),
        sa.UniqueConstraint("payroll_run_id", "employee_id", name="uq_payroll_line_run_employee"),
        sa.CheckConstraint("base_salary >= 0", name="base_salary"),
        sa.CheckConstraint("bonus >= 0", name="bonus"),
        sa.CheckConstraint("other_taxable >= 0", name="other_taxable"),
        sa.CheckConstraint("vacation_deduction >= 0", name="vacation_deduction"),
        sa.CheckConstraint("holiday_pay_payout >= 0", name="holiday_pay_payout"),
        sa.CheckConstraint("forskuddstrekk >= 0", name="forskuddstrekk"),
    )
    op.create_index(
        "ix_payroll_line_company_run", "payroll_run_line", ["company_id", "payroll_run_id"]
    )
    op.create_index(
        "ix_payroll_line_company_employee", "payroll_run_line", ["company_id", "employee_id"]
    )

    op.create_table(
        "amelding_submission",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("is_replacement", sa.Boolean(), nullable=False),
        sa.Column("forsendelses_id", sa.String(length=128), nullable=True),
        sa.Column("dialog_id", sa.String(length=128), nullable=True),
        sa.Column("opplysningspliktig_orgnr", sa.String(length=9), nullable=False),
        sa.Column("virksomhet_orgnr", sa.String(length=9), nullable=False),
        sa.Column("total_gross", AMOUNT, nullable=False),
        sa.Column("total_forskuddstrekk", AMOUNT, nullable=False),
        sa.Column("total_aga", AMOUNT, nullable=False),
        sa.Column("total_aga_basis", AMOUNT, nullable=False),
        sa.Column("employee_count", sa.Integer(), nullable=False),
        sa.Column("betaling_kontonummer", sa.String(length=32), nullable=True),
        sa.Column("forskuddstrekk_kid", sa.String(length=64), nullable=True),
        sa.Column("forskuddstrekk_forfall", sa.Date(), nullable=True),
        sa.Column("aga_kid", sa.String(length=64), nullable=True),
        sa.Column("aga_forfall", sa.Date(), nullable=True),
        sa.Column("a03_status_code", sa.String(length=64), nullable=True),
        sa.Column("a03_messages", sa.JSON(), nullable=True),
        sa.Column("a02_xml_storage_key", sa.String(length=255), nullable=True),
        sa.Column("a03_storage_key", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "submitted_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month"),
        sa.CheckConstraint(
            "status IN ('utkast', 'sendt', 'godkjent', 'avvist', 'feilet')",
            name="status",
        ),
    )
    op.create_index(
        "ix_amelding_sub_company_period", "amelding_submission", ["company_id", "year", "month"]
    )

    op.create_table(
        "amelding_reconciliation",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("company.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month_from", sa.Integer(), nullable=False),
        sa.Column("month_to", sa.Integer(), nullable=False),
        sa.Column("a07_reference", sa.String(length=128), nullable=True),
        sa.Column("a07_gross", AMOUNT, nullable=False),
        sa.Column("a07_forskuddstrekk", AMOUNT, nullable=False),
        sa.Column("a07_aga", AMOUNT, nullable=False),
        sa.Column("a07_aga_basis", AMOUNT, nullable=False),
        sa.Column("ledger_5000", AMOUNT, nullable=False),
        sa.Column("ledger_2600", AMOUNT, nullable=False),
        sa.Column("ledger_2770", AMOUNT, nullable=False),
        sa.Column("diff_gross", AMOUNT, nullable=False),
        sa.Column("diff_forskuddstrekk", AMOUNT, nullable=False),
        sa.Column("diff_aga", AMOUNT, nullable=False),
        sa.Column("is_balanced", sa.Boolean(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("month_from BETWEEN 1 AND 12", name="month_from"),
        sa.CheckConstraint("month_to BETWEEN 1 AND 12", name="month_to"),
        sa.CheckConstraint("month_from <= month_to", name="month_order"),
    )
    op.create_index(
        "ix_amelding_rec_company_year", "amelding_reconciliation", ["company_id", "year"]
    )


def downgrade() -> None:
    op.drop_index("ix_amelding_rec_company_year", table_name="amelding_reconciliation")
    op.drop_table("amelding_reconciliation")
    op.drop_index("ix_amelding_sub_company_period", table_name="amelding_submission")
    op.drop_table("amelding_submission")
    op.drop_index("ix_payroll_line_company_employee", table_name="payroll_run_line")
    op.drop_index("ix_payroll_line_company_run", table_name="payroll_run_line")
    op.drop_table("payroll_run_line")
    op.drop_index("ix_payroll_run_company_period", table_name="payroll_run")
    op.drop_table("payroll_run")
    op.drop_index("ix_employment_company_employee", table_name="employment")
    op.drop_table("employment")
    op.drop_index("ix_employee_company_active", table_name="employee")
    op.drop_table("employee")
    op.drop_table("payroll_settings")
