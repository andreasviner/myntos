"""HR and personnel domain service.

All database queries are strictly scoped to ``company.id`` (docs/company-isolation.md).
Nothing here commits; the API request owns the transaction boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.hr import contract_pdf
from myntos.domain.hr.errors import (
    HrCertificateNotFoundError,
    HrChecklistItemNotFoundError,
    HrContractNotFoundError,
    HrContractStateError,
    HrEquipmentNotFoundError,
    HrProfileNotFoundError,
    InvalidHrDataError,
)
from myntos.domain.hr.models import (
    HrCertificate,
    HrChecklistItem,
    HrChecklistPhase,
    HrContract,
    HrContractStatus,
    HrContractType,
    HrEmployeeProfile,
    HrEquipment,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import Employee

_VALID_CONTRACT_TYPES = {c.value for c in HrContractType}
_VALID_CONTRACT_STATUSES = {s.value for s in HrContractStatus}
_VALID_PHASES = {p.value for p in HrChecklistPhase}

# Standard Norwegian starter checklists (title, offset_days relative to start/end date).
ONBOARDING_TEMPLATE: tuple[tuple[str, int], ...] = (
    ("Signert arbeidsavtale iht. arbeidsmiljøloven § 14-6", -7),
    ("Registrer ansatt og arbeidsforhold i lønn og a-melding", 0),
    ("Innhent elektronisk skattekort og bankkontonummer", 0),
    ("Innmelding i obligatorisk tjenestepensjon (OTP) og yrkesskadeforsikring", 7),
    ("Utlever utstyr (PC, mobil, adgangskort) og registrer i utstyrsregisteret", 0),
    ("Opprett e-post, brukerkonto og koble til Min lønn (ansattportal)", 0),
    ("HMS-introduksjon, brannvern og gjennomgang av personalhåndbok", 7),
    ("Prøvetidssamtale og evaluering før utløp av prøvetid", 150),
)

OFFBOARDING_TEMPLATE: tuple[tuple[str, int], ...] = (
    ("Bekreft skriftlig oppsigelse og registrer sluttdato i arbeidsforholdet", -30),
    ("Planlegg sluttsamtale og kunnskapsoverføring", -14),
    ("Innlevering av utstyr (PC, mobil, adgangskort, nøkler)", 0),
    ("Steng e-post, systemtilganger og API-nøkler siste arbeidsdag", 0),
    ("Sluttoppgjør lønn og utbetaling av opptjente feriepenger", 14),
    ("Meld sluttdato og sluttårsak i a-melding og utmelding fra OTP", 5),
    ("Utsted skriftlig attest iht. arbeidsmiljøloven § 15-15", 0),
)


@dataclass(frozen=True)
class HrOverviewSummary:
    active_employees: int
    profiles_count: int
    contracts_count: int
    unsigned_contracts_count: int
    open_onboarding_tasks: int
    open_offboarding_tasks: int
    expiring_certificates_60d: int
    expired_certificates: int
    unreturned_equipment: int


def _join_address(
    address_line: str | None, postal_code: str | None, city: str | None
) -> str | None:
    parts = [p.strip() for p in (address_line, postal_code, city) if p and p.strip()]
    return ", ".join(parts) if parts else None


# --- Overview ---------------------------------------------------------------------------


async def get_hr_overview(
    db: AsyncSession, company: Company, *, today: date | None = None
) -> HrOverviewSummary:
    """Compute HR dashboard KPIs for ``company``."""
    ref_day = today or oslo_today()
    soon_cutoff = ref_day + timedelta(days=60)

    employees = await lonn_service.list_employees(db, company, include_inactive=False)
    profiles = await list_profiles(db, company)
    contracts = await list_contracts(db, company)
    checklist = await list_checklist_items(db, company)
    certs = await list_certificates(db, company)
    equipment = await list_equipment(db, company)

    unsigned = sum(
        1
        for c in contracts
        if c.status in (HrContractStatus.UTKAST.value, HrContractStatus.SENDT.value)
    )
    open_on = sum(
        1 for it in checklist if it.phase == HrChecklistPhase.ONBOARDING.value and not it.completed
    )
    open_off = sum(
        1 for it in checklist if it.phase == HrChecklistPhase.OFFBOARDING.value and not it.completed
    )
    expired = sum(1 for cert in certs if cert.expires_at is not None and cert.expires_at < ref_day)
    expiring_soon = sum(
        1
        for cert in certs
        if cert.expires_at is not None and ref_day <= cert.expires_at <= soon_cutoff
    )
    unreturned = sum(1 for eq in equipment if eq.returned_on is None)

    return HrOverviewSummary(
        active_employees=len(employees),
        profiles_count=len(profiles),
        contracts_count=len(contracts),
        unsigned_contracts_count=unsigned,
        open_onboarding_tasks=open_on,
        open_offboarding_tasks=open_off,
        expiring_certificates_60d=expiring_soon,
        expired_certificates=expired,
        unreturned_equipment=unreturned,
    )


# --- Personnel Profiles (HrEmployeeProfile) ---------------------------------------------


async def list_profiles(db: AsyncSession, company: Company) -> list[HrEmployeeProfile]:
    """List HR personnel files for ``company``."""
    return list(
        await db.scalars(
            select(HrEmployeeProfile)
            .options(selectinload(HrEmployeeProfile.employee))
            .where(HrEmployeeProfile.company_id == company.id)
            .order_by(HrEmployeeProfile.employee_id)
        )
    )


async def get_profile(db: AsyncSession, company: Company, employee_id: int) -> HrEmployeeProfile:
    row = await db.scalar(
        select(HrEmployeeProfile)
        .options(selectinload(HrEmployeeProfile.employee))
        .where(
            HrEmployeeProfile.company_id == company.id,
            HrEmployeeProfile.employee_id == employee_id,
        )
    )
    if row is None:
        raise HrProfileNotFoundError("finner ikke personalmappen for den ansatte")
    return row


async def upsert_profile(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    user_id: int | None,
    job_title: str | None = None,
    department_name: str | None = None,
    manager_name: str | None = None,
    next_of_kin_name: str | None = None,
    next_of_kin_phone: str | None = None,
    next_of_kin_relation: str | None = None,
    probation_end_date: date | None = None,
    notice_period_months: int = 3,
    notes: str | None = None,
) -> HrEmployeeProfile:
    """Create or update an employee's HR personnel file."""
    emp = await lonn_service.get_employee(db, company, employee_id)
    if not 0 <= notice_period_months <= 24:
        raise InvalidHrDataError("oppsigelsestid må være mellom 0 og 24 måneder")

    row = await db.scalar(
        select(HrEmployeeProfile)
        .options(selectinload(HrEmployeeProfile.employee))
        .where(
            HrEmployeeProfile.company_id == company.id,
            HrEmployeeProfile.employee_id == emp.id,
        )
    )
    now = utc_now()
    if row is None:
        row = HrEmployeeProfile(
            company_id=company.id,
            employee_id=emp.id,
        )
        db.add(row)

    row.job_title = (job_title or "").strip()[:160] or None
    row.department_name = (department_name or "").strip()[:120] or None
    row.manager_name = (manager_name or "").strip()[:160] or None
    row.next_of_kin_name = (next_of_kin_name or "").strip()[:160] or None
    row.next_of_kin_phone = (next_of_kin_phone or "").strip()[:40] or None
    row.next_of_kin_relation = (next_of_kin_relation or "").strip()[:80] or None
    row.probation_end_date = probation_end_date
    row.notice_period_months = notice_period_months
    row.notes = (notes or "").strip()[:2000] or None
    row.updated_at = now
    row.updated_by_user_id = user_id

    await db.flush()
    return await get_profile(db, company, emp.id)


