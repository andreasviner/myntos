"""Payroll (lønn) domain service: settings, employees, runs, posting, reversals, payslips.

All database queries are strictly scoped to ``company.id`` (docs/company-isolation.md).
Nothing here commits; the request owns the transaction boundary.

Key legal & accounting invariants enforced here:
- **2026 Forskuddstrekk Reform («Fremtidens innkreving»):** mandatory 1950
  Skattetrekkskonto is abolished. Forskuddstrekk sits on 2600 until paid directly
  to Skatteetaten (7694 05 24802) at latest the next Norwegian business day after
  payday. Account 1950 is never created or posted to.
- **Immutability & Period Locks:** posting a payroll run creates one balanced,
  VAT-free voucher in journal ``LONN`` dated on ``payday``, checked through
  ``ledger_service.ensure_financial_year(db, company, payday.year, on=payday)``
  so closed years and locked months refuse both posting and reversal. Posted runs
  are never edited or deleted; corrections go through :func:`reverse_payroll_run`
  with a written reason stored in ``VoucherExplanation``.
- **GDPR:** Employee ``fnr`` is encrypted at rest with Fernet, deduplicated per
  company via keyed HMAC-SHA256, masked in all responses, never logged, and never
  printed on payslip PDFs.
"""

from __future__ import annotations

import calendar
import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE, VoucherExplanation
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.chart import (
    AGA_EXPENSE_ACCOUNT,
    AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
    AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    HOLIDAY_PAY_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    OTP_EXPENSE_ACCOUNT,
    OTP_PAYABLE_ACCOUNT,
    PAYROLL_JOURNAL_DESCRIPTION,
    PAYROLL_JOURNAL_ID,
    PAYROLL_JOURNAL_TYPE,
    PAYROLL_VOUCHER_TYPE,
    SALARY_EXPENSE_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.errors import InvalidBankAccountError, InvalidOrgnrError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, feriepenger, payslip_pdf, pii, skattetrekk
from myntos.domain.lonn.errors import (
    DuplicateEmployeeError,
    EmployeeNotFoundError,
    EmploymentNotFoundError,
    InvalidPayrollDataError,
    PayrollRunConflictError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
    PayslipNotFoundError,
    SkattekortNotAvailableError,
    SkattekortRemoteError,
)
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    EmploymentType,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

_OCCUPATION_RE = re.compile(r"^[0-9]{7}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_VALID_EMPLOYMENT_TYPES = {e.value for e in EmploymentType}
_VALID_SALARY_TYPES = frozenset({"fastloenn", "timeloenn", "provisjon"})


def is_skattekort_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and Skatteetaten Skattekort API are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and ske_skattekort.is_configured(cfg)
    )


# --- Payroll settings -------------------------------------------------------------------


async def get_settings_for_company(db: AsyncSession, company: Company) -> PayrollSettings:
    """Return the company's payroll settings row, or an unsaved default instance."""
    row = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == company.id))
    if row is not None:
        return row
    return PayrollSettings(
        company_id=company.id,
        underenhet_orgnr=None,
        aga_zone="1",
        aga_beregningsregel="generelleNaeringer",
        default_feriepenger_rate=feriepenger.RATE_FIVE_WEEKS,
        otp_rate=Decimal("0.0200"),
        otp_provider_name=None,
        otp_provider_orgnr=None,
        default_payday_day=25,
        updated_at=utc_now(),
    )


async def upsert_settings(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    underenhet_orgnr: str | None = None,
    aga_zone: str = "1",
    aga_beregningsregel: str = "generelleNaeringer",
    default_feriepenger_rate: Decimal = feriepenger.RATE_FIVE_WEEKS,
    otp_rate: Decimal = Decimal("0.0200"),
    otp_provider_name: str | None = None,
    otp_provider_orgnr: str | None = None,
    default_payday_day: int = 25,
) -> PayrollSettings:
    """Validate and save company payroll settings."""
    zone = aga.validate_aga_zone(aga_zone)
    rule = aga.validate_aga_rule(aga_beregningsregel)
    fp_rate = feriepenger.validate_feriepenger_rate(default_feriepenger_rate)
    if otp_rate < ZERO or otp_rate > Decimal("0.2500"):
        raise InvalidPayrollDataError("OTP-sats må være mellom 0 % og 25 % (0.00 til 0.25)")
    if not 1 <= default_payday_day <= 31:
        raise InvalidPayrollDataError("standard utbetalingsdag må være mellom 1 og 31")

    clean_underenhet: str | None = None
    if underenhet_orgnr is not None and underenhet_orgnr.strip():
        try:
            clean_underenhet = validate_orgnr(underenhet_orgnr)
        except InvalidOrgnrError as err:
            raise InvalidPayrollDataError(f"ugyldig virksomhetsnummer (underenhet): {err}") from err

    clean_otp_orgnr: str | None = None
    if otp_provider_orgnr is not None and otp_provider_orgnr.strip():
        try:
            clean_otp_orgnr = validate_orgnr(otp_provider_orgnr)
        except InvalidOrgnrError as err:
            raise InvalidPayrollDataError(f"ugyldig org.nr. for OTP-leverandør: {err}") from err

    clean_otp_name = (otp_provider_name or "").strip()[:128] or None

    row = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == company.id))
    now = utc_now()
    if row is None:
        row = PayrollSettings(
            company_id=company.id,
            underenhet_orgnr=clean_underenhet,
            aga_zone=zone,
            aga_beregningsregel=rule,
            default_feriepenger_rate=fp_rate,
            otp_rate=otp_rate.quantize(Decimal("0.0001")),
            otp_provider_name=clean_otp_name,
            otp_provider_orgnr=clean_otp_orgnr,
            default_payday_day=default_payday_day,
            updated_at=now,
            updated_by_user_id=user_id,
        )
        db.add(row)
    else:
        row.underenhet_orgnr = clean_underenhet
        row.aga_zone = zone
        row.aga_beregningsregel = rule
        row.default_feriepenger_rate = fp_rate
        row.otp_rate = otp_rate.quantize(Decimal("0.0001"))
        row.otp_provider_name = clean_otp_name
        row.otp_provider_orgnr = clean_otp_orgnr
        row.default_payday_day = default_payday_day
        row.updated_at = now
        row.updated_by_user_id = user_id

    await db.flush()
    return row


# --- Employees & Employments ------------------------------------------------------------


def _validate_bank_or_none(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    try:
        return validate_bank_account(raw)
    except InvalidBankAccountError as err:
        raise InvalidPayrollDataError(str(err)) from err


def _validate_country(raw: str | None) -> str:
    cleaned = (raw or "NO").strip().upper()
    if not _COUNTRY_RE.match(cleaned):
        raise InvalidPayrollDataError("landkode må være to store bokstaver (for eksempel NO)")
    return cleaned


def _validate_occupation_code(raw: str) -> str:
    cleaned = raw.strip()
    if not _OCCUPATION_RE.match(cleaned):
        raise InvalidPayrollDataError(
            "yrkeskode (STYRK-08) må være 7 siffer (for eksempel 1120105 for daglig leder)"
        )
    return cleaned


async def list_employees(
    db: AsyncSession, company: Company, *, include_inactive: bool = False
) -> list[Employee]:
    query = (
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.company_id == company.id)
        .order_by(Employee.is_active.desc(), Employee.full_name, Employee.id)
    )
    if not include_inactive:
        query = query.where(Employee.is_active.is_(True))
    return list(await db.scalars(query))


