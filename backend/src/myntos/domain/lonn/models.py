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
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.core.field_crypto import EncryptedText
from myntos.db.base import Base
from myntos.domain.lonn.tax_card_models import EmployeeTaxCard

AMOUNT = Numeric(38, 2)
RATE = Numeric(6, 4)
PERCENT = Numeric(6, 2)


class PayrollRunStatus(enum.StrEnum):
    UTKAST = "utkast"
    BOKFORT = "bokfort"
    REVERSERT = "reversert"


class PayrollVariableKind(enum.StrEnum):
    TIMELONN = "timelonn"
    OVERTID = "overtid"
    BONUS = "bonus"
    PROVISJON = "provisjon"
    TILLEGG = "tillegg"
    TREKK = "trekk"
    STYREHONORAR = "styrehonorar"
    FRILANSER = "frilanser"
    KAAR = "kaar"


class BenefitKind(enum.StrEnum):
    EKOM = "ekom"
    FIRMABIL = "firmabil"
    FORSIKRING = "forsikring"
    FRI_BOLIG = "fri_bolig"
    ANNET = "annet"


class DeductionKind(enum.StrEnum):
    UTLEGGSTREKK = "utleggstrekk"
    BIDRAGSTREKK = "bidragstrekk"
    FAGFORENING = "fagforening"
    ANNET_TREKK = "annet_trekk"


class PayCodeCategory(enum.StrEnum):
    LONN = "lonn"
    TILLEGG = "tillegg"
    STYREHONORAR = "styrehonorar"
    FRILANSER = "frilanser"
    KAAR = "kaar"
    TREKK = "trekk"


class NavRefundKind(enum.StrEnum):
    SYKEPENGER = "sykepenger"
    FORELDREPENGER = "foreldrepenger"
    PLEIEPENGER = "pleiepenger"


