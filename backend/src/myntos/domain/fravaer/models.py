"""ORM models for vacation entitlements, absence records, and NAV Inntektsmelding drafts.

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Every ``app_user`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never breaks absence or payroll
reporting history. All constraint and index names stay well under PostgreSQL's
63-byte identifier limit (accounting for the ``ck_<table>_`` naming convention).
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
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.core.field_crypto import EncryptedText
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY
from myntos.domain.lonn.models import Employee, NavRefundClaim


class AbsenceKind(enum.StrEnum):
    """Categories of employee absence supported by Norwegian payroll and HR workflows."""

    FERIE = "ferie"
    EGENMELDING = "egenmelding"
    SYKEMELDING = "sykemelding"
    OMSORGSDAGER = "omsorgsdager"
    FORELDREPERMISJON = "foreldrepermisjon"
    ULONNET_PERMISJON = "ulonnet_permisjon"
    AVSPASERING = "avspasering"


class AbsenceStatus(enum.StrEnum):
    """Lifecycle status of an absence record or vacation request."""

    UTKAST = "utkast"
    SOKT = "sokt"
    GODKJENT = "godkjent"
    AVSLATT = "avslatt"
    KANSELLERT = "kansellert"


class InntektsmeldingYtelse(enum.StrEnum):
    """NAV benefit types supported by Inntektsmelding."""

    SYKEPENGER = "sykepenger"
    FORELDREPENGER = "foreldrepenger"
    SVANGERSKAPSPENGER = "svangerskapspenger"
    PLEIEPENGER = "pleiepenger"
    PLEIEPENGER_LIVETS_SLUTTFASE = "pleiepenger_livets_sluttfase"
    OPPLAERINGSPENGER = "opplaeringspenger"
    OMSORGSPENGER = "omsorgspenger"


class InntektsmeldingStatus(enum.StrEnum):
    """Lifecycle status for NAV Inntektsmelding (manual export or live NAV LPS API)."""

    UTKAST = "utkast"
    KLAR = "klar"
    SENDT_MANUELT = "sendt_manuelt"
    SENDT_NAV = "sendt_nav"
    GODKJENT_NAV = "godkjent_nav"
    AVVIST_NAV = "avvist_nav"


class NavApiFamily(enum.StrEnum):
    """Which of NAV's three LPS Inntektsmelding APIs owns a request or submission."""

    SYKEPENGER = "sykepenger"
    FORELDREPENGER = "foreldrepenger"
    SIF = "sif"


class VacationEntitlement(Base):
    """Annual vacation entitlement and carryover per employee (ferieloven §§ 5 & 7)."""

    __tablename__ = "vacation_entitlement"
    __table_args__ = (
        UniqueConstraint("company_id", "employee_id", "year", name="uq_vac_entitlement_emp_year"),
        CheckConstraint("year BETWEEN 2000 AND 2150", name="year_range"),
        CheckConstraint("statutory_days >= 0 AND statutory_days <= 60", name="statutory_days"),
        CheckConstraint(
            "transferred_days >= 0 AND transferred_days <= 12",
            name="transferred_days",
        ),
        CheckConstraint("extra_days >= 0 AND extra_days <= 60", name="extra_days"),
        Index("ix_vac_entitlement_company_year", "company_id", "year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_vac_entitlement_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_vac_entitlement_employee"),
        nullable=False,
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    statutory_days: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    transferred_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    extra_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_vac_entitlement_updated_by"),
        nullable=True,
    )

    employee: Mapped[Employee] = relationship()