# --- Employment Contracts (HrContract) --------------------------------------------------


def _validate_contract_terms(
    *,
    contract_type: str,
    start_date: date,
    end_date: date | None,
    weekly_hours: Decimal,
    monthly_salary: Decimal | None,
    hourly_rate: Decimal | None,
    probation_months: int,
    notice_months: int,
    status: str,
) -> None:
    if contract_type not in _VALID_CONTRACT_TYPES:
        raise InvalidHrDataError(
            f"ugyldig avtaletype «{contract_type}». Velg fast, midlertidig, ekstrahjelp, "
            "tilkalling eller styreverv."
        )
    if status not in _VALID_CONTRACT_STATUSES:
        raise InvalidHrDataError(
            f"ugyldig avtalestatus «{status}». Velg utkast, sendt, signert eller avsluttet."
        )
    if end_date is not None and end_date < start_date:
        raise InvalidHrDataError("sluttdato kan ikke være før startdato")
    if weekly_hours <= ZERO or weekly_hours > Decimal("168"):
        raise InvalidHrDataError("ukentlig arbeidstid må være over 0 og maksimalt 168 timer")
    if monthly_salary is not None and monthly_salary < ZERO:
        raise InvalidHrDataError("månedslønn kan ikke være negativ")
    if hourly_rate is not None and hourly_rate < ZERO:
        raise InvalidHrDataError("timesats kan ikke være negativ")
    if not 0 <= probation_months <= 6:
        raise InvalidHrDataError(
            "prøvetid kan maksimalt være 6 måneder etter arbeidsmiljøloven § 15-6"
        )
    if not 0 <= notice_months <= 24:
        raise InvalidHrDataError("oppsigelsestid må være mellom 0 og 24 måneder")
    # Post-July-2024 aml. § 15-6 (3): fixed-term probation cannot exceed half the duration.
    if (
        contract_type == HrContractType.MIDLERTIDIG.value
        and end_date is not None
        and probation_months > 0
    ):
        duration_days = (end_date - start_date).days + 1
        max_probation_days = duration_days / 2
        if probation_months * 30 > max_probation_days + 15:
            raise InvalidHrDataError(
                "ved midlertidig ansettelse kan prøvetiden ikke overstige halvparten av "
                "ansettelsesforholdets varighet (arbeidsmiljøloven § 15-6 fra 1. juli 2024)"
            )