class NavRefundStatus(enum.StrEnum):
    REGISTRERT = "registrert"
    BOKFORT = "bokfort"
    UTBETALT = "utbetalt"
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
    # Opt-in UI toggle: when True, payroll run tables show a direct "Skattetrekk denne måneden"
    # input column between base salary and bonus (still enforcing skattebetalingsloven § 5-5).
    show_manual_tax_withholding: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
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
        CheckConstraint(
            "extra_tax_amount IS NULL OR extra_tax_amount >= 0",
            name="extra_tax_amount",
        ),
        CheckConstraint(
            "extra_tax_min_percent IS NULL OR "
            "(extra_tax_min_percent > 0 AND extra_tax_min_percent <= 100)",
            name="extra_tax_min_percent",
        ),
        Index("ix_employee_company_active", "company_id", "is_active"),
        Index("ix_employee_company_user", "company_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    # Optional link to a company member user account for Ansattportal (/min-lonn/).
    # Nullable with ON DELETE SET NULL so GDPR account erasure never breaks payroll history.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_employee_user"),
        nullable=True,
    )
    employee_number: Mapped[str | None] = mapped_column(String(32))
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))
    # 11-digit Norwegian bank account for salary payout; never modifiable by agent keys.
    # Encrypted with AES-256-GCM at rest when DATA_ENCRYPTION_KEY (or fallback) is set.
    bank_account: Mapped[str | None] = mapped_column(EncryptedText(aad="employee.bank_account"))
    # Fernet-encrypted 11-digit fødselsnummer / D-nummer; never stored in plaintext.
    fnr_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Keyed HMAC-SHA256(company_id, fnr) for per-company uniqueness without plaintext index.
    fnr_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    # Masked display string ``DDMMYY *****`` safe for UI and JSON responses.
    fnr_masked: Mapped[str] = mapped_column(String(16), nullable=False)
    birth_date: Mapped[date | None] = mapped_column(Date)
    address_line: Mapped[str | None] = mapped_column(EncryptedText(aad="employee.address_line"))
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

    # Voluntary extra tax withholding (skattebetalingsloven § 5-5 andre ledd).
    # Stored strictly separately from the official skattekort snapshot so
    # electronic Skatteetaten fetches never overwrite the employee's request.
    extra_tax_amount: Mapped[Decimal | None] = mapped_column(AMOUNT, nullable=True, default=None)
    extra_tax_min_percent: Mapped[Decimal | None] = mapped_column(
        PERCENT, nullable=True, default=None
    )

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
    tax_cards: Mapped[list[EmployeeTaxCard]] = relationship(
        back_populates="employee",
        cascade="all, delete-orphan",
        order_by="EmployeeTaxCard.year",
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
    # 7-digit STYRK-98 (Yrkeskatalogen, SSB Klass 145) occupation code
    # (yrkeskode). Intentionally nullable with no default: an empty value is
    # caught before A-melding submission rather than silently reporting a wrong
    # occupation to Skatteetaten.
    occupation_code: Mapped[str | None] = mapped_column(String(7), nullable=True, default=None)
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
    total_travel_tax_free: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_travel_taxable: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_net_deduction: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_taxable_benefits: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_garnishment_deduction: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )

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
        CheckConstraint(
            "holiday_pay_prior_year_part IS NULL OR holiday_pay_prior_year_part >= 0",
            name="hp_prior_part",
        ),
        CheckConstraint(
            "holiday_pay_same_year_part IS NULL OR holiday_pay_same_year_part >= 0",
            name="hp_same_part",
        ),
        CheckConstraint("forskuddstrekk >= 0", name="forskuddstrekk"),
        CheckConstraint("extra_forskuddstrekk >= 0", name="extra_forskuddstrekk"),
        CheckConstraint(
            "extra_tax_override_amount IS NULL OR extra_tax_override_amount >= 0",
            name="extra_tax_override_amount",
        ),
        CheckConstraint(
            "extra_tax_override_min_percent IS NULL OR "
            "(extra_tax_override_min_percent >= 0 AND extra_tax_override_min_percent <= 100)",
            name="extra_tax_override_min_percent",
        ),
        CheckConstraint(
            "target_forskuddstrekk_override IS NULL OR target_forskuddstrekk_override >= 0",
            name="target_forskuddstrekk_override",
        ),
        CheckConstraint("travel_tax_free >= 0", name="travel_tax_free"),
        CheckConstraint("travel_taxable >= 0", name="travel_taxable"),
        CheckConstraint("net_deduction >= 0", name="net_deduction"),
        CheckConstraint("taxable_benefits >= 0", name="tax_ben"),
        CheckConstraint("garnishment_deduction >= 0", name="garn_ded"),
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
    # Explicit persisted split of ``holiday_pay_payout`` between prior earning year
    # (tax-free) and current earning year (taxable + reduces current-year accrual).
    # NULL on legacy rows posted before explicit earning-year tracking existed.
    holiday_pay_prior_year_part: Mapped[Decimal | None] = mapped_column(
        AMOUNT, nullable=True, default=None
    )
    holiday_pay_same_year_part: Mapped[Decimal | None] = mapped_column(
        AMOUNT, nullable=True, default=None
    )
    gross_salary: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    forskuddstrekk: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    extra_forskuddstrekk: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    # Optional per-run voluntary extra tax override inputs (NULL = inherit standing
    # employee setting, 0.00 = explicitly disabled for this run, > 0 = explicit override).
    extra_tax_override_amount: Mapped[Decimal | None] = mapped_column(
        AMOUNT, nullable=True, default=None
    )
    extra_tax_override_min_percent: Mapped[Decimal | None] = mapped_column(
        PERCENT, nullable=True, default=None
    )
    # Optional per-run target total withholding in NOK (skattebetalingsloven § 5-5 andre ledd:
    # must be >= statutory skattekort amount; NULL = automatic from skattekort / extra-tax rules).
    target_forskuddstrekk_override: Mapped[Decimal | None] = mapped_column(
        AMOUNT, nullable=True, default=None
    )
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
    travel_tax_free: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    travel_taxable: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    net_deduction: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    taxable_benefits: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    garnishment_deduction: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )

    payslip_storage_key: Mapped[str | None] = mapped_column(String(255))
    payslip_sha256: Mapped[str | None] = mapped_column(String(64))

    payroll_run: Mapped[PayrollRun] = relationship(back_populates="lines")
    employee: Mapped[Employee] = relationship()
    employment: Mapped[Employment | None] = relationship()
    variable_lines: Mapped[list[PayrollVariableLine]] = relationship(
        back_populates="payroll_run_line",
        cascade="all, delete-orphan",
        order_by="PayrollVariableLine.id",
    )
    benefit_lines: Mapped[list[PayrollRunBenefitLine]] = relationship(
        back_populates="payroll_run_line",
        cascade="all, delete-orphan",
        order_by="PayrollRunBenefitLine.id",
    )
    deduction_lines: Mapped[list[PayrollRunDeductionLine]] = relationship(
        back_populates="payroll_run_line",
        cascade="all, delete-orphan",
        order_by="PayrollRunDeductionLine.id",
    )