class AbsenceRecord(Base):
    """One employee absence spell: vacation, sick leave, parental leave, or time off."""

    __tablename__ = "absence_record"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('ferie', 'egenmelding', 'sykemelding', 'omsorgsdager', "
            "'foreldrepermisjon', 'ulonnet_permisjon', 'avspasering')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('utkast', 'sokt', 'godkjent', 'avslatt', 'kansellert')",
            name="status",
        ),
        CheckConstraint("end_date >= start_date", name="date_order"),
        CheckConstraint("workdays >= 0", name="non_neg_workdays"),
        CheckConstraint("degree_percent > 0 AND degree_percent <= 100", name="degree_pct"),
        CheckConstraint("employer_period_days >= 0", name="emp_period_days"),
        CheckConstraint("nav_period_days >= 0", name="nav_period_days"),
        Index(
            "ix_absence_record_company_emp_dates",
            "company_id",
            "employee_id",
            "start_date",
            "end_date",
        ),
        Index("ix_absence_record_company_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_absence_record_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_absence_record_employee"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AbsenceStatus.SOKT.value
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    workdays: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    degree_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("100.00")
    )
    employer_period_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    nav_period_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str | None] = mapped_column(
        EncryptedText(aad="absence_record.notes"), nullable=True
    )
    requested_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_absence_record_req_user"),
        nullable=True,
    )
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_absence_record_appr_user"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(
        EncryptedText(aad="absence_record.rejection_reason"), nullable=True
    )
    nav_refund_claim_id: Mapped[int | None] = mapped_column(
        ForeignKey("nav_refund_claim.id", ondelete="SET NULL", name="fk_absence_record_nav_claim"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()
    nav_refund_claim: Mapped[NavRefundClaim | None] = relationship()


class InntektsmeldingDraft(Base):
    """Structured NAV Inntektsmelding draft (folketrygdloven § 8-28) for XML/PDF or NAV LPS."""

    __tablename__ = "inntektsmelding_draft"
    __table_args__ = (
        CheckConstraint(
            "ytelse IN ('sykepenger', 'foreldrepenger', 'svangerskapspenger', "
            "'pleiepenger', 'pleiepenger_livets_sluttfase', 'opplaeringspenger', 'omsorgspenger')",
            name="ytelse",
        ),
        CheckConstraint(
            "status IN ('utkast', 'klar', 'sendt_manuelt', 'sendt_nav', "
            "'godkjent_nav', 'avvist_nav')",
            name="status",
        ),
        CheckConstraint("calculated_monthly_income >= 0", name="calc_income"),
        CheckConstraint(
            "overridden_monthly_income IS NULL OR overridden_monthly_income >= 0",
            name="over_income",
        ),
        CheckConstraint("refund_amount_monthly >= 0", name="refund_amt"),
        CheckConstraint("naturalytelser_dropped_monthly >= 0", name="nat_dropped"),
        CheckConstraint(
            "employer_period_start IS NULL OR employer_period_end IS NULL "
            "OR employer_period_end >= employer_period_start",
            name="emp_period",
        ),
        CheckConstraint("aarsak_innsending IN ('Ny', 'Endring')", name="aarsak"),
        CheckConstraint(
            "nav_ytelse_api IS NULL OR nav_ytelse_api IN ('sykepenger', 'foreldrepenger', 'sif')",
            name="nav_api",
        ),
        CheckConstraint(
            "nav_ainntekt_avg IS NULL OR nav_ainntekt_avg >= 0",
            name="ainntekt",
        ),
        Index("ix_im_draft_company_created", "company_id", "created_at"),
        Index("ix_im_draft_company_employee", "company_id", "employee_id"),
        Index("ix_im_draft_company_nav_ref", "company_id", "nav_forespoersel_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_im_draft_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_im_draft_employee"),
        nullable=False,
    )
    absence_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("absence_record.id", ondelete="SET NULL", name="fk_im_draft_absence"),
        nullable=True,
    )
    ytelse: Mapped[str] = mapped_column(String(32), nullable=False)
    first_absence_day: Mapped[date] = mapped_column(Date, nullable=False)
    employer_period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    employer_period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    calculated_monthly_income: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    overridden_monthly_income: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    income_basis_note: Mapped[str | None] = mapped_column(
        EncryptedText(aad="inntektsmelding_draft.income_basis_note"), nullable=True
    )
    employer_requests_refund: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    refund_amount_monthly: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    naturalytelser_dropped_monthly: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=InntektsmeldingStatus.UTKAST.value
    )
    nav_forespoersel_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nav_innsending_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nav_ytelse_api: Mapped[str | None] = mapped_column(String(20), nullable=True)
    nav_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    nav_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nav_error_message: Mapped[str | None] = mapped_column(
        EncryptedText(aad="inntektsmelding_draft.nav_error_message"), nullable=True
    )
    contact_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    aarsak_innsending: Mapped[str] = mapped_column(
        String(16), nullable=False, default="Ny", server_default="Ny"
    )
    endring_aarsaker_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="inntektsmelding_draft.endring_aarsaker_json"), nullable=True
    )
    naturalytelser_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="inntektsmelding_draft.naturalytelser_json"), nullable=True
    )
    refusjon_endringer_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="inntektsmelding_draft.refusjon_endringer_json"), nullable=True
    )
    submitted_to_nav_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    submitted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_im_draft_submitted_by"),
        nullable=True,
    )
    nav_status_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    nav_ainntekt_avg: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_im_draft_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()
    absence_record: Mapped[AbsenceRecord | None] = relationship()