async def list_contracts(
    db: AsyncSession, company: Company, *, employee_id: int | None = None
) -> list[HrContract]:
    query = (
        select(HrContract)
        .options(selectinload(HrContract.employee))
        .where(HrContract.company_id == company.id)
        .order_by(HrContract.start_date.desc(), HrContract.id.desc())
    )
    if employee_id is not None:
        query = query.where(HrContract.employee_id == employee_id)
    return list(await db.scalars(query))


async def get_contract(db: AsyncSession, company: Company, contract_id: int) -> HrContract:
    row = await db.scalar(
        select(HrContract)
        .options(selectinload(HrContract.employee))
        .where(HrContract.id == contract_id, HrContract.company_id == company.id)
    )
    if row is None:
        raise HrContractNotFoundError("finner ikke arbeidsavtalen")
    return row


async def create_contract(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    user_id: int | None,
    contract_type: str = HrContractType.FAST.value,
    title: str,
    start_date: date,
    end_date: date | None = None,
    workplace: str,
    weekly_hours: Decimal = Decimal("37.50"),
    monthly_salary: Decimal | None = None,
    hourly_rate: Decimal | None = None,
    probation_months: int = 6,
    notice_months: int = 3,
    tariff_agreement: str | None = None,
    status: str = HrContractStatus.UTKAST.value,
) -> HrContract:
    """Create a Norwegian aml. § 14-6 employment contract."""
    emp = await lonn_service.get_employee(db, company, employee_id)
    clean_title = title.strip()[:160]
    if not clean_title:
        raise InvalidHrDataError("arbeidsavtalen må ha en stillingstittel")
    clean_workplace = workplace.strip()[:255]
    if not clean_workplace:
        raise InvalidHrDataError("arbeidsavtalen må oppgi arbeidssted (aml. § 14-6)")

    ctype = contract_type.strip()
    cstatus = status.strip()
    _validate_contract_terms(
        contract_type=ctype,
        start_date=start_date,
        end_date=end_date,
        weekly_hours=weekly_hours,
        monthly_salary=monthly_salary,
        hourly_rate=hourly_rate,
        probation_months=probation_months,
        notice_months=notice_months,
        status=cstatus,
    )
    now = utc_now()
    row = HrContract(
        company_id=company.id,
        employee_id=emp.id,
        contract_type=ctype,
        title=clean_title,
        start_date=start_date,
        end_date=end_date,
        workplace=clean_workplace,
        weekly_hours=weekly_hours.quantize(Decimal("0.01")),
        monthly_salary=quantize_money(monthly_salary) if monthly_salary is not None else None,
        hourly_rate=quantize_money(hourly_rate) if hourly_rate is not None else None,
        probation_months=probation_months,
        notice_months=notice_months,
        tariff_agreement=(tariff_agreement or "").strip()[:160] or None,
        status=cstatus,
        signed_at=now if cstatus == HrContractStatus.SIGNERT.value else None,
        created_by_user_id=user_id,
        created_at=now,
    )
    db.add(row)
    await db.flush()
    return await get_contract(db, company, row.id)