async def get_employee(db: AsyncSession, company: Company, employee_id: int) -> Employee:
    emp = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return emp


async def create_employee(
    db: AsyncSession,
    *,
    company: Company,
    full_name: str,
    fnr: str,
    employee_number: str | None = None,
    email: str | None = None,
    bank_account: str | None = None,
    birth_date: date | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country_code: str = "NO",
    feriepenger_rate: Decimal | None = None,
    settings: Settings | None = None,
) -> Employee:
    """Validate, encrypt ``fnr``, and create an employee on ``company``."""
    name = full_name.strip()
    if not name:
        raise InvalidPayrollDataError("den ansatte må ha et navn")
    clean_fnr = pii.validate_fnr(fnr)
    encrypted = pii.seal_fnr(clean_fnr, settings=settings)
    digest = pii.fnr_hmac(company.id, clean_fnr, settings=settings)
    masked = pii.mask_fnr(clean_fnr)
    derived_birth = birth_date or pii.birth_date_from_fnr(clean_fnr)
    clean_bank = _validate_bank_or_none(bank_account)
    clean_country = _validate_country(country_code)
    clean_fp = (
        feriepenger.validate_feriepenger_rate(feriepenger_rate)
        if feriepenger_rate is not None
        else None
    )

    existing = await db.scalar(
        select(Employee.id).where(Employee.company_id == company.id, Employee.fnr_hmac == digest)
    )
    if existing is not None:
        raise DuplicateEmployeeError(
            "det finnes allerede en ansatt med dette fødselsnummeret i selskapet"
        )

    now = utc_now()
    employee = Employee(
        company_id=company.id,
        employee_number=(employee_number or "").strip()[:32] or None,
        full_name=name[:255],
        email=(email or "").strip()[:255] or None,
        bank_account=clean_bank,
        fnr_encrypted=encrypted,
        fnr_hmac=digest,
        fnr_masked=masked,
        birth_date=derived_birth,
        address_line=(address_line or "").strip()[:255] or None,
        postal_code=(postal_code or "").strip()[:16] or None,
        city=(city or "").strip()[:128] or None,
        country_code=clean_country,
        feriepenger_rate=clean_fp,
        is_active=True,
        created_at=now,
        updated_at=now,
        employments=[],
    )
    db.add(employee)
    try:
        await db.flush()
    except IntegrityError as err:
        raise DuplicateEmployeeError(
            "det finnes allerede en ansatt med dette fødselsnummeret i selskapet"
        ) from err
    return employee


async def update_employee(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    full_name: str | None = None,
    employee_number: str | None = None,
    email: str | None = None,
    bank_account: str | None = None,
    update_bank_account: bool = False,
    birth_date: date | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country_code: str | None = None,
    feriepenger_rate: Decimal | None = None,
    clear_feriepenger_rate: bool = False,
    is_active: bool | None = None,
) -> Employee:
    emp = await get_employee(db, company, employee_id)
    if full_name is not None:
        cleaned = full_name.strip()
        if not cleaned:
            raise InvalidPayrollDataError("den ansatte må ha et navn")
        emp.full_name = cleaned[:255]
    if employee_number is not None:
        emp.employee_number = employee_number.strip()[:32] or None
    if email is not None:
        emp.email = email.strip()[:255] or None
    if update_bank_account:
        emp.bank_account = _validate_bank_or_none(bank_account)
    if birth_date is not None:
        emp.birth_date = birth_date
    if address_line is not None:
        emp.address_line = address_line.strip()[:255] or None
    if postal_code is not None:
        emp.postal_code = postal_code.strip()[:16] or None
    if city is not None:
        emp.city = city.strip()[:128] or None
    if country_code is not None:
        emp.country_code = _validate_country(country_code)
    if clear_feriepenger_rate:
        emp.feriepenger_rate = None
    elif feriepenger_rate is not None:
        emp.feriepenger_rate = feriepenger.validate_feriepenger_rate(feriepenger_rate)
    if is_active is not None:
        emp.is_active = is_active
    emp.updated_at = utc_now()
    await db.flush()
    return emp


async def set_manual_skattekort(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    skattekort_type: str,
    year: int,
    tabellnummer: str | None = None,
    prosent: Decimal | None = None,
    frikort_belop: Decimal | None = None,
    frikort_brukt: Decimal | None = None,
) -> Employee:
    """Manually register or update an employee's tax card (fallback when not fetched)."""
    emp = await get_employee(db, company, employee_id)
    try:
        card_type = SkattekortType(skattekort_type)
    except ValueError as err:
        raise InvalidPayrollDataError(
            "ugyldig skattekorttype. Velg tabellkort, prosentkort, frikort, kildeskatt eller "
            "mangler."
        ) from err

    if not 2020 <= year <= 2100:
        raise InvalidPayrollDataError("ugyldig inntektsår for skattekort")

    clean_tabell: str | None = None
    clean_prosent: Decimal | None = None
    clean_frikort: Decimal | None = None

    if card_type is SkattekortType.TABELLKORT:
        spec = skattetrekk.parse_tabellnummer(tabellnummer or "8000")
        clean_tabell = spec.code
        if prosent is not None:
            if prosent < ZERO or prosent > Decimal("100"):
                raise InvalidPayrollDataError("prosentsats for biinntekt må være mellom 0 og 100")
            clean_prosent = prosent.quantize(Decimal("0.01"))
    elif card_type in (SkattekortType.PROSENTKORT, SkattekortType.KILDESKATT):
        if prosent is None or prosent < ZERO or prosent > Decimal("100"):
            raise InvalidPayrollDataError("prosentsats må være mellom 0 og 100")
        clean_prosent = prosent.quantize(Decimal("0.01"))
    elif card_type is SkattekortType.FRIKORT:
        if frikort_belop is None or frikort_belop < ZERO:
            raise InvalidPayrollDataError("frikortbeløp må være 0 eller større")
        clean_frikort = quantize_money(frikort_belop)

    emp.skattekort_type = card_type.value
    emp.skattekort_year = year
    emp.skattekort_tabell = clean_tabell
    emp.skattekort_prosent = clean_prosent
    emp.skattekort_frikort_belop = clean_frikort
    if frikort_brukt is not None:
        if frikort_brukt < ZERO:
            raise InvalidPayrollDataError("brukt frikortbeløp kan ikke være negativt")
        emp.skattekort_frikort_brukt = quantize_money(frikort_brukt)
    emp.skattekort_source = "manuell"
    emp.skattekort_fetched_at = utc_now()
    emp.updated_at = utc_now()
    await db.flush()
    return emp


