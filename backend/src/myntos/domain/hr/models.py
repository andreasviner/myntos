"""ORM models for Norwegian HR & personnel management.

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Every ``app_user`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never breaks employment
documentation. All PostgreSQL constraint, foreign-key, and index names stay
strictly within the 63-byte identifier limit.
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
from myntos.db.base import Base
from myntos.domain.lonn.models import Employee

MONEY = Numeric(38, 2)


class HrContractType(enum.StrEnum):
    FAST = "fast"
    MIDLERTIDIG = "midlertidig"
    EKSTRAHJELP = "ekstrahjelp"
    TILKALLING = "tilkalling"
    STYREVERV = "styreverv"


class HrContractStatus(enum.StrEnum):
    UTKAST = "utkast"
    SENDT = "sendt"
    SIGNERT = "signert"
    AVSLUTTET = "avsluttet"


class HrChecklistPhase(enum.StrEnum):
    ONBOARDING = "onboarding"
    OFFBOARDING = "offboarding"


class HrEmployeeProfile(Base):
    """Extended HR personnel file (personalmappe) linked 1:1 with an Employee."""

    __tablename__ = "hr_employee_profile"
    __table_args__ = (
        UniqueConstraint("company_id", "employee_id", name="uq_hr_profile_company_emp"),
        CheckConstraint(
            "notice_period_months >= 0 AND notice_period_months <= 24",
            name="notice",
        ),
        Index("ix_hr_profile_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_hr_profile_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_hr_profile_employee"),
        nullable=False,
    )
    job_title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    department_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    manager_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    next_of_kin_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    next_of_kin_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    next_of_kin_relation: Mapped[str | None] = mapped_column(String(80), nullable=True)
    probation_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notice_period_months: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    notes: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_hr_profile_updated_by"),
        nullable=True,
    )

    employee: Mapped[Employee] = relationship()


class HrContract(Base):
    """Written Norwegian employment contract (arbeidsavtale, arbeidsmiljøloven § 14-6)."""

    __tablename__ = "hr_contract"
    __table_args__ = (
        CheckConstraint(
            "contract_type IN ('fast', 'midlertidig', 'ekstrahjelp', 'tilkalling', 'styreverv')",
            name="type",
        ),
        CheckConstraint(
            "status IN ('utkast', 'sendt', 'signert', 'avsluttet')",
            name="status",
        ),
        CheckConstraint("weekly_hours > 0 AND weekly_hours <= 168", name="hours"),
        CheckConstraint("monthly_salary IS NULL OR monthly_salary >= 0", name="salary"),
        CheckConstraint("hourly_rate IS NULL OR hourly_rate >= 0", name="hourly"),
        CheckConstraint("probation_months >= 0 AND probation_months <= 6", name="probation"),
        CheckConstraint("notice_months >= 0 AND notice_months <= 24", name="notice"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates"),
        Index("ix_hr_contract_company_emp", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_hr_contract_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_hr_contract_employee"),
        nullable=False,
    )
    contract_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default=HrContractType.FAST.value
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    workplace: Mapped[str] = mapped_column(String(255), nullable=False)
    weekly_hours: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("37.50")
    )
    monthly_salary: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    hourly_rate: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    probation_months: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    notice_months: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    tariff_agreement: Mapped[str | None] = mapped_column(String(160), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=HrContractStatus.UTKAST.value
    )
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_hr_contract_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()


class HrChecklistItem(Base):
    """One onboarding or offboarding task for an employee."""

    __tablename__ = "hr_checklist_item"
    __table_args__ = (
        CheckConstraint("phase IN ('onboarding', 'offboarding')", name="phase"),
        Index("ix_hr_chk_company_emp_phase", "company_id", "employee_id", "phase"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_hr_chk_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_hr_chk_employee"),
        nullable=False,
    )
    phase: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_hr_chk_completed_by"),
        nullable=True,
    )

    employee: Mapped[Employee] = relationship()


class HrCertificate(Base):
    """Employee course, license, or safety certificate (e.g. HMS-kurs, Truckførerbevis)."""

    __tablename__ = "hr_certificate"
    __table_args__ = (
        CheckConstraint(
            "expires_at IS NULL OR issued_date IS NULL OR expires_at >= issued_date",
            name="dates",
        ),
        Index("ix_hr_cert_company_emp", "company_id", "employee_id"),
        Index("ix_hr_cert_company_exp", "company_id", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_hr_cert_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_hr_cert_employee"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    issuer: Mapped[str | None] = mapped_column(String(160), nullable=True)
    issued_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    certificate_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()


class HrEquipment(Base):
    """Company equipment handed out to an employee (laptop, phone, access card, keys)."""

    __tablename__ = "hr_equipment"
    __table_args__ = (
        CheckConstraint("returned_on IS NULL OR returned_on >= handed_out_on", name="dates"),
        CheckConstraint("value_nok IS NULL OR value_nok >= 0", name="val"),
        Index("ix_hr_equip_company_emp", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_hr_equip_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_hr_equip_employee"),
        nullable=False,
    )
    item_name: Mapped[str] = mapped_column(String(160), nullable=False)
    serial_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    handed_out_on: Mapped[date] = mapped_column(Date, nullable=False)
    returned_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    value_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()