async def update_contract(
    db: AsyncSession,
    *,
    company: Company,
    contract_id: int,
    contract_type: str | None = None,
    title: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    clear_end_date: bool = False,
    workplace: str | None = None,
    weekly_hours: Decimal | None = None,
    monthly_salary: Decimal | None = None,
    update_monthly_salary: bool = False,
    hourly_rate: Decimal | None = None,
    update_hourly_rate: bool = False,
    probation_months: int | None = None,
    notice_months: int | None = None,
    tariff_agreement: str | None = None,
    status: str | None = None,
) -> HrContract:
    row = await get_contract(db, company, contract_id)
    next_type = contract_type.strip() if contract_type is not None else row.contract_type
    next_start = start_date if start_date is not None else row.start_date
    next_end = None if clear_end_date else (end_date if end_date is not None else row.end_date)
    next_hours = weekly_hours if weekly_hours is not None else row.weekly_hours
    next_salary = monthly_salary if update_monthly_salary else row.monthly_salary
    next_hourly = hourly_rate if update_hourly_rate else row.hourly_rate
    next_prob = probation_months if probation_months is not None else row.probation_months
    next_notice = notice_months if notice_months is not None else row.notice_months
    next_status = status.strip() if status is not None else row.status
    next_title = row.title
    if title is not None:
        cleaned_title = title.strip()[:160]
        if not cleaned_title:
            raise InvalidHrDataError("arbeidsavtalen må ha en stillingstittel")
        next_title = cleaned_title
    next_workplace = row.workplace
    if workplace is not None:
        cleaned_wp = workplace.strip()[:255]
        if not cleaned_wp:
            raise InvalidHrDataError("arbeidsavtalen må oppgi arbeidssted (aml. § 14-6)")
        next_workplace = cleaned_wp
    next_tariff = (
        tariff_agreement.strip()[:160] or None
        if tariff_agreement is not None
        else row.tariff_agreement
    )

    is_locked_contract = row.signed_at is not None or row.status in (
        HrContractStatus.SIGNERT.value,
        HrContractStatus.AVSLUTTET.value,
    )
    if is_locked_contract:
        if next_status in (HrContractStatus.UTKAST.value, HrContractStatus.SENDT.value):
            raise HrContractStateError(
                "en signert eller avsluttet arbeidsavtale kan ikke settes tilbake til utkast "
                "eller sendt"
            )
        if (
            row.status == HrContractStatus.AVSLUTTET.value
            and next_status != HrContractStatus.AVSLUTTET.value
        ):
            raise HrContractStateError(
                "en avsluttet arbeidsavtale kan ikke settes tilbake til signert"
            )
        is_terminating = (
            row.status != HrContractStatus.AVSLUTTET.value
            and next_status == HrContractStatus.AVSLUTTET.value
        )
        end_date_disallowed = clear_end_date or (next_end != row.end_date and not is_terminating)
        next_salary_q = quantize_money(next_salary) if next_salary is not None else None
        next_hourly_q = quantize_money(next_hourly) if next_hourly is not None else None
        next_hours_q = next_hours.quantize(Decimal("0.01"))
        terms_changed = (
            next_type != row.contract_type
            or next_title != row.title
            or next_start != row.start_date
            or end_date_disallowed
            or next_workplace != row.workplace
            or next_hours_q != row.weekly_hours
            or next_salary_q != row.monthly_salary
            or next_hourly_q != row.hourly_rate
            or next_prob != row.probation_months
            or next_notice != row.notice_months
            or next_tariff != row.tariff_agreement
        )
        if terms_changed:
            raise HrContractStateError(
                "vilkårene i en signert eller avsluttet arbeidsavtale kan ikke endres direkte. "
                "Opprett en ny avtale eller tilleggsavtale, eller sett status til «avsluttet» "
                "ved opphør."
            )

    _validate_contract_terms(
        contract_type=next_type,
        start_date=next_start,
        end_date=next_end,
        weekly_hours=next_hours,
        monthly_salary=next_salary,
        hourly_rate=next_hourly,
        probation_months=next_prob,
        notice_months=next_notice,
        status=next_status,
    )

    row.title = next_title
    row.workplace = next_workplace
    row.contract_type = next_type
    row.start_date = next_start
    row.end_date = next_end
    row.weekly_hours = next_hours.quantize(Decimal("0.01"))
    row.monthly_salary = quantize_money(next_salary) if next_salary is not None else None
    row.hourly_rate = quantize_money(next_hourly) if next_hourly is not None else None
    row.probation_months = next_prob
    row.notice_months = next_notice
    row.tariff_agreement = next_tariff
    if next_status != row.status:
        row.status = next_status
        if next_status == HrContractStatus.SIGNERT.value and row.signed_at is None:
            row.signed_at = utc_now()
    await db.flush()
    return row