class PayrollVariableLine(Base):
    """One hourly, overtime, bonus, commission, honorarium, supplement, or deduction row."""

    __tablename__ = "payroll_variable_line"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('timelonn', 'overtid', 'bonus', 'provisjon', 'tillegg', 'trekk', "
            "'styrehonorar', 'frilanser', 'kaar')",
            name="kind",
        ),
        CheckConstraint("amount > 0", name="pos_amount"),
        CheckConstraint("hours IS NULL OR hours > 0", name="pos_hours"),
        CheckConstraint("rate IS NULL OR rate >= 0", name="non_neg_rate"),
        Index("ix_payroll_var_line_company_run", "company_id", "payroll_run_id"),
        Index("ix_payroll_var_line_run_line", "payroll_run_line_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_payroll_var_line_company"),
        nullable=False,
    )
    payroll_run_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="CASCADE", name="fk_payroll_var_line_run"),
        nullable=False,
    )
    payroll_run_line_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run_line.id", ondelete="CASCADE", name="fk_payroll_var_line_line"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT", name="fk_payroll_var_line_emp"),
        nullable=False,
    )
    pay_code_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_pay_code.id", ondelete="SET NULL", name="fk_payroll_var_line_paycode"),
        nullable=True,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    amount: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    gl_account: Mapped[str | None] = mapped_column(String(32), nullable=True)
    aga_liable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    taxable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    amelding_beskrivelse: Mapped[str | None] = mapped_column(String(64), nullable=True)
    feriepenger_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_net_deduction: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    payroll_run_line: Mapped[PayrollRunLine] = relationship(back_populates="variable_lines")
    employee: Mapped[Employee] = relationship()


class NavRefundClaim(Base):
    """Employer claim for NAV sykepenger, foreldrepenger, or pleiepenger refund (1579/5800/5820)."""

    __tablename__ = "nav_refund_claim"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('sykepenger', 'foreldrepenger', 'pleiepenger')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('registrert', 'bokfort', 'utbetalt', 'reversert')",
            name="status",
        ),
        CheckConstraint("period_to >= period_from", name="period_order"),
        CheckConstraint("refund_amount > 0", name="pos_refund"),
        CheckConstraint("feriepenger_refund_amount >= 0", name="non_neg_fp"),
        CheckConstraint("aga_rate >= 0 AND aga_rate <= 0.3000", name="aga_rate"),
        CheckConstraint("aga_refund_amount >= 0", name="non_neg_aga"),
        Index("ix_nav_refund_company_booked", "company_id", "booked_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_nav_refund_company"),
        nullable=False,
        index=True,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT", name="fk_nav_refund_employee"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    period_from: Mapped[date] = mapped_column(Date, nullable=False)
    period_to: Mapped[date] = mapped_column(Date, nullable=False)
    booked_date: Mapped[date] = mapped_column(Date, nullable=False)
    paid_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    refund_amount: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    feriepenger_refund_amount: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    aga_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False, default=Decimal("0.0000"))
    aga_refund_amount: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=NavRefundStatus.BOKFORT.value
    )
    accrual_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_nav_refund_accrual_tx"),
        nullable=True,
    )
    payout_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_nav_refund_payout_tx"),
        nullable=True,
    )
    reversed_by_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_nav_refund_rev_tx"),
        nullable=True,
    )
    payout_reversal_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_nav_refund_payout_rev_tx"),
        nullable=True,
    )
    reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_nav_refund_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()


