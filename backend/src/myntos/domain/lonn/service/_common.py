"""Shared constants, validators, dataclasses, and ledger setup helpers for payroll."""

from __future__ import annotations

import calendar
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.holidays import (
    next_norwegian_business_day,
    previous_norwegian_business_day,
)
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.chart import (
    KNOWN_ACCOUNTS,
    PAYROLL_JOURNAL_DESCRIPTION,
    PAYROLL_JOURNAL_ID,
    PAYROLL_JOURNAL_TYPE,
)
from myntos.domain.ledger.errors import InactiveAccountError, InvalidBankAccountError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT, check_payroll_decimal
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import (
    BenefitKind,
    DeductionKind,
    Employment,
    EmploymentType,
    PayCodeCategory,
    PayrollVariableKind,
)

logger = logging.getLogger("myntos.domain.lonn.service")

_OCCUPATION_RE = re.compile(r"^[0-9]{7}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_GL_ACCOUNT_RE = re.compile(r"^[1-8][0-9]{3}$")
_PAY_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
_VALID_EMPLOYMENT_TYPES = {e.value for e in EmploymentType}
_VALID_SALARY_TYPES = frozenset({"fastloenn", "timeloenn", "provisjon"})
_VALID_VARIABLE_KINDS = {k.value for k in PayrollVariableKind}
_VALID_BENEFIT_KINDS = {k.value for k in BenefitKind}
_VALID_DEDUCTION_KINDS = {k.value for k in DeductionKind}
_VALID_PAY_CODE_CATEGORIES = {c.value for c in PayCodeCategory}
_NON_OTP_VARIABLE_KINDS = frozenset(
    {
        PayrollVariableKind.STYREHONORAR.value,
        PayrollVariableKind.FRILANSER.value,
        PayrollVariableKind.KAAR.value,
    }
)
_VARIABLE_DEFAULT_LABELS: dict[str, str] = {
    PayrollVariableKind.TIMELONN.value: "Timelønn",
    PayrollVariableKind.OVERTID.value: "Overtid",
    PayrollVariableKind.BONUS.value: "Bonus",
    PayrollVariableKind.PROVISJON.value: "Provisjon",
    PayrollVariableKind.TILLEGG.value: "Tillegg",
    PayrollVariableKind.TREKK.value: "Trekk",
    PayrollVariableKind.STYREHONORAR.value: "Styrehonorar",
    PayrollVariableKind.FRILANSER.value: "Frilanshonorar",
    PayrollVariableKind.KAAR.value: "Kår / føderåd",
}
_VARIABLE_KIND_DEFAULTS: dict[str, tuple[str | None, bool, bool, bool, str | None]] = {
    # kind -> (gl_account, fp_eligible, aga_liable, taxable, amelding_beskrivelse)
    PayrollVariableKind.STYREHONORAR.value: (
        "5330",
        False,
        True,
        True,
        "styrehonorarOgGodtgjoerelseIVerv",
    ),
    PayrollVariableKind.FRILANSER.value: (
        "5300",
        False,
        True,
        True,
        "honorarAkkordProsentEllerProvisjonsloenn",
    ),
    PayrollVariableKind.KAAR.value: ("5300", False, False, True, "annet"),
}
_EXTRA_PAYROLL_ACCOUNTS: dict[str, tuple[str, AccountType]] = {
    "5200": ("Fri bil", AccountType.KOSTNAD),
    "5210": ("Fri telefon / EKOM", AccountType.KOSTNAD),
    "5220": ("Fri forsikring / annen naturalytelse", AccountType.KOSTNAD),
    "5230": ("Fri bolig / losji", AccountType.KOSTNAD),
    "5280": ("Annen fordel i arbeidsforhold", AccountType.KOSTNAD),
    "5290": ("Motkonto for gruppe 52 (naturalytelser)", AccountType.KOSTNAD),
    "2610": ("Påleggstrekk / utleggstrekk", AccountType.GJELD),
    "2620": ("Utleggs- og bidragstrekk", AccountType.GJELD),
    "2630": ("Fagforeningstrekk", AccountType.GJELD),
    "2690": ("Andre trekk i lønn", AccountType.GJELD),
    "5090": ("Annen lønn og godtgjørelse", AccountType.KOSTNAD),
    "5300": ("Annen oppgavepliktig godtgjørelse", AccountType.KOSTNAD),
    "5330": ("Godtgjørelse til styre- og bedriftsforsamlingsmedlemmer", AccountType.KOSTNAD),
    "5990": ("Annen personalkostnad", AccountType.KOSTNAD),
}
_NO_VAT_CODE = "0"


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


def _validate_occupation_code(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if not _OCCUPATION_RE.match(cleaned):
        raise InvalidPayrollDataError(
            "yrkeskode (STYRK-98) må være 7 siffer (for eksempel 1310101 for daglig leder med "
            "færre enn 10 ansatte)"
        )
    return cleaned


def _validate_standing_extra_tax_amount(raw: Decimal | None) -> Decimal | None:
    """Validate standing monthly voluntary extra tax in NOK (>= 0; 0 or None means none)."""
    if raw is None:
        return None
    raw = check_payroll_decimal(
        raw,
        error_message="oppgi et gyldig ekstra skattetrekk i kroner (0 eller høyere)",
        max_abs=MAX_PAYROLL_AMOUNT,
    )
    if raw < ZERO:
        raise InvalidPayrollDataError("frivillig ekstra skattetrekk (beløp) kan ikke være negativt")
    quantized = quantize_money(raw)
    if quantized == ZERO:
        return None
    return quantized


def _validate_standing_extra_tax_min_percent(raw: Decimal | None) -> Decimal | None:
    """Validate standing voluntary minimum tax rate in percent (> 0 and <= 100, or None)."""
    if raw is None:
        return None
    raw = check_payroll_decimal(
        raw,
        error_message="minimum skatteprosent må være større enn 0 og høyst 100 %",
        max_abs=Decimal("100"),
    )
    if raw <= ZERO or raw > Decimal("100"):
        raise InvalidPayrollDataError("minimum skatteprosent må være større enn 0 og høyst 100 %")
    quantized = raw.quantize(Decimal("0.01"))
    if quantized <= ZERO or quantized > Decimal("100"):
        raise InvalidPayrollDataError("minimum skatteprosent må være større enn 0 og høyst 100 %")
    return quantized


def _validate_override_extra_tax_amount(raw: Decimal | None) -> Decimal | None:
    """Validate per-run override extra withholding in NOK (None=inherit, 0=disable, >0=set)."""
    if raw is None:
        return None
    raw = check_payroll_decimal(
        raw,
        error_message="oppgi et gyldig ekstra skattetrekk i kroner (0 eller høyere)",
        max_abs=MAX_PAYROLL_AMOUNT,
    )
    if raw < ZERO:
        raise InvalidPayrollDataError("frivillig ekstra skattetrekk (beløp) kan ikke være negativt")
    return quantize_money(raw)


def _validate_override_extra_tax_min_percent(raw: Decimal | None) -> Decimal | None:
    """Validate per-run override minimum tax rate (None=inherit, 0=disable, >0..100=set)."""
    if raw is None:
        return None
    raw = check_payroll_decimal(
        raw,
        error_message="minimum skatteprosent må være mellom 0 og 100 %",
        max_abs=Decimal("100"),
    )
    if raw < ZERO or raw > Decimal("100"):
        raise InvalidPayrollDataError("minimum skatteprosent må være mellom 0 og 100 %")
    return raw.quantize(Decimal("0.01"))


def _validate_override_target_forskuddstrekk(raw: Decimal | None) -> Decimal | None:
    """Validate per-run target total withholding tax in NOK (None=automatic, >=0=set)."""
    if raw is None:
        return None
    raw = check_payroll_decimal(
        raw,
        error_message="oppgi et gyldig skattetrekk i kroner (0 eller høyere)",
        max_abs=MAX_PAYROLL_AMOUNT,
    )
    if raw < ZERO:
        raise InvalidPayrollDataError("skattetrekk denne måneden kan ikke være negativt")
    return quantize_money(raw)


def _validate_gl_account_code(raw: str) -> str:
    cleaned = raw.strip()
    if not _GL_ACCOUNT_RE.match(cleaned):
        raise InvalidPayrollDataError(
            "regnskapskonto må være en 4-sifret NS 4102-konto (1000-8999)"
        )
    return cleaned


@dataclass(frozen=True)
class LineOverrideInput:
    """Optional per-employee adjustments when creating/previewing a payroll run.

    ``extra_tax_amount`` and ``extra_tax_min_percent`` follow a three-state
    override contract: ``None`` inherits the employee's standing setting,
    ``Decimal("0.00")`` explicitly disables voluntary extra withholding for this
    run, and ``> 0`` overrides it for this run only (including on ``halv_skatt``
    runs).
    """

    employee_id: int
    base_salary: Decimal | None = None
    bonus: Decimal = ZERO
    other_taxable: Decimal = ZERO
    vacation_deduction: Decimal = ZERO
    holiday_pay_payout: Decimal | None = None
    holiday_pay_earning_year: str | int | None = None
    holiday_pay_prior_year_part: Decimal | None = None
    holiday_pay_same_year_part: Decimal | None = None
    extra_tax_amount: Decimal | None = None
    extra_tax_min_percent: Decimal | None = None
    target_forskuddstrekk: Decimal | None = None


@dataclass(frozen=True)
class DraftLineOverridePatch:
    """Partial per-employee adjustment when editing an existing draft payroll run."""

    employee_id: int
    base_salary: Decimal | None = None
    bonus: Decimal | None = None
    other_taxable: Decimal | None = None
    vacation_deduction: Decimal | None = None
    holiday_pay_payout: Decimal | None = None
    holiday_pay_earning_year: str | int | None = None
    holiday_pay_prior_year_part: Decimal | None = None
    holiday_pay_same_year_part: Decimal | None = None
    extra_tax_amount: Decimal | None = None
    extra_tax_min_percent: Decimal | None = None
    clear_extra_tax_amount_override: bool = False
    clear_extra_tax_min_percent_override: bool = False
    target_forskuddstrekk: Decimal | None = None
    clear_target_forskuddstrekk_override: bool = False


@dataclass(frozen=True)
class VariableLineInput:
    """Hourly, overtime, bonus, commission, honorarium, supplement, or deduction line."""

    employee_id: int
    # timelonn | overtid | bonus | provisjon | tillegg | trekk | styrehonorar | frilanser | kaar
    kind: str
    description: str = ""
    hours: Decimal | None = None
    rate: Decimal | None = None
    amount: Decimal | None = None
    feriepenger_eligible: bool | None = None
    is_net_deduction: bool = False
    pay_code_id: int | None = None
    gl_account: str | None = None
    aga_liable: bool | None = None
    taxable: bool | None = None
    amelding_beskrivelse: str | None = None


@dataclass(frozen=True)
class ComputedVariableLine:
    employee_id: int
    kind: str
    description: str
    hours: Decimal | None
    rate: Decimal | None
    amount: Decimal
    feriepenger_eligible: bool
    is_net_deduction: bool
    pay_code_id: int | None = None
    gl_account: str | None = None
    aga_liable: bool = True
    taxable: bool = True
    amelding_beskrivelse: str | None = None


@dataclass(frozen=True)
class ComputedBenefitLine:
    benefit_id: int | None
    employee_id: int
    benefit_kind: str
    description: str
    gl_account: str
    taxable_value: Decimal


@dataclass(frozen=True)
class ComputedDeductionLine:
    deduction_id: int | None
    employee_id: int
    deduction_kind: str
    creditor_name: str
    gl_account: str
    amount: Decimal


@dataclass(frozen=True)
class ReadyTravelClaim:
    id: int
    claim_number: int
    claim_type: str
    status: str
    employee_id: int | None
    matched_employee_id: int | None
    matched_employee_name: str | None
    claimant_name: str
    title: str
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    km_total: Decimal
    taxable_km_excess: Decimal
    taxable_diett_excess: Decimal
    is_booked: bool


@dataclass(frozen=True)
class LinkedTravelClaimInfo:
    id: int
    claim_number: int
    claim_type: str
    status: str
    employee_id: int | None
    claimant_name: str
    title: str
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    is_booked: bool


@dataclass(frozen=True)
class PlannedVoucherLine:
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal
    tax_code: str | None = None
    tax_rate: Decimal | None = None
    tax_basis: Decimal | None = None
    tax_amount: Decimal | None = None
    project_id: int | None = None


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
    taxable_holiday_pay: Decimal = ZERO
    holiday_pay_prior_year_part: Decimal | None = None
    holiday_pay_same_year_part: Decimal | None = None
    requires_holiday_pay_year_choice: bool = False
    extra_forskuddstrekk: Decimal = ZERO
    extra_tax_override_amount: Decimal | None = None
    extra_tax_override_min_percent: Decimal | None = None
    target_forskuddstrekk_override: Decimal | None = None
    travel_tax_free: Decimal = ZERO
    travel_taxable: Decimal = ZERO
    net_deduction: Decimal = ZERO
    taxable_benefits: Decimal = ZERO
    garnishment_deduction: Decimal = ZERO
    variable_lines: tuple[ComputedVariableLine, ...] = ()
    benefit_lines: tuple[ComputedBenefitLine, ...] = ()
    deduction_lines: tuple[ComputedDeductionLine, ...] = ()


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
    total_travel_tax_free: Decimal
    total_travel_taxable: Decimal
    total_net_deduction: Decimal
    lines: list[ComputedRunLine]
    voucher_lines: list[PlannedVoucherLine]
    travel_claims: list[LinkedTravelClaimInfo]
    warnings: list[str]
    total_taxable_benefits: Decimal = ZERO
    total_garnishment_deduction: Decimal = ZERO
    holiday_pay_year_required: bool = False


def _default_payday(year: int, month: int, preferred_day: int) -> date:
    """Return the suggested payday for ``(year, month)`` on a Norwegian bank day.

    When the preferred day (clamped to the month's length) falls on a Saturday,
    Sunday, or Norwegian public holiday, moves back to the last preceding
    Norwegian bank day. If stepping backward would leave ``(year, month)`` (for
    instance preferred day 1 on 1 January or 1 May), uses the first Norwegian
    bank day inside the month instead so the payday stays within the period.
    """
    last_day = calendar.monthrange(year, month)[1]
    raw = date(year, month, min(preferred_day, last_day))
    candidate = previous_norwegian_business_day(raw)
    if candidate.year != year or candidate.month != month:
        return next_norwegian_business_day(raw)
    return candidate


def _active_employments_for_period(
    employments: Sequence[Employment], period_start: date, period_end: date
) -> list[Employment]:
    """Return ALL employments active during ``[period_start, period_end]``.

    Ordered with primary employments first, then by ``(start_date, id)`` so
    ``active[0]`` provides a deterministic representative primary employment
    while payroll base-salary calculation sums every active employment (for
    example a mid-month salary change or two concurrent positions).
    """
    active = [
        e
        for e in employments
        if e.start_date <= period_end and (e.end_date is None or e.end_date >= period_start)
    ]
    active.sort(key=lambda e: (not e.is_primary, e.start_date, e.id or 0))
    return active


def _active_employment_for_period(
    employments: Sequence[Employment], period_start: date, period_end: date
) -> Employment | None:
    active = _active_employments_for_period(employments, period_start, period_end)
    return active[0] if active else None


async def ensure_payroll_journal(db: AsyncSession, company: Company) -> Journal:
    """Return (or create) the company's ``LONN`` payroll journal."""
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
    try:
        async with db.begin_nested():
            db.add(journal)
            await db.flush()
        return journal
    except IntegrityError:
        existing = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == PAYROLL_JOURNAL_ID
            )
        )
        if existing is not None:
            return existing
        raise