async def delete_contract(db: AsyncSession, *, company: Company, contract_id: int) -> None:
    """Delete an unsigned contract draft. Signed or terminated contracts cannot be deleted."""
    row = await get_contract(db, company, contract_id)
    if row.signed_at is not None or row.status in (
        HrContractStatus.SIGNERT.value,
        HrContractStatus.AVSLUTTET.value,
    ):
        raise HrContractStateError(
            "en signert eller avsluttet arbeidsavtale kan ikke slettes. Oppbevar avtalen som "
            "dokumentasjon."
        )
    await db.delete(row)
    await db.flush()


async def render_contract_pdf(
    db: AsyncSession, *, company: Company, contract_id: int
) -> tuple[bytes, str]:
    """Generate an aml. § 14-6 Norwegian employment contract A4 PDF (never prints fnr)."""
    contract = await get_contract(db, company, contract_id)
    emp: Employee = contract.employee
    payroll_settings = await lonn_service.get_settings_for_company(db, company)
    profile = await db.scalar(
        select(HrEmployeeProfile).where(
            HrEmployeeProfile.company_id == company.id,
            HrEmployeeProfile.employee_id == emp.id,
        )
    )
    # ``is None``, not ``or``: a 0 % override is falsy and would fall back to the default.
    fp_rate = (
        emp.feriepenger_rate
        if emp.feriepenger_rate is not None
        else payroll_settings.default_feriepenger_rate
    )
    pdf_bytes = contract_pdf.render_contract_pdf(
        contract_pdf.ContractPdfData(
            contract_id=contract.id,
            company_name=company.name,
            company_orgnr=company.orgnr,
            company_address=_join_address(company.address_line, company.postal_code, company.city),
            employee_name=emp.full_name,
            employee_address=_join_address(emp.address_line, emp.postal_code, emp.city),
            employee_email=emp.email,
            contract_type=contract.contract_type,
            title=contract.title,
            department_name=profile.department_name if profile else None,
            manager_name=profile.manager_name if profile else None,
            workplace=contract.workplace,
            start_date=contract.start_date,
            end_date=contract.end_date,
            weekly_hours=contract.weekly_hours,
            monthly_salary=contract.monthly_salary,
            hourly_rate=contract.hourly_rate,
            probation_months=contract.probation_months,
            notice_months=contract.notice_months,
            tariff_agreement=contract.tariff_agreement,
            feriepenger_rate=fp_rate,
            otp_rate=payroll_settings.otp_rate,
            otp_provider_name=payroll_settings.otp_provider_name,
            otp_provider_orgnr=payroll_settings.otp_provider_orgnr,
            default_payday_day=payroll_settings.default_payday_day,
            status=contract.status,
            signed_at=contract.signed_at,
            generated_on=oslo_today(),
        )
    )
    return pdf_bytes, f"arbeidsavtale-{contract.id}-{emp.id}.pdf"


