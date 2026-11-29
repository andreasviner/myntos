"""ORM models for Norwegian payroll (lønn).

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Every ``app_user`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never deletes statutory payroll
history. Employee national IDs (fødselsnummer / D-nummer) are stored strictly
encrypted (``fnr_encrypted``) alongside a keyed per-company HMAC digest
(``fnr_hmac``) and masked display form (``fnr_masked``); plaintext ``fnr`` is
never persisted.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base

AMOUNT = Numeric(38, 2)
RATE = Numeric(6, 4)
PERCENT = Numeric(6, 2)


class PayrollRunStatus(enum.StrEnum):
    UTKAST = "utkast"
    BOKFORT = "bokfort"
    REVERSERT = "reversert"


class EmploymentType(enum.StrEnum):
    ORDINAERT = "ordinaertArbeidsforhold"
    MARITIMT = "maritimtArbeidsforhold"
    FRILANSER = "frilanserOppdragstakerHonorarPersonerMm"
    PENSJON = "pensjonEllerAndreTyperYtelseUtenAnsettelsesforhold"


class PayrollSettings(Base):
    """Per-company payroll configuration (AGA zone, underenhet orgnr, OTP, holiday pay)."""

    __tablename__ = "payroll_settings"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_payroll_settings_company_id"),
        CheckConstraint(
            "aga_zone IN ('1', '1a', '2', '3', '4', '4a', '5')",
            name="aga_zone",
        ),
        CheckConstraint(
            "aga_beregningsregel IN ('generelleNaeringer', 'landbruk')",
            name="aga_rule",
        ),
        CheckConstraint(
            "default_feriepenger_rate >= 0 AND default_feriepenger_rate <= 0.3000",
            name="feriepenger_rate",
        ),
        CheckConstraint("otp_rate >= 0 AND otp_rate <= 0.2500", name="otp_rate"),
        CheckConstraint("default_payday_day BETWEEN 1 AND 31", name="payday_day"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    # 9-digit underenhet (virksomhet / bedriftsnummer) used in A-melding <virksomhet>.
    underenhet_orgnr: Mapped[str | None] = mapped_column(String(9))
    aga_zone: Mapped[str] = mapped_column(String(4), nullable=False, default="1")
    aga_beregningsregel: Mapped[str] = mapped_column(
        String(32), nullable=False, default="generelleNaeringer"
    )
    default_feriepenger_rate: Mapped[Decimal] = mapped_column(
        RATE, nullable=False, default=Decimal("0.1200")
    )
    otp_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False, default=Decimal("0.0200"))
    otp_provider_name: Mapped[str | None] = mapped_column(String(128))
    otp_provider_orgnr: Mapped[str | None] = mapped_column(String(9))
    default_payday_day: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )


class Employee(Base):
    """One employee registered on a company's payroll, with encrypted fødselsnummer."""

    __tablename__ = "employee"
    __table_args__ = (
        UniqueConstraint("company_id", "fnr_hmac", name="uq_employee_company_fnr_hmac"),
        CheckConstraint(
            "skattekort_type IN ('mangler', 'tabellkort', 'prosentkort', 'frikort', 'kildeskatt')",
            name="skattekort_type",
        ),
        CheckConstraint(
            "skattekort_prosent IS NULL OR (skattekort_prosent >= 0 AND skattekort_prosent <= 100)",
            name="skattekort_prosent",
        ),
        CheckConstraint("skattekort_frikort_brukt >= 0", name="frikort_brukt"),
        Index("ix_employee_company_active", "company_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    employee_number: Mapped[str | None] = mapped_column(String(32))
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))
    # 11-digit Norwegian bank account for salary payout; never modifiable by agent keys.
    bank_account: Mapped[str | None] = mapped_column(String(11))
    # Fernet-encrypted 11-digit fødselsnummer / D-nummer; never stored in plaintext.
    fnr_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Keyed HMAC-SHA256(company_id, fnr) for per-company uniqueness without plaintext index.
    fnr_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    # Masked display string ``DDMMYY *****`` safe for UI and JSON responses.
    fnr_masked: Mapped[str] = mapped_column(String(16), nullable=False)
    birth_date: Mapped[date | None] = mapped_column(Date)
    address_line: Mapped[str | None] = mapped_column(String(255))
    postal_code: Mapped[str | None] = mapped_column(String(16))
    city: Mapped[str | None] = mapped_column(String(128))
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="NO")

    # Latest tax card snapshot (from Skatteetaten or manual entry).
    skattekort_type: Mapped[str] = mapped_column(String(16), nullable=False, default="mangler")
    skattekort_year: Mapped[int | None] = mapped_column(Integer)
    skattekort_tabell: Mapped[str | None] = mapped_column(String(16))
    skattekort_prosent: Mapped[Decimal | None] = mapped_column(PERCENT)
    skattekort_frikort_belop: Mapped[Decimal | None] = mapped_column(AMOUNT)
    skattekort_frikort_brukt: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    skattekort_source: Mapped[str | None] = mapped_column(String(16))
    skattekort_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    skattekort_identifikator: Mapped[str | None] = mapped_column(String(64))

    # Optional per-employee feriepenger rate override; NULL uses company default (+60+ rule).
    feriepenger_rate: Mapped[Decimal | None] = mapped_column(RATE)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employments: Mapped[list[Employment]] = relationship(
        back_populates="employee",
        cascade="all, delete-orphan",
        order_by="Employment.id",
    )