async def fetch_skattekort_from_skatteetaten(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    employee_ids: list[int] | None = None,
    settings: Settings | None = None,
) -> tuple[list[Employee], int]:
    """Fetch electronic tax cards from Skatteetaten via Maskinporten systembruker."""
    cfg = settings or get_settings()
    if not is_skattekort_available(cfg):
        raise SkattekortNotAvailableError(
            "Skatteetaten Skattekort API er ikke konfigurert i denne installasjonen. "
            "Registrer skattekort manuelt på den ansatte."
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.SKATTEKORT_RESOURCE
    )
    if sysuser is None:
        raise SkattekortNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
            "«Skattekort til arbeidsgiver». Opprett eller oppdater systembruker under "
            "Innstillinger for selskapet → Altinn-tilkobling."
        )

    query = (
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.company_id == company.id, Employee.is_active.is_(True))
        .order_by(Employee.id)
    )
    if employee_ids:
        query = query.where(Employee.id.in_(employee_ids))
    employees = list(await db.scalars(query))
    if not employees:
        raise InvalidPayrollDataError("ingen aktive ansatte å hente skattekort for")

    fnr_to_emp: dict[str, Employee] = {}
    for emp in employees:
        plain_fnr = pii.open_fnr(emp.fnr_encrypted, settings=cfg)
        fnr_to_emp[plain_fnr] = emp

    try:
        token = await get_token_provider().get_access_token(
            [ske_skattekort.SCOPE],
            systemuser_org=company.orgnr,
            external_ref=sysuser.external_ref,
        )
        cards = await ske_skattekort.fetch_skattekort_for_employees(
            token,
            orgnr=company.orgnr,
            year=year,
            fnrs=list(fnr_to_emp.keys()),
            settings=cfg,
        )
    except MaskinportenError as err:
        logger.error("Maskinporten token failed for Skattekort (company %s)", company.id)
        raise SkattekortRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for skattekort."
        ) from err
    except ske_skattekort.SkatteetatenSkattekortError as err:
        logger.error(
            "Skatteetaten Skattekort failed for company %s (status=%s code=%s)",
            company.id,
            err.status_code,
            err.code,
        )
        raise SkattekortRemoteError(err.message) from err

    now = utc_now()
    updated_count = 0
    for card in cards:
        matched_emp = fnr_to_emp.get(card.fnr)
        if matched_emp is None:
            continue
        matched_emp.skattekort_type = card.skattekort_type.value
        matched_emp.skattekort_year = card.year or year
        matched_emp.skattekort_tabell = card.tabellnummer
        matched_emp.skattekort_prosent = (
            card.prosent.quantize(Decimal("0.01")) if card.prosent is not None else None
        )
        matched_emp.skattekort_frikort_belop = (
            quantize_money(card.frikort_belop) if card.frikort_belop is not None else None
        )
        matched_emp.skattekort_source = "skatteetaten"
        matched_emp.skattekort_fetched_at = now
        matched_emp.skattekort_identifikator = card.identifikator
        matched_emp.updated_at = now
        updated_count += 1

    await db.flush()
    return employees, updated_count


async def create_employment(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    start_date: date,
    monthly_salary: Decimal,
    arbeidsforhold_id: str | None = None,
    employment_type: str = EmploymentType.ORDINAERT.value,
    end_date: date | None = None,
    end_reason: str | None = None,
    occupation_code: str = "1120105",
    fte_percent: Decimal = Decimal("100.00"),
    hours_per_week: Decimal = Decimal("37.50"),
    salary_type: str = "fastloenn",
    remuneration_type: str = "fastloenn",
    working_time_scheme: str = "ikkeSkift",
    is_primary: bool = True,
) -> Employment:
    emp = await get_employee(db, company, employee_id)
    if employment_type not in _VALID_EMPLOYMENT_TYPES:
        raise InvalidPayrollDataError(f"ugyldig arbeidsforholdstype «{employment_type}»")
    if salary_type not in _VALID_SALARY_TYPES:
        raise InvalidPayrollDataError(f"ugyldig lønnstype «{salary_type}»")
    if monthly_salary < ZERO:
        raise InvalidPayrollDataError("månedslønn kan ikke være negativ")
    if fte_percent < ZERO or fte_percent > Decimal("100"):
        raise InvalidPayrollDataError("stillingsprosent må være mellom 0 og 100")
    if hours_per_week <= ZERO or hours_per_week > Decimal("168"):
        raise InvalidPayrollDataError("antall timer per uke for 100 % stilling må være over 0")
    if end_date is not None and end_date < start_date:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")
    clean_occ = _validate_occupation_code(occupation_code)

    af_id = (arbeidsforhold_id or "").strip()[:64]
    if not af_id:
        seq = len(emp.employments) + 1
        af_id = f"AF-{emp.id}-{seq}"

    now = utc_now()
    employment = Employment(
        company_id=company.id,
        employee_id=emp.id,
        arbeidsforhold_id=af_id,
        employment_type=employment_type,
        start_date=start_date,
        end_date=end_date,
        end_reason=(end_reason or "").strip()[:64] or None,
        occupation_code=clean_occ,
        fte_percent=fte_percent.quantize(Decimal("0.01")),
        hours_per_week=hours_per_week.quantize(Decimal("0.01")),
        salary_type=salary_type,
        monthly_salary=quantize_money(monthly_salary),
        remuneration_type=(remuneration_type or "fastloenn").strip()[:32],
        working_time_scheme=(working_time_scheme or "ikkeSkift").strip()[:32],
        is_primary=is_primary,
        created_at=now,
        updated_at=now,
    )
    db.add(employment)
    try:
        await db.flush()
    except IntegrityError as err:
        raise PayrollRunConflictError(
            f"arbeidsforhold-ID «{af_id}» er allerede i bruk i dette selskapet"
        ) from err
    return employment


async def get_employment(db: AsyncSession, company: Company, employment_id: int) -> Employment:
    row = await db.scalar(
        select(Employment).where(
            Employment.id == employment_id, Employment.company_id == company.id
        )
    )
    if row is None:
        raise EmploymentNotFoundError("finner ikke arbeidsforholdet")
    return row


async def update_employment(
    db: AsyncSession,
    *,
    company: Company,
    employment_id: int,
    monthly_salary: Decimal | None = None,
    fte_percent: Decimal | None = None,
    hours_per_week: Decimal | None = None,
    occupation_code: str | None = None,
    end_date: date | None = None,
    clear_end_date: bool = False,
    end_reason: str | None = None,
    is_primary: bool | None = None,
) -> Employment:
    emp = await get_employment(db, company, employment_id)
    if monthly_salary is not None:
        if monthly_salary < ZERO:
            raise InvalidPayrollDataError("månedslønn kan ikke være negativ")
        emp.monthly_salary = quantize_money(monthly_salary)
    if fte_percent is not None:
        if fte_percent < ZERO or fte_percent > Decimal("100"):
            raise InvalidPayrollDataError("stillingsprosent må være mellom 0 og 100")
        emp.fte_percent = fte_percent.quantize(Decimal("0.01"))
    if hours_per_week is not None:
        if hours_per_week <= ZERO or hours_per_week > Decimal("168"):
            raise InvalidPayrollDataError("antall timer per uke for 100 % stilling må være over 0")
        emp.hours_per_week = hours_per_week.quantize(Decimal("0.01"))
    if occupation_code is not None:
        emp.occupation_code = _validate_occupation_code(occupation_code)
    if clear_end_date:
        emp.end_date = None
        emp.end_reason = None
    elif end_date is not None:
        if end_date < emp.start_date:
            raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")
        emp.end_date = end_date
        if end_reason is not None:
            emp.end_reason = end_reason.strip()[:64] or None
    elif end_reason is not None:
        emp.end_reason = end_reason.strip()[:64] or None
    if is_primary is not None:
        emp.is_primary = is_primary
    emp.updated_at = utc_now()
    await db.flush()
    return emp