# --- Onboarding & Offboarding Checklists (HrChecklistItem) ------------------------------


async def list_checklist_items(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    phase: str | None = None,
) -> list[HrChecklistItem]:
    query = (
        select(HrChecklistItem)
        .options(selectinload(HrChecklistItem.employee))
        .where(HrChecklistItem.company_id == company.id)
        .order_by(
            HrChecklistItem.completed.asc(),
            HrChecklistItem.due_date.asc().nullslast(),
            HrChecklistItem.id.asc(),
        )
    )
    if employee_id is not None:
        query = query.where(HrChecklistItem.employee_id == employee_id)
    if phase is not None:
        clean_phase = phase.strip()
        if clean_phase not in _VALID_PHASES:
            raise InvalidHrDataError("fase må være «onboarding» eller «offboarding»")
        query = query.where(HrChecklistItem.phase == clean_phase)
    return list(await db.scalars(query))


async def get_checklist_item(db: AsyncSession, company: Company, item_id: int) -> HrChecklistItem:
    row = await db.scalar(
        select(HrChecklistItem)
        .options(selectinload(HrChecklistItem.employee))
        .where(HrChecklistItem.id == item_id, HrChecklistItem.company_id == company.id)
    )
    if row is None:
        raise HrChecklistItemNotFoundError("finner ikke sjekklistepunktet")
    return row


async def create_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    phase: str,
    title: str,
    due_date: date | None = None,
) -> HrChecklistItem:
    emp = await lonn_service.get_employee(db, company, employee_id)
    clean_phase = phase.strip()
    if clean_phase not in _VALID_PHASES:
        raise InvalidHrDataError("fase må være «onboarding» eller «offboarding»")
    clean_title = title.strip()[:200]
    if not clean_title:
        raise InvalidHrDataError("sjekklistepunktet må ha en tittel")
    row = HrChecklistItem(
        company_id=company.id,
        employee_id=emp.id,
        phase=clean_phase,
        title=clean_title,
        due_date=due_date,
        completed=False,
    )
    db.add(row)
    await db.flush()
    return await get_checklist_item(db, company, row.id)


async def apply_checklist_template(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    phase: str,
    reference_date: date | None = None,
) -> list[HrChecklistItem]:
    """Create the standard Norwegian onboarding or offboarding checklist for an employee."""
    emp = await lonn_service.get_employee(db, company, employee_id)
    clean_phase = phase.strip()
    if clean_phase not in _VALID_PHASES:
        raise InvalidHrDataError("fase må være «onboarding» eller «offboarding»")
    base_date = reference_date or oslo_today()
    template = (
        ONBOARDING_TEMPLATE
        if clean_phase == HrChecklistPhase.ONBOARDING.value
        else OFFBOARDING_TEMPLATE
    )
    created_ids: list[int] = []
    for title, offset_days in template:
        row = HrChecklistItem(
            company_id=company.id,
            employee_id=emp.id,
            phase=clean_phase,
            title=title,
            due_date=base_date + timedelta(days=offset_days),
            completed=False,
        )
        db.add(row)
        await db.flush()
        created_ids.append(row.id)
    return list(
        await db.scalars(
            select(HrChecklistItem)
            .options(selectinload(HrChecklistItem.employee))
            .where(
                HrChecklistItem.company_id == company.id,
                HrChecklistItem.id.in_(created_ids),
            )
            .order_by(HrChecklistItem.id.asc())
        )
    )