class Employment(Base):
    """One employment relationship (arbeidsforhold) reported in A-melding."""

    __tablename__ = "employment"
    __table_args__ = (
        UniqueConstraint("company_id", "arbeidsforhold_id", name="uq_employment_company_af_id"),
        CheckConstraint("fte_percent >= 0 AND fte_percent <= 100", name="fte_percent"),
        CheckConstraint("hours_per_week > 0 AND hours_per_week <= 168", name="hours_per_week"),
        CheckConstraint("monthly_salary >= 0", name="monthly_salary"),
        CheckConstraint(
            "end_date IS NULL OR end_date >= start_date",
            name="dates_order",
        ),
        Index("ix_employment_company_employee", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    arbeidsforhold_id: Mapped[str] = mapped_column(String(64), nullable=False)
    employment_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default=EmploymentType.ORDINAERT.value
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    end_reason: Mapped[str | None] = mapped_column(String(64))
    # 7-digit STYRK-08 occupation code (yrkeskode).
    occupation_code: Mapped[str] = mapped_column(String(7), nullable=False, default="1120105")
    fte_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("100.00")
    )
    hours_per_week: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("37.50")
    )
    salary_type: Mapped[str] = mapped_column(String(16), nullable=False, default="fastloenn")
    monthly_salary: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    remuneration_type: Mapped[str] = mapped_column(String(32), nullable=False, default="fastloenn")
    working_time_scheme: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ikkeSkift"
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship(back_populates="employments")


class PayrollRun(Base):
    """One monthly payroll run (lønnskjøring): draft, posted, or reversed."""

    __tablename__ = "payroll_run"
    __table_args__ = (
        CheckConstraint("month BETWEEN 1 AND 12", name="month"),
        CheckConstraint("status IN ('utkast', 'bokfort', 'reversert')", name="status"),
        CheckConstraint(
            "aga_zone IN ('1', '1a', '2', '3', '4', '4a', '5')",
            name="aga_zone",
        ),
        Index("ix_payroll_run_company_period", "company_id", "year", "month"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    payday: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PayrollRunStatus.UTKAST.value
    )
    is_june_settlement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    halv_skatt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    aga_zone: Mapped[str] = mapped_column(String(4), nullable=False, default="1")
    aga_beregningsregel: Mapped[str] = mapped_column(
        String(32), nullable=False, default="generelleNaeringer"
    )
    aga_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False, default=Decimal("0.1410"))
    otp_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False, default=Decimal("0.0200"))

    total_gross: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    total_holiday_pay_payout: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_vacation_deduction: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_forskuddstrekk: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_net: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    total_aga: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    total_feriepenger_accrued: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_aga_feriepenger_accrued: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_otp: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))

    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT")
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT")
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(1000))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    posted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    lines: Mapped[list[PayrollRunLine]] = relationship(
        back_populates="payroll_run",
        cascade="all, delete-orphan",
        order_by="PayrollRunLine.id",
    )


class PayrollRunLine(Base):
    """Per-employee breakdown inside one payroll run, with archived payslip key."""

    __tablename__ = "payroll_run_line"
    __table_args__ = (
        UniqueConstraint("payroll_run_id", "employee_id", name="uq_payroll_line_run_employee"),
        CheckConstraint("base_salary >= 0", name="base_salary"),
        CheckConstraint("bonus >= 0", name="bonus"),
        CheckConstraint("other_taxable >= 0", name="other_taxable"),
        CheckConstraint("vacation_deduction >= 0", name="vacation_deduction"),
        CheckConstraint("holiday_pay_payout >= 0", name="holiday_pay_payout"),
        CheckConstraint("forskuddstrekk >= 0", name="forskuddstrekk"),
        Index("ix_payroll_line_company_run", "company_id", "payroll_run_id"),
        Index("ix_payroll_line_company_employee", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    payroll_run_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT"), nullable=False
    )
    employment_id: Mapped[int | None] = mapped_column(
        ForeignKey("employment.id", ondelete="SET NULL")
    )

    employee_name: Mapped[str] = mapped_column(String(255), nullable=False)
    skattekort_type: Mapped[str] = mapped_column(String(16), nullable=False)
    skattekort_tabell: Mapped[str | None] = mapped_column(String(16))
    skattekort_prosent: Mapped[Decimal | None] = mapped_column(PERCENT)

    base_salary: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    bonus: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    other_taxable: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    vacation_deduction: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    holiday_pay_payout: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    gross_salary: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    forskuddstrekk: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    net_pay: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))

    feriepenger_basis: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    feriepenger_rate: Mapped[Decimal] = mapped_column(
        RATE, nullable=False, default=Decimal("0.1200")
    )
    feriepenger_accrued: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    aga_basis: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    aga_amount: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    aga_feriepenger_accrued: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    otp_basis: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    otp_amount: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))

    payslip_storage_key: Mapped[str | None] = mapped_column(String(255))
    payslip_sha256: Mapped[str | None] = mapped_column(String(64))

    payroll_run: Mapped[PayrollRun] = relationship(back_populates="lines")
    employee: Mapped[Employee] = relationship()
    employment: Mapped[Employment | None] = relationship()