# --- Payroll calculation, preview, draft, post, reverse ---------------------------------


@dataclass(frozen=True)
class LineOverrideInput:
    """Optional per-employee adjustments when creating/previewing a payroll run."""

    employee_id: int
    base_salary: Decimal | None = None
    bonus: Decimal = ZERO
    other_taxable: Decimal = ZERO
    vacation_deduction: Decimal = ZERO
    holiday_pay_payout: Decimal | None = None


@dataclass(frozen=True)
class PlannedVoucherLine:
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class ComputedRunLine:
    employee_id: int
    employment_id: int | None
    employee_name: str
    fnr_masked: str
    skattekort_type: str
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    base_salary: Decimal
    bonus: Decimal
    other_taxable: Decimal
    vacation_deduction: Decimal
    holiday_pay_payout: Decimal
    gross_salary: Decimal
    forskuddstrekk: Decimal
    net_pay: Decimal
    feriepenger_basis: Decimal
    feriepenger_rate: Decimal
    feriepenger_accrued: Decimal
    aga_basis: Decimal
    aga_amount: Decimal
    aga_feriepenger_accrued: Decimal
    otp_basis: Decimal
    otp_amount: Decimal
    prior_year_accrued_aga_released: Decimal


@dataclass(frozen=True)
class PayrollPreview:
    year: int
    month: int
    period: str
    payday: date
    is_june_settlement: bool
    halv_skatt: bool
    aga_zone: str
    aga_beregningsregel: str
    aga_rate: Decimal
    otp_rate: Decimal
    forskuddstrekk_due_date: date
    aga_due_date: date
    total_gross: Decimal
    total_holiday_pay_payout: Decimal
    total_vacation_deduction: Decimal
    total_forskuddstrekk: Decimal
    total_net: Decimal
    total_aga: Decimal
    total_feriepenger_accrued: Decimal
    total_aga_feriepenger_accrued: Decimal
    total_otp: Decimal
    lines: list[ComputedRunLine]
    voucher_lines: list[PlannedVoucherLine]
    warnings: list[str]


def _default_payday(year: int, month: int, preferred_day: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(preferred_day, last_day))


def _active_employment_for_period(
    employments: Sequence[Employment], period_start: date, period_end: date
) -> Employment | None:
    active = [
        e
        for e in employments
        if e.start_date <= period_end and (e.end_date is None or e.end_date >= period_start)
    ]
    if not active:
        return None
    primary = [e for e in active if e.is_primary]
    return primary[0] if primary else active[0]


async def _ytd_totals_for_year(
    db: AsyncSession, company: Company, year: int
) -> tuple[dict[int, dict[str, Decimal]], Decimal]:
    """Return per-employee YTD figures and company-wide YTD AGA basis for posted runs."""
    rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.gross_salary), ZERO),
                func.coalesce(func.sum(PayrollRunLine.forskuddstrekk), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_basis), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRunLine.aga_basis), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()

    by_emp: dict[int, dict[str, Decimal]] = {}
    company_aga_basis = ZERO
    for emp_id, gross, tax, fp_basis, fp_accrued, aga_basis in rows:
        by_emp[int(emp_id)] = {
            "gross": Decimal(str(gross)),
            "forskuddstrekk": Decimal(str(tax)),
            "feriepenger_basis": Decimal(str(fp_basis)),
            "feriepenger_accrued": Decimal(str(fp_accrued)),
            "aga_basis": Decimal(str(aga_basis)),
        }
        company_aga_basis += Decimal(str(aga_basis))
    return by_emp, company_aga_basis


async def _prior_year_accrued_feriepenger(
    db: AsyncSession, company: Company, prior_year: int
) -> dict[int, tuple[Decimal, Decimal]]:
    """Return ``{employee_id: (accrued_feriepenger, accrued_aga)}`` for ``prior_year``."""
    rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRunLine.aga_feriepenger_accrued), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == prior_year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()
    return {int(emp_id): (Decimal(str(fp)), Decimal(str(aga_fp))) for emp_id, fp, aga_fp in rows}