_ensure_payroll_journal = ensure_payroll_journal


async def _ensure_payroll_accounts(
    db: AsyncSession, company: Company, numbers: set[str]
) -> dict[str, Account]:
    existing = list(
        await db.scalars(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number.in_(sorted(numbers)),
            )
        )
    )
    accounts: dict[str, Account] = {acc.account_number: acc for acc in existing}
    for number in sorted(numbers):
        if number in accounts:
            continue
        if number in KNOWN_ACCOUNTS:
            accounts[number] = await kontoplan.ensure_seeded_account(
                db, company=company, number=number
            )
        elif number in _EXTRA_PAYROLL_ACCOUNTS:
            desc, acc_type = _EXTRA_PAYROLL_ACCOUNTS[number]
            accounts[number] = await kontoplan.create_account(
                db,
                company=company,
                number=number,
                description=desc,
                account_type=acc_type,
            )
        else:
            raise InvalidPayrollDataError(f"kontoplanen mangler konto {number}")
    for number in sorted(numbers):
        if not accounts[number].is_active:
            raise InactiveAccountError(
                f"konto {number} er deaktivert. Aktiver den i kontoplanen før bokføring"
            )
    return accounts


def company_address_line(company: Company) -> str | None:
    parts = [p.strip() for p in (company.address_line, company.postal_code, company.city) if p]
    return ", ".join(parts) if parts else None