class EmployeeBenefit(Base):
    """Recurring taxable non-cash employee benefit (naturalytelse: EKOM, firmabil, etc.)."""

    __tablename__ = "employee_benefit"
    __table_args__ = (
        CheckConstraint(
            "benefit_kind IN ('ekom', 'firmabil', 'forsikring', 'fri_bolig', 'annet')",
            name="kind",
        ),
        CheckConstraint("monthly_taxable_value >= 0", name="val"),
        CheckConstraint("car_list_price IS NULL OR car_list_price > 0", name="car_price"),
        CheckConstraint(
            "car_fuel_type IS NULL OR car_fuel_type IN "
            "('elbil', 'ladbar_hybrid', 'diesel', 'bensin')",
            name="car_fuel_type",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates"),
        Index("ix_emp_benefit_company_emp", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_emp_benefit_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_emp_benefit_employee"),
        nullable=False,
    )
    benefit_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    monthly_taxable_value: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    car_list_price: Mapped[Decimal | None] = mapped_column(AMOUNT, nullable=True)
    car_first_reg_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    car_fuel_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()


class EmployeeDeduction(Base):
    """Recurring post-tax payroll deduction (utleggstrekk, bidragstrekk, fagforening)."""

    __tablename__ = "employee_deduction"
    __table_args__ = (
        CheckConstraint(
            "deduction_kind IN ('utleggstrekk', 'bidragstrekk', 'fagforening', 'annet_trekk')",
            name="kind",
        ),
        CheckConstraint("monthly_amount IS NULL OR monthly_amount > 0", name="mo_amt"),
        CheckConstraint(
            "percent_of_gross IS NULL OR (percent_of_gross > 0 AND percent_of_gross <= 100)",
            name="pct",
        ),
        CheckConstraint("total_debt_amount IS NULL OR total_debt_amount > 0", name="debt"),
        CheckConstraint("deducted_so_far >= 0", name="so_far"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates"),
        Index("ix_emp_ded_company_emp", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_emp_ded_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_emp_ded_employee"),
        nullable=False,
    )
    deduction_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    creditor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # 11-digit Norwegian bank account for garnishment remittance; never modifiable by agent keys.
    creditor_account: Mapped[str | None] = mapped_column(String(11), nullable=True)
    kid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    monthly_amount: Mapped[Decimal | None] = mapped_column(AMOUNT, nullable=True)
    percent_of_gross: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    total_debt_amount: Mapped[Decimal | None] = mapped_column(AMOUNT, nullable=True)
    deducted_so_far: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()


class CustomPayCode(Base):
    """Company-defined payroll pay code (lønnsart) with GL account and tax/AGA/A-melding flags."""

    __tablename__ = "payroll_pay_code"
    __table_args__ = (
        UniqueConstraint("company_id", "code", name="uq_pay_code_company_code"),
        CheckConstraint(
            "category IN ('lonn', 'tillegg', 'styrehonorar', 'frilanser', 'kaar', 'trekk')",
            name="cat",
        ),
        Index("ix_pay_code_company_active", "company_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_pay_code_company"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    gl_account: Mapped[str] = mapped_column(String(32), nullable=False)
    aga_liable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    feriepenger_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    taxable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    amelding_beskrivelse: Mapped[str] = mapped_column(String(64), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PayrollRunBenefitLine(Base):
    """Immutable snapshot of one taxable non-cash benefit applied to a payroll run line."""

    __tablename__ = "payroll_run_benefit_line"
    __table_args__ = (
        CheckConstraint("taxable_value >= 0", name="val"),
        Index("ix_pr_ben_company_run", "company_id", "payroll_run_id"),
        Index("ix_pr_ben_run_line", "payroll_run_line_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_pr_ben_company"),
        nullable=False,
    )
    payroll_run_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="CASCADE", name="fk_pr_ben_run"),
        nullable=False,
    )
    payroll_run_line_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run_line.id", ondelete="CASCADE", name="fk_pr_ben_line"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT", name="fk_pr_ben_emp"),
        nullable=False,
    )
    benefit_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee_benefit.id", ondelete="SET NULL", name="fk_pr_ben_benefit"),
        nullable=True,
    )
    benefit_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    gl_account: Mapped[str] = mapped_column(String(32), nullable=False)
    taxable_value: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)

    payroll_run_line: Mapped[PayrollRunLine] = relationship(back_populates="benefit_lines")


class PayrollRunDeductionLine(Base):
    """Immutable snapshot of one garnishment/union deduction applied to a payroll run line."""

    __tablename__ = "payroll_run_deduction_line"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amt"),
        Index("ix_pr_ded_company_run", "company_id", "payroll_run_id"),
        Index("ix_pr_ded_run_line", "payroll_run_line_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_pr_ded_company"),
        nullable=False,
    )
    payroll_run_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="CASCADE", name="fk_pr_ded_run"),
        nullable=False,
    )
    payroll_run_line_id: Mapped[int] = mapped_column(
        ForeignKey("payroll_run_line.id", ondelete="CASCADE", name="fk_pr_ded_line"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT", name="fk_pr_ded_emp"),
        nullable=False,
    )
    deduction_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee_deduction.id", ondelete="SET NULL", name="fk_pr_ded_deduction"),
        nullable=True,
    )
    deduction_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    creditor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    gl_account: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)

    payroll_run_line: Mapped[PayrollRunLine] = relationship(back_populates="deduction_lines")


class FeriepengerAdjustment(Base):
    """Per-employee year-to-date feriepenger accrual adjustment booked to LONN.

    Posted when a company corrects holiday-pay rates for already-posted payroll
    runs in the same income year without altering immutable posted runs or
    creating synthetic zero-salary runs. Linked to one balanced ``LONN``
    voucher (``5020/2940`` and ``5401/2780``). Reversing that voucher in the
    general ledger automatically neutralises this adjustment everywhere accruals
    are summed (YTD payslips, June settlement, Sammenstillingsoppgave, and
    account 2940 reconciliation).
    """

    __tablename__ = "feriepenger_adjustment"
    __table_args__ = (
        CheckConstraint("year BETWEEN 2020 AND 2100", name="year"),
        CheckConstraint("new_rate >= 0 AND new_rate <= 0.3000", name="new_rate"),
        Index("ix_fp_adj_company_year", "company_id", "year"),
        Index("ix_fp_adj_company_emp_year", "company_id", "employee_id", "year"),
        Index("ix_fp_adj_tx", "transaction_pk"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_fp_adj_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="RESTRICT", name="fk_fp_adj_employee"),
        nullable=False,
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    feriepenger_basis: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    previous_accrued: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    new_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    new_accrued: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    feriepenger_delta: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    aga_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    aga_feriepenger_delta: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False)
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT", name="fk_fp_adj_tx"),
        nullable=False,
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_fp_adj_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()