def _build_voucher_plan(
    *,
    period: str,
    lines: Sequence[ComputedRunLine],
    is_june_settlement: bool,
) -> list[PlannedVoucherLine]:
    """Assemble balanced, VAT-free NS 4102 voucher lines for a payroll run."""
    total_earnings = sum((ln.base_salary + ln.bonus + ln.other_taxable for ln in lines), ZERO)
    total_vac_ded = sum((ln.vacation_deduction for ln in lines), ZERO)
    total_holiday_payout = sum((ln.holiday_pay_payout for ln in lines), ZERO)
    total_tax = sum((ln.forskuddstrekk for ln in lines), ZERO)
    total_net = sum((ln.net_pay for ln in lines), ZERO)
    total_aga = sum((ln.aga_amount for ln in lines), ZERO)
    total_fp_acc = sum((ln.feriepenger_accrued for ln in lines), ZERO)
    total_aga_fp_acc = sum((ln.aga_feriepenger_accrued for ln in lines), ZERO)
    total_otp = sum((ln.otp_amount for ln in lines), ZERO)
    total_prior_aga_released = sum((ln.prior_year_accrued_aga_released for ln in lines), ZERO)

    voucher: list[PlannedVoucherLine] = []

    # 1. Gross wages, optional vacation deduction, June holiday pay settlement,
    #    withholding tax (2600), and net salary payable (2930).
    if total_earnings > ZERO:
        voucher.append(
            PlannedVoucherLine(SALARY_EXPENSE_ACCOUNT, f"Bruttolønn {period}", total_earnings, ZERO)
        )
    if total_vac_ded > ZERO:
        voucher.append(
            PlannedVoucherLine(
                SALARY_EXPENSE_ACCOUNT, f"Trekk i lønn for ferie {period}", ZERO, total_vac_ded
            )
        )
    if total_holiday_payout > ZERO:
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT,
                f"Utbetaling av opptjente feriepenger {period}",
                total_holiday_payout,
                ZERO,
            )
        )
    if total_tax > ZERO:
        voucher.append(
            PlannedVoucherLine(
                WITHHOLDING_TAX_ACCOUNT,
                f"Forskuddstrekk {period} (betales direkte til Skatteetaten)",
                ZERO,
                total_tax,
            )
        )
    if total_net > ZERO:
        voucher.append(
            PlannedVoucherLine(
                SALARY_PAYABLE_ACCOUNT, f"Skyldig nettolønn {period}", ZERO, total_net
            )
        )
    elif total_net < ZERO:
        voucher.append(
            PlannedVoucherLine(
                SALARY_PAYABLE_ACCOUNT, f"Korrigering skyldig lønn {period}", -total_net, ZERO
            )
        )

    # 2. Arbeidsgiveravgift (5400 / 2770) + June release of prior accrued AGA on holiday pay
    #    (2780 -> 2770, with any rate difference adjusted on 5401).
    if is_june_settlement and total_holiday_payout > ZERO and total_prior_aga_released > ZERO:
        # Release prior-year accrued AGA from 2780 to 2770, and book remaining AGA
        # (including salary+OTP and any AGA rate delta on holiday pay) to 5400/5401.
        aga_on_salary_and_otp = total_aga - total_prior_aga_released
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Avregning påløpt AGA på feriepenger {period}",
                total_prior_aga_released,
                ZERO,
            )
        )
        if aga_on_salary_and_otp > ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_EXPENSE_ACCOUNT,
                    f"Arbeidsgiveravgift lønn og OTP {period}",
                    aga_on_salary_and_otp,
                    ZERO,
                )
            )
        elif aga_on_salary_and_otp < ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                    f"Justering AGA feriepenger / ferietrekk {period}",
                    ZERO,
                    -aga_on_salary_and_otp,
                )
            )
        if total_aga > ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_PAYABLE_ACCOUNT, f"Skyldig arbeidsgiveravgift {period}", ZERO, total_aga
                )
            )
        elif total_aga < ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_PAYABLE_ACCOUNT,
                    f"Justering skyldig arbeidsgiveravgift {period}",
                    -total_aga,
                    ZERO,
                )
            )
    else:
        if total_aga > ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_EXPENSE_ACCOUNT, f"Arbeidsgiveravgift {period}", total_aga, ZERO
                )
            )
            voucher.append(
                PlannedVoucherLine(
                    AGA_PAYABLE_ACCOUNT, f"Skyldig arbeidsgiveravgift {period}", ZERO, total_aga
                )
            )
        elif total_aga < ZERO:
            voucher.append(
                PlannedVoucherLine(
                    AGA_PAYABLE_ACCOUNT,
                    f"Justering skyldig arbeidsgiveravgift {period}",
                    -total_aga,
                    ZERO,
                )
            )
            voucher.append(
                PlannedVoucherLine(
                    AGA_EXPENSE_ACCOUNT, f"Justering arbeidsgiveravgift {period}", ZERO, -total_aga
                )
            )

    # 3. Accrued feriepenger (5020 / 2940) and accrued AGA on feriepenger (5401 / 2780).
    if total_fp_acc > ZERO:
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_EXPENSE_ACCOUNT, f"Avsetning feriepenger {period}", total_fp_acc, ZERO
            )
        )
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT, f"Skyldige feriepenger {period}", ZERO, total_fp_acc
            )
        )
    if total_aga_fp_acc > ZERO:
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Avsetning AGA av feriepenger {period}",
                total_aga_fp_acc,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Påløpt AGA på feriepenger {period}",
                ZERO,
                total_aga_fp_acc,
            )
        )

    # 4. Employer OTP pension (5940 / 2950).
    if total_otp > ZERO:
        voucher.append(
            PlannedVoucherLine(
                OTP_EXPENSE_ACCOUNT,
                f"Obligatorisk tjenestepensjon (OTP) {period}",
                total_otp,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(OTP_PAYABLE_ACCOUNT, f"Skyldig OTP {period}", ZERO, total_otp)
        )

    return voucher


async def preview_payroll_run(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    payday: date | None = None,
    is_june_settlement: bool = False,
    halv_skatt: bool = False,
    overrides: Sequence[LineOverrideInput] = (),
) -> PayrollPreview:
    """Compute a complete payroll run and its double-entry voucher without writing anything."""
    if not 2020 <= year <= 2100:
        raise InvalidPayrollDataError(f"ugyldig år for lønnskjøring: {year}")
    if not 1 <= month <= 12:
        raise InvalidPayrollDataError(f"ugyldig måned for lønnskjøring: {month}")
    if halv_skatt and month not in (11, 12):
        raise InvalidPayrollDataError("halvt skattetrekk kan bare brukes i november eller desember")
    if is_june_settlement and month != 6:
        raise InvalidPayrollDataError(
            "feriepengeoppgjør (is_june_settlement) gjelder juni (måned 6)"
        )

    settings_row = await get_settings_for_company(db, company)
    chosen_payday = payday or _default_payday(year, month, settings_row.default_payday_day)
    if chosen_payday.year != year or chosen_payday.month != month:
        raise InvalidPayrollDataError(
            f"utbetalingsdato ({chosen_payday.isoformat()}) må ligge i lønnsperioden "
            f"{year:04d}-{month:02d}"
        )

    employees = await list_employees(db, company, include_inactive=False)
    if not employees:
        raise InvalidPayrollDataError(
            "selskapet har ingen aktive ansatte. Registrer minst en ansatt først."
        )

    override_map: dict[int, LineOverrideInput] = {}
    emp_by_id = {emp.id: emp for emp in employees}
    for ov in overrides:
        if ov.employee_id not in emp_by_id:
            raise EmployeeNotFoundError(
                f"finner ikke aktiv ansatt med id {ov.employee_id} i dette selskapet"
            )
        override_map[ov.employee_id] = ov

    period_start = date(year, month, 1)
    period_end = date(year, month, calendar.monthrange(year, month)[1])
    ytd_by_emp, ytd_company_aga_basis = await _ytd_totals_for_year(db, company, year)
    prior_fp_map = (
        await _prior_year_accrued_feriepenger(db, company, year - 1) if is_june_settlement else {}
    )

    zone = settings_row.aga_zone
    rule = settings_row.aga_beregningsregel
    nominal_aga_rate = aga.aga_rate(zone, year=year, beregningsregel=rule)
    otp_rate = settings_row.otp_rate

    warnings: list[str] = []
    if not settings_row.underenhet_orgnr:
        warnings.append(
            "Virksomhetsnummer (underenhet) mangler i lønnsinnstillingene. Det kreves før "
            "a-meldingen kan sendes til Skatteetaten."
        )

    computed_lines: list[ComputedRunLine] = []
    running_zone_1a_basis = ytd_company_aga_basis

    for emp in employees:
        employment = _active_employment_for_period(emp.employments, period_start, period_end)
        line_ov = override_map.get(emp.id)
        if employment is None and line_ov is None:
            continue

        base = (
            quantize_money(line_ov.base_salary)
            if (line_ov is not None and line_ov.base_salary is not None)
            else (employment.monthly_salary if employment is not None else ZERO)
        )
        bonus = quantize_money(line_ov.bonus) if line_ov is not None else ZERO
        other_taxable = quantize_money(line_ov.other_taxable) if line_ov is not None else ZERO
        vacation_deduction = (
            quantize_money(line_ov.vacation_deduction) if line_ov is not None else ZERO
        )

        if base < ZERO or bonus < ZERO or other_taxable < ZERO or vacation_deduction < ZERO:
            raise InvalidPayrollDataError(f"beløp for {emp.full_name} kan ikke være negative")

        prior_fp, prior_aga_fp = prior_fp_map.get(emp.id, (ZERO, ZERO))
        if line_ov is not None and line_ov.holiday_pay_payout is not None:
            if line_ov.holiday_pay_payout < ZERO:
                raise InvalidPayrollDataError(
                    f"feriepengeutbetaling for {emp.full_name} kan ikke være negativ"
                )
            holiday_pay_payout = quantize_money(line_ov.holiday_pay_payout)
        elif is_june_settlement:
            holiday_pay_payout = prior_fp
        else:
            holiday_pay_payout = ZERO

        if (
            base == ZERO
            and bonus == ZERO
            and other_taxable == ZERO
            and holiday_pay_payout == ZERO
            and vacation_deduction == ZERO
        ):
            continue

        gross_salary = base + bonus + other_taxable - vacation_deduction

        card_type = SkattekortType(emp.skattekort_type)
        if card_type is SkattekortType.MANGLER:
            warnings.append(
                f"{emp.full_name} mangler registrert skattekort: det trekkes 50 % skatt "
                "(skattebetalingsloven § 5-5)."
            )

        emp_ytd = ytd_by_emp.get(emp.id, {})
        frikort_used_so_far = emp.skattekort_frikort_brukt + emp_ytd.get("gross", ZERO)
        card_input = TaxCardInput(
            skattekort_type=card_type,
            tabellnummer=emp.skattekort_tabell,
            prosent=emp.skattekort_prosent,
            frikort_belop=emp.skattekort_frikort_belop,
            frikort_brukt=frikort_used_so_far,
        )
        withholding = skattetrekk.compute_withholding(
            regular_gross=max(ZERO, base - vacation_deduction),
            extra_taxable=bonus + other_taxable,
            holiday_pay_payout=holiday_pay_payout,
            card=card_input,
            year=year,
            halv_skatt=halv_skatt,
        )
        forskuddstrekk = withholding.amount
        net_pay = gross_salary + holiday_pay_payout - forskuddstrekk

        # Feriepenger accrual: earned on taxable wages (never on prior-year holiday pay payout).
        emp_base_fp_rate = emp.feriepenger_rate or settings_row.default_feriepenger_rate
        fp_rate = feriepenger.effective_feriepenger_rate(
            emp_base_fp_rate, birth_date=emp.birth_date, year=year
        )
        fp_basis = max(ZERO, gross_salary)
        fp_calc = feriepenger.compute_feriepenger_accrual(
            fp_basis,
            rate=fp_rate,
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", ZERO),
            year=year,
        )

        # OTP: calculated on positive gross salary (excl. prior-year holiday pay payout).
        otp_basis = max(ZERO, gross_salary)
        otp_amount = quantize_money(otp_basis * otp_rate)

        # AGA: payable on gross salary + holiday pay payout + employer OTP.
        aga_basis = gross_salary + holiday_pay_payout + otp_amount
        aga_calc = aga.compute_aga(
            aga_basis,
            zone=zone,
            year=year,
            beregningsregel=rule,
            ytd_zone_1a_basis=running_zone_1a_basis,
        )
        running_zone_1a_basis += max(ZERO, aga_basis)

        # Accrued AGA on newly accrued feriepenger (2780 / 5401).
        aga_fp_accrued = quantize_money(fp_calc.total_accrued * nominal_aga_rate)

        # In June settlement, determine accrued AGA released from 2780.
        if is_june_settlement and holiday_pay_payout > ZERO:
            if prior_fp > ZERO and holiday_pay_payout == prior_fp and prior_aga_fp > ZERO:
                prior_aga_released = prior_aga_fp
            else:
                prior_aga_released = quantize_money(holiday_pay_payout * nominal_aga_rate)
        else:
            prior_aga_released = ZERO

        computed_lines.append(
            ComputedRunLine(
                employee_id=emp.id,
                employment_id=employment.id if employment is not None else None,
                employee_name=emp.full_name,
                fnr_masked=emp.fnr_masked,
                skattekort_type=emp.skattekort_type,
                skattekort_tabell=emp.skattekort_tabell,
                skattekort_prosent=emp.skattekort_prosent,
                base_salary=base,
                bonus=bonus,
                other_taxable=other_taxable,
                vacation_deduction=vacation_deduction,
                holiday_pay_payout=holiday_pay_payout,
                gross_salary=gross_salary,
                forskuddstrekk=forskuddstrekk,
                net_pay=net_pay,
                feriepenger_basis=fp_calc.basis,
                feriepenger_rate=fp_calc.rate,
                feriepenger_accrued=fp_calc.total_accrued,
                aga_basis=aga_basis,
                aga_amount=aga_calc.amount,
                aga_feriepenger_accrued=aga_fp_accrued,
                otp_basis=otp_basis,
                otp_amount=otp_amount,
                prior_year_accrued_aga_released=prior_aga_released,
            )
        )

    if not computed_lines:
        raise InvalidPayrollDataError(
            "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden"
        )

    period_str = f"{year:04d}-{month:02d}"
    voucher_lines = _build_voucher_plan(
        period=period_str, lines=computed_lines, is_june_settlement=is_june_settlement
    )

    return PayrollPreview(
        year=year,
        month=month,
        period=period_str,
        payday=chosen_payday,
        is_june_settlement=is_june_settlement,
        halv_skatt=halv_skatt,
        aga_zone=zone,
        aga_beregningsregel=rule,
        aga_rate=nominal_aga_rate,
        otp_rate=otp_rate,
        forskuddstrekk_due_date=aga.forskuddstrekk_due_date(chosen_payday),
        aga_due_date=aga.bimonthly_aga_due_date(year, month),
        total_gross=sum((ln.gross_salary for ln in computed_lines), ZERO),
        total_holiday_pay_payout=sum((ln.holiday_pay_payout for ln in computed_lines), ZERO),
        total_vacation_deduction=sum((ln.vacation_deduction for ln in computed_lines), ZERO),
        total_forskuddstrekk=sum((ln.forskuddstrekk for ln in computed_lines), ZERO),
        total_net=sum((ln.net_pay for ln in computed_lines), ZERO),
        total_aga=sum((ln.aga_amount for ln in computed_lines), ZERO),
        total_feriepenger_accrued=sum((ln.feriepenger_accrued for ln in computed_lines), ZERO),
        total_aga_feriepenger_accrued=sum(
            (ln.aga_feriepenger_accrued for ln in computed_lines), ZERO
        ),
        total_otp=sum((ln.otp_amount for ln in computed_lines), ZERO),
        lines=computed_lines,
        voucher_lines=voucher_lines,
        warnings=warnings,
    )


async def create_payroll_run_draft(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    year: int,
    month: int,
    payday: date | None = None,
    is_june_settlement: bool = False,
    halv_skatt: bool = False,
    overrides: Sequence[LineOverrideInput] = (),
) -> PayrollRun:
    """Create a mutable ``utkast`` payroll run from :func:`preview_payroll_run`."""
    preview = await preview_payroll_run(
        db,
        company=company,
        year=year,
        month=month,
        payday=payday,
        is_june_settlement=is_june_settlement,
        halv_skatt=halv_skatt,
        overrides=overrides,
    )
    run = PayrollRun(
        company_id=company.id,
        year=preview.year,
        month=preview.month,
        period=preview.period,
        payday=preview.payday,
        status=PayrollRunStatus.UTKAST.value,
        is_june_settlement=preview.is_june_settlement,
        halv_skatt=preview.halv_skatt,
        aga_zone=preview.aga_zone,
        aga_beregningsregel=preview.aga_beregningsregel,
        aga_rate=preview.aga_rate,
        otp_rate=preview.otp_rate,
        total_gross=preview.total_gross,
        total_holiday_pay_payout=preview.total_holiday_pay_payout,
        total_vacation_deduction=preview.total_vacation_deduction,
        total_forskuddstrekk=preview.total_forskuddstrekk,
        total_net=preview.total_net,
        total_aga=preview.total_aga,
        total_feriepenger_accrued=preview.total_feriepenger_accrued,
        total_aga_feriepenger_accrued=preview.total_aga_feriepenger_accrued,
        total_otp=preview.total_otp,
        created_at=utc_now(),
        created_by_user_id=user_id,
    )
    run.lines = [
        PayrollRunLine(
            company_id=company.id,
            employee_id=ln.employee_id,
            employment_id=ln.employment_id,
            employee_name=ln.employee_name,
            skattekort_type=ln.skattekort_type,
            skattekort_tabell=ln.skattekort_tabell,
            skattekort_prosent=ln.skattekort_prosent,
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            holiday_pay_payout=ln.holiday_pay_payout,
            gross_salary=ln.gross_salary,
            forskuddstrekk=ln.forskuddstrekk,
            net_pay=ln.net_pay,
            feriepenger_basis=ln.feriepenger_basis,
            feriepenger_rate=ln.feriepenger_rate,
            feriepenger_accrued=ln.feriepenger_accrued,
            aga_basis=ln.aga_basis,
            aga_amount=ln.aga_amount,
            aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
            otp_basis=ln.otp_basis,
            otp_amount=ln.otp_amount,
        )
        for ln in preview.lines
    ]
    db.add(run)
    await db.flush()
    return await get_payroll_run(db, company, run.id)


async def list_payroll_runs(
    db: AsyncSession, company: Company, *, year: int | None = None
) -> list[PayrollRun]:
    query = (
        select(PayrollRun)
        .options(selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee))
        .where(PayrollRun.company_id == company.id)
        .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
    )
    if year is not None:
        query = query.where(PayrollRun.year == year)
    return list(await db.scalars(query))