async def update_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    item_id: int,
    user_id: int | None,
    title: str | None = None,
    due_date: date | None = None,
    clear_due_date: bool = False,
    completed: bool | None = None,
) -> HrChecklistItem:
    row = await get_checklist_item(db, company, item_id)
    if title is not None:
        cleaned = title.strip()[:200]
        if not cleaned:
            raise InvalidHrDataError("sjekklistepunktet må ha en tittel")
        row.title = cleaned
    if clear_due_date:
        row.due_date = None
    elif due_date is not None:
        row.due_date = due_date
    if completed is not None and completed != row.completed:
        row.completed = completed
        if completed:
            row.completed_at = utc_now()
            row.completed_by_user_id = user_id
        else:
            row.completed_at = None
            row.completed_by_user_id = None
    await db.flush()
    return row


async def delete_checklist_item(db: AsyncSession, *, company: Company, item_id: int) -> None:
    row = await get_checklist_item(db, company, item_id)
    await db.delete(row)
    await db.flush()


# --- Certificates & Courses (HrCertificate) ---------------------------------------------


async def list_certificates(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    expiring_within_days: int | None = None,
    today: date | None = None,
) -> list[HrCertificate]:
    query = (
        select(HrCertificate)
        .options(selectinload(HrCertificate.employee))
        .where(HrCertificate.company_id == company.id)
        .order_by(HrCertificate.expires_at.asc().nullslast(), HrCertificate.name.asc())
    )
    if employee_id is not None:
        query = query.where(HrCertificate.employee_id == employee_id)
    if expiring_within_days is not None:
        if expiring_within_days < 0:
            raise InvalidHrDataError("expiring_within_days kan ikke være negativt")
        cutoff = (today or oslo_today()) + timedelta(days=expiring_within_days)
        query = query.where(
            HrCertificate.expires_at.is_not(None),
            HrCertificate.expires_at <= cutoff,
        )
    return list(await db.scalars(query))


async def get_certificate(db: AsyncSession, company: Company, certificate_id: int) -> HrCertificate:
    row = await db.scalar(
        select(HrCertificate)
        .options(selectinload(HrCertificate.employee))
        .where(HrCertificate.id == certificate_id, HrCertificate.company_id == company.id)
    )
    if row is None:
        raise HrCertificateNotFoundError("finner ikke kurset eller sertifikatet")
    return row


async def create_certificate(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    name: str,
    issuer: str | None = None,
    issued_date: date | None = None,
    expires_at: date | None = None,
    certificate_number: str | None = None,
    notes: str | None = None,
) -> HrCertificate:
    emp = await lonn_service.get_employee(db, company, employee_id)
    clean_name = name.strip()[:160]
    if not clean_name:
        raise InvalidHrDataError("sertifikatet eller kurset må ha et navn")
    if issued_date is not None and expires_at is not None and expires_at < issued_date:
        raise InvalidHrDataError("utløpsdato kan ikke være før utstedelsesdato")
    row = HrCertificate(
        company_id=company.id,
        employee_id=emp.id,
        name=clean_name,
        issuer=(issuer or "").strip()[:160] or None,
        issued_date=issued_date,
        expires_at=expires_at,
        certificate_number=(certificate_number or "").strip()[:80] or None,
        notes=(notes or "").strip()[:500] or None,
        created_at=utc_now(),
    )
    db.add(row)
    await db.flush()
    return await get_certificate(db, company, row.id)


async def update_certificate(
    db: AsyncSession,
    *,
    company: Company,
    certificate_id: int,
    name: str | None = None,
    issuer: str | None = None,
    issued_date: date | None = None,
    expires_at: date | None = None,
    clear_expires_at: bool = False,
    certificate_number: str | None = None,
    notes: str | None = None,
) -> HrCertificate:
    row = await get_certificate(db, company, certificate_id)
    if name is not None:
        cleaned = name.strip()[:160]
        if not cleaned:
            raise InvalidHrDataError("sertifikatet eller kurset må ha et navn")
        row.name = cleaned
    if issuer is not None:
        row.issuer = issuer.strip()[:160] or None
    if issued_date is not None:
        row.issued_date = issued_date
    if clear_expires_at:
        row.expires_at = None
    elif expires_at is not None:
        row.expires_at = expires_at
    if (
        row.issued_date is not None
        and row.expires_at is not None
        and row.expires_at < row.issued_date
    ):
        raise InvalidHrDataError("utløpsdato kan ikke være før utstedelsesdato")
    if certificate_number is not None:
        row.certificate_number = certificate_number.strip()[:80] or None
    if notes is not None:
        row.notes = notes.strip()[:500] or None
    await db.flush()
    return row