class NavForespoersel(Base):
    """Synced NAV request (forespørsel) for an employer Inntektsmelding.

    Never stores plaintext fødselsnummer: incoming national IDs are matched to
    ``Employee.fnr_hmac`` using keyed per-company HMAC-SHA256 and displayed
    only via ``fnr_masked``.
    """

    __tablename__ = "nav_forespoersel"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "api_family",
            "nav_forespoersel_id",
            name="uq_nav_foresp_company_ref",
        ),
        CheckConstraint(
            "api_family IN ('sykepenger', 'foreldrepenger', 'sif')",
            name="api_family",
        ),
        Index("ix_nav_foresp_company_status", "company_id", "status"),
        Index("ix_nav_foresp_company_emp", "company_id", "employee_id"),
        Index("ix_nav_foresp_company_api_lope", "company_id", "api_family", "nav_loepenr"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_nav_foresp_company"),
        nullable=False,
    )
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_nav_foresp_employee"),
        nullable=True,
    )
    api_family: Mapped[str] = mapped_column(String(20), nullable=False)
    nav_forespoersel_id: Mapped[str] = mapped_column(String(64), nullable=False)
    nav_loepenr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    underenhet_orgnr: Mapped[str] = mapped_column(String(9), nullable=False)
    fnr_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fnr_masked: Mapped[str] = mapped_column(
        String(16), nullable=False, default="****** *****", server_default="****** *****"
    )
    ytelse: Mapped[str] = mapped_column(String(32), nullable=False)
    nav_ytelse_raw: Mapped[str | None] = mapped_column(String(48), nullable=True)
    forespoersel_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    first_absence_day: Mapped[date | None] = mapped_column(Date, nullable=True)
    inntektsdato: Mapped[date | None] = mapped_column(Date, nullable=True)
    periods_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="nav_forespoersel.periods_json"), nullable=True
    )
    egenmeldinger_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="nav_forespoersel.egenmeldinger_json"), nullable=True
    )
    nav_inntektsmelding_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    draft_id: Mapped[int | None] = mapped_column(
        ForeignKey("inntektsmelding_draft.id", ondelete="SET NULL", name="fk_nav_foresp_draft"),
        nullable=True,
    )
    nav_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee | None] = relationship()
    draft: Mapped[InntektsmeldingDraft | None] = relationship()


class NavSykmelding(Base):
    """Synced digital sick note (sykmelding) fetched from NAV Sykepenger LPS API.

    Never stores plaintext fødselsnummer: matched via keyed ``fnr_hmac`` and
    displayed via ``fnr_masked``. Sensitive text fields (``employee_name``,
    ``periods_json``, ``egenmeldinger_json``, ``followup_note``) are encrypted
    at rest via ``EncryptedText``.
    """

    __tablename__ = "nav_sykmelding"
    __table_args__ = (
        UniqueConstraint("company_id", "nav_sykmelding_id", name="uq_nav_sykm_company_ref"),
        CheckConstraint("end_date >= start_date", name="date_order"),
        CheckConstraint("degree_percent > 0 AND degree_percent <= 100", name="degree_pct"),
        Index("ix_nav_sykm_company_dates", "company_id", "start_date", "end_date"),
        Index("ix_nav_sykm_company_emp", "company_id", "employee_id"),
        Index("ix_nav_sykm_company_lope", "company_id", "nav_loepenr"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_nav_sykm_company"),
        nullable=False,
    )
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_nav_sykm_employee"),
        nullable=True,
    )
    absence_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("absence_record.id", ondelete="SET NULL", name="fk_nav_sykm_absence"),
        nullable=True,
    )
    nav_sykmelding_id: Mapped[str] = mapped_column(String(64), nullable=False)
    nav_loepenr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    underenhet_orgnr: Mapped[str] = mapped_column(String(9), nullable=False)
    fnr_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fnr_masked: Mapped[str] = mapped_column(
        String(16), nullable=False, default="****** *****", server_default="****** *****"
    )
    employee_name: Mapped[str | None] = mapped_column(
        EncryptedText(aad="nav_sykmelding.employee_name"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="SENDT", server_default="SENDT"
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    degree_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("100.00"), server_default="100.00"
    )
    periods_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="nav_sykmelding.periods_json"), nullable=True
    )
    egenmeldinger_json: Mapped[str | None] = mapped_column(
        EncryptedText(aad="nav_sykmelding.egenmeldinger_json"), nullable=True
    )
    followup_note: Mapped[str | None] = mapped_column(
        EncryptedText(aad="nav_sykmelding.followup_note"), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee | None] = relationship()
    absence_record: Mapped[AbsenceRecord | None] = relationship()