async def get_payroll_run(db: AsyncSession, company: Company, payroll_run_id: int) -> PayrollRun:
    row = await db.scalar(
        select(PayrollRun)
        .options(
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employment),
        )
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
    )
    if row is None:
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    return row


async def delete_payroll_run_draft(
    db: AsyncSession, *, company: Company, payroll_run_id: int
) -> None:
    """Delete an unposted ``utkast`` payroll run. Posted runs are immutable."""
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError(
            "en bokført eller reversert lønnskjøring kan ikke slettes. Bruk reversering for "
            "bokførte lønnskjøringer."
        )
    await db.delete(run)
    await db.flush()


async def _ensure_payroll_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == PAYROLL_JOURNAL_ID
        )
    )
    if journal is not None:
        return journal
    journal = Journal(
        company_id=company.id,
        journal_id=PAYROLL_JOURNAL_ID,
        description=PAYROLL_JOURNAL_DESCRIPTION,
        journal_type=PAYROLL_JOURNAL_TYPE,
    )
    db.add(journal)
    await db.flush()
    return journal


async def _ensure_payroll_accounts(
    db: AsyncSession, company: Company, numbers: set[str]
) -> dict[str, Account]:
    accounts: dict[str, Account] = {}
    for number in sorted(numbers):
        account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
        accounts[number] = account
    return accounts