async def delete_certificate(db: AsyncSession, *, company: Company, certificate_id: int) -> None:
    row = await get_certificate(db, company, certificate_id)
    await db.delete(row)
    await db.flush()


# --- Equipment Register (HrEquipment) ---------------------------------------------------


async def list_equipment(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    unreturned_only: bool = False,
) -> list[HrEquipment]:
    query = (
        select(HrEquipment)
        .options(selectinload(HrEquipment.employee))
        .where(HrEquipment.company_id == company.id)
        .order_by(HrEquipment.returned_on.asc().nullsfirst(), HrEquipment.handed_out_on.desc())
    )
    if employee_id is not None:
        query = query.where(HrEquipment.employee_id == employee_id)
    if unreturned_only:
        query = query.where(HrEquipment.returned_on.is_(None))
    return list(await db.scalars(query))


async def get_equipment(db: AsyncSession, company: Company, equipment_id: int) -> HrEquipment:
    row = await db.scalar(
        select(HrEquipment)
        .options(selectinload(HrEquipment.employee))
        .where(HrEquipment.id == equipment_id, HrEquipment.company_id == company.id)
    )
    if row is None:
        raise HrEquipmentNotFoundError("finner ikke utstyrsregistreringen")
    return row


async def create_equipment(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    item_name: str,
    handed_out_on: date,
    serial_number: str | None = None,
    returned_on: date | None = None,
    value_nok: Decimal | None = None,
    notes: str | None = None,
) -> HrEquipment:
    emp = await lonn_service.get_employee(db, company, employee_id)
    clean_name = item_name.strip()[:160]
    if not clean_name:
        raise InvalidHrDataError("utstyret må ha et navn")
    if returned_on is not None and returned_on < handed_out_on:
        raise InvalidHrDataError("innleveringsdato kan ikke være før utleveringsdato")
    if value_nok is not None and value_nok < ZERO:
        raise InvalidHrDataError("verdi i NOK kan ikke være negativ")
    row = HrEquipment(
        company_id=company.id,
        employee_id=emp.id,
        item_name=clean_name,
        serial_number=(serial_number or "").strip()[:120] or None,
        handed_out_on=handed_out_on,
        returned_on=returned_on,
        value_nok=quantize_money(value_nok) if value_nok is not None else None,
        notes=(notes or "").strip()[:500] or None,
        created_at=utc_now(),
    )
    db.add(row)
    await db.flush()
    return await get_equipment(db, company, row.id)


async def update_equipment(
    db: AsyncSession,
    *,
    company: Company,
    equipment_id: int,
    item_name: str | None = None,
    serial_number: str | None = None,
    handed_out_on: date | None = None,
    returned_on: date | None = None,
    clear_returned_on: bool = False,
    value_nok: Decimal | None = None,
    notes: str | None = None,
) -> HrEquipment:
    row = await get_equipment(db, company, equipment_id)
    if item_name is not None:
        cleaned = item_name.strip()[:160]
        if not cleaned:
            raise InvalidHrDataError("utstyret må ha et navn")
        row.item_name = cleaned
    if serial_number is not None:
        row.serial_number = serial_number.strip()[:120] or None
    if handed_out_on is not None:
        row.handed_out_on = handed_out_on
    if clear_returned_on:
        row.returned_on = None
    elif returned_on is not None:
        row.returned_on = returned_on
    if row.returned_on is not None and row.returned_on < row.handed_out_on:
        raise InvalidHrDataError("innleveringsdato kan ikke være før utleveringsdato")
    if value_nok is not None:
        if value_nok < ZERO:
            raise InvalidHrDataError("verdi i NOK kan ikke være negativ")
        row.value_nok = quantize_money(value_nok)
    if notes is not None:
        row.notes = notes.strip()[:500] or None
    await db.flush()
    return row


async def delete_equipment(db: AsyncSession, *, company: Company, equipment_id: int) -> None:
    row = await get_equipment(db, company, equipment_id)
    await db.delete(row)
    await db.flush()