async def _allocate_planned_line_project(
    db: AsyncSession,
    *,
    company: Company,
    tx_line: TransactionLine,
    project_id: int | None,
    project_dim_cache: dict[int, list[int]],
) -> None:
    """Attach the unified SAF-T ``PROSJEKT`` dimension for ``project_id`` onto ``tx_line``."""
    if project_id is None:
        return
    if project_id not in project_dim_cache:
        from myntos.domain.timer import project_dimension

        _, dim_ids = await project_dimension.resolve_project_dimension_ids(
            db,
            company=company,
            project_id=project_id,
            require_active=False,
        )
        project_dim_cache[project_id] = dim_ids
    dim_ids = project_dim_cache[project_id]
    if dim_ids:
        resolved_vals = [
            await dimension_service.get_value(db, company=company, value_pk=dim_id)
            for dim_id in dim_ids
        ]
        dimension_service.allocate(tx_line, resolved_vals)


async def _release_payroll_run_timesheets(
    db: AsyncSession,
    *,
    company_id: int,
    payroll_run_id: int,
) -> None:
    """Release transferred timesheet periods and entries in canonical lock order.

    Locks ``TimesheetPeriod`` (id ASC) then ``TimeEntry`` (id ASC) before
    clearing ``payroll_run_id`` so concurrent ``bill_project_hours`` or
    timesheet approvals never AB-BA deadlock on unordered bulk ``UPDATE`` scans.
    """
    from myntos.domain.timer.models import TimeEntry, TimesheetPeriod, TimesheetStatus

    linked_periods = list(
        await db.scalars(
            select(TimesheetPeriod)
            .where(
                TimesheetPeriod.company_id == company_id,
                TimesheetPeriod.payroll_run_id == payroll_run_id,
            )
            .order_by(TimesheetPeriod.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    linked_entries = list(
        await db.scalars(
            select(TimeEntry)
            .where(
                TimeEntry.company_id == company_id,
                TimeEntry.payroll_run_id == payroll_run_id,
            )
            .order_by(TimeEntry.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for entry in linked_entries:
        entry.payroll_run_id = None
    for period in linked_periods:
        period.payroll_run_id = None
        period.status = TimesheetStatus.GODKJENT.value