def _company_address(company: Company) -> str | None:
    parts = [p.strip() for p in (company.address_line, company.postal_code, company.city) if p]
    return ", ".join(parts) if parts else None


async def post_payroll_run(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    payroll_run_id: int,
    user_id: int | None,
) -> PayrollRun:
    """Post a draft payroll run as one immutable ``LONN`` voucher and archive payslip PDFs."""
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError("lønnskjøringen er allerede bokført eller reversert")
    if not run.lines:
        raise InvalidPayrollDataError("lønnskjøringen har ingen linjer å bokføre")

    # Enforce open financial year AND monthly period locks on payday!
    financial_year = await ledger_service.ensure_financial_year(
        db, company, run.payday.year, on=run.payday
    )
    journal = await _ensure_payroll_journal(db, company)

    # Reconstruct voucher lines directly from the persisted run lines so what was
    # reviewed in the draft is byte-for-byte what hits the general ledger.
    prior_fp_map = (
        await _prior_year_accrued_feriepenger(db, company, run.year - 1)
        if run.is_june_settlement
        else {}
    )
    computed_for_voucher: list[ComputedRunLine] = []
    for ln in run.lines:
        prior_fp, prior_aga_fp = prior_fp_map.get(ln.employee_id, (ZERO, ZERO))
        if run.is_june_settlement and ln.holiday_pay_payout > ZERO:
            if prior_fp > ZERO and ln.holiday_pay_payout == prior_fp and prior_aga_fp > ZERO:
                prior_aga_rel = prior_aga_fp
            else:
                prior_aga_rel = quantize_money(ln.holiday_pay_payout * run.aga_rate)
        else:
            prior_aga_rel = ZERO
        computed_for_voucher.append(
            ComputedRunLine(
                employee_id=ln.employee_id,
                employment_id=ln.employment_id,
                employee_name=ln.employee_name,
                fnr_masked=ln.employee.fnr_masked if ln.employee else "****** *****",
                skattekort_type=ln.skattekort_type,
                skattekort_tabell=ln.skattekort_tabell,
                skattekort_prosent=ln.skattekort_prosent,
                base_salary=ln.base_salary,
                bonus=ln.bonus,
                other_taxable=ln.other_taxable,
                vacation_deduction=ln.vacation_deduction,
                holiday_pay_payout=ln.holiday_pay_payout,
                gross_salary=ln.gross_salary,
                forskuddstrekk=ln.forskuddstrekk,
                net_pay=ln.net_pay,
                feriepenger_basis=ln.feriepenger_basis,
                feriepenger_rate=ln.feriepenger_rate,
                feriepenger_accrued=ln.feriepenger_accrued,
                aga_basis=ln.aga_basis,
                aga_amount=ln.aga_amount,
                aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
                otp_basis=ln.otp_basis,
                otp_amount=ln.otp_amount,
                prior_year_accrued_aga_released=prior_aga_rel,
            )
        )

    plan = _build_voucher_plan(
        period=run.period,
        lines=computed_for_voucher,
        is_june_settlement=run.is_june_settlement,
    )
    accounts = await _ensure_payroll_accounts(db, company, {item.account_number for item in plan})

    tx_number = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    now = utc_now()
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=tx_number,
        financial_year=financial_year.year,
        period=run.payday.month,
        transaction_date=run.payday,
        gl_posting_date=run.payday,
        description=f"Lønnskjøring {run.period}",
        voucher_type=PAYROLL_VOUCHER_TYPE,
        source_document_id=f"LONN-{run.period}-{run.id}",
        created_by_user_id=user_id,
    )
    voucher.lines = [
        TransactionLine(
            record_id=str(idx),
            account=accounts[item.account_number],
            description=item.description,
            debit=item.debit,
            credit=item.credit,
        )
        for idx, item in enumerate(plan, start=1)
    ]
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()

    run.status = PayrollRunStatus.BOKFORT.value
    run.transaction_pk = voucher.id
    run.posted_at = now
    run.posted_by_user_id = user_id
    await db.flush()

    # Generate and archive payslip PDFs per employee (including YTD figures including this run).
    ytd_after, _ = await _ytd_totals_for_year(db, company, run.year)
    address = _company_address(company)
    for ln in run.lines:
        emp_ytd = ytd_after.get(ln.employee_id, {})
        pdf_bytes = payslip_pdf.render_payslip_pdf(
            payslip_pdf.PayslipData(
                company_name=company.name,
                company_orgnr=company.orgnr,
                company_address=address,
                employee_name=ln.employee_name,
                employee_number=ln.employee.employee_number if ln.employee else None,
                employee_bank_account=ln.employee.bank_account if ln.employee else None,
                fte_percent=ln.employment.fte_percent if ln.employment else None,
                period=run.period,
                payday=run.payday,
                voucher_number=voucher.transaction_id,
                is_june_settlement=run.is_june_settlement,
                halv_skatt=run.halv_skatt,
                skattekort_type=ln.skattekort_type,
                skattekort_tabell=ln.skattekort_tabell,
                skattekort_prosent=ln.skattekort_prosent,
                base_salary=ln.base_salary,
                bonus=ln.bonus,
                other_taxable=ln.other_taxable,
                vacation_deduction=ln.vacation_deduction,
                holiday_pay_payout=ln.holiday_pay_payout,
                gross_salary=ln.gross_salary,
                forskuddstrekk=ln.forskuddstrekk,
                net_pay=ln.net_pay,
                feriepenger_basis=ln.feriepenger_basis,
                feriepenger_rate=ln.feriepenger_rate,
                feriepenger_accrued=ln.feriepenger_accrued,
                otp_amount=ln.otp_amount,
                ytd_gross=emp_ytd.get("gross", ln.gross_salary),
                ytd_forskuddstrekk=emp_ytd.get("forskuddstrekk", ln.forskuddstrekk),
                ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", ln.feriepenger_basis),
                ytd_feriepenger_accrued=emp_ytd.get("feriepenger_accrued", ln.feriepenger_accrued),
            )
        )
        key = await storage.save(
            content=pdf_bytes,
            filename=f"lonnsslipp-{run.period}-{ln.employee_id}.pdf",
            content_type=PDF_CONTENT_TYPE,
        )
        ln.payslip_storage_key = key
        ln.payslip_sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    await db.flush()
    return await get_payroll_run(db, company, run.id)


async def reverse_payroll_run(
    db: AsyncSession,
    *,
    company: Company,
    payroll_run_id: int,
    reason: str,
    user_id: int | None,
) -> PayrollRun:
    """Reverse a posted payroll run via ``posting.build_reversal`` with a written reason."""
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 5:
        raise InvalidPayrollDataError(
            "reversering av en bokført lønnskjøring krever en skriftlig begrunnelse (minst 5 tegn)"
        )
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.BOKFORT.value or run.transaction_pk is None:
        raise PayrollRunStateError(
            "bare en bokført lønnskjøring som ikke er reversert kan reverseres"
        )

    original = await ledger_service.get_voucher(db, company=company, voucher_pk=run.transaction_pk)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    now = utc_now()
    tx_number = await ledger_service._next_voucher_number(
        db, original.journal_id, financial_year.year
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=tx_number,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av lønnskjøring {run.period} ({original.transaction_id})",
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = user_id
    posting.post(reversal, now=now)
    db.add(reversal)
    await db.flush()

    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=reversal.id,
            text=cleaned_reason[:4000],
        )
    )
    run.status = PayrollRunStatus.REVERSERT.value
    run.reversal_transaction_pk = reversal.id
    run.reversal_reason = cleaned_reason[:1000]
    run.reversed_at = now
    run.reversed_by_user_id = user_id
    await db.flush()
    return await get_payroll_run(db, company, run.id)


async def get_payslip_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    payroll_run_id: int,
    payroll_line_id: int,
) -> tuple[bytes, str]:
    """Return ``(pdf_bytes, filename)`` for one employee's payslip in a posted run."""
    run = await get_payroll_run(db, company, payroll_run_id)
    line = next((ln for ln in run.lines if ln.id == payroll_line_id), None)
    if line is None:
        raise PayslipNotFoundError("finner ikke lønnsslippen")
    if run.status == PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError("lønnsslippen genereres når lønnskjøringen er bokført")

    filename = f"lonnsslipp-{run.period}-{line.employee_id}.pdf"
    if line.payslip_storage_key:
        try:
            return await storage.load(line.payslip_storage_key), filename
        except ObjectNotFoundError:
            logger.warning(
                "Missing archived payslip PDF for company %s line %s; regenerating",
                company.id,
                line.id,
            )

    # Fallback: regenerate deterministically without ever printing fnr.
    ytd_map, _ = await _ytd_totals_for_year(db, company, run.year)
    emp_ytd = ytd_map.get(line.employee_id, {})
    voucher_no: str | None = None
    if run.transaction_pk is not None:
        voucher_no = await db.scalar(
            select(Transaction.transaction_id).where(Transaction.id == run.transaction_pk)
        )
    pdf_bytes = payslip_pdf.render_payslip_pdf(
        payslip_pdf.PayslipData(
            company_name=company.name,
            company_orgnr=company.orgnr,
            company_address=_company_address(company),
            employee_name=line.employee_name,
            employee_number=line.employee.employee_number if line.employee else None,
            employee_bank_account=line.employee.bank_account if line.employee else None,
            fte_percent=line.employment.fte_percent if line.employment else None,
            period=run.period,
            payday=run.payday,
            voucher_number=voucher_no,
            is_june_settlement=run.is_june_settlement,
            halv_skatt=run.halv_skatt,
            skattekort_type=line.skattekort_type,
            skattekort_tabell=line.skattekort_tabell,
            skattekort_prosent=line.skattekort_prosent,
            base_salary=line.base_salary,
            bonus=line.bonus,
            other_taxable=line.other_taxable,
            vacation_deduction=line.vacation_deduction,
            holiday_pay_payout=line.holiday_pay_payout,
            gross_salary=line.gross_salary,
            forskuddstrekk=line.forskuddstrekk,
            net_pay=line.net_pay,
            feriepenger_basis=line.feriepenger_basis,
            feriepenger_rate=line.feriepenger_rate,
            feriepenger_accrued=line.feriepenger_accrued,
            otp_amount=line.otp_amount,
            ytd_gross=emp_ytd.get("gross", line.gross_salary),
            ytd_forskuddstrekk=emp_ytd.get("forskuddstrekk", line.forskuddstrekk),
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", line.feriepenger_basis),
            ytd_feriepenger_accrued=emp_ytd.get("feriepenger_accrued", line.feriepenger_accrued),
        )
    )
    return pdf_bytes, filename
