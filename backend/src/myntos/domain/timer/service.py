"""Time tracking, projects, and re-invoicing domain service.

Every lookup is strictly scoped to ``company.id`` (docs/company-isolation.md),
all hours and amounts are exact ``Decimal`` values, and billing into a draft
invoice calls :func:`myntos.domain.faktura.service.create_draft` read-only
without duplicating invoice logic or touching posted history.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Literal, cast

from sqlalchemy import CursorResult, Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.domain.bilag.models import Attachment as BilagAttachment
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.identity.models import User
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, DimensionValue, Party, PartyType
from myntos.domain.lonn import service as lonn_service
from myntos.domain.timer.errors import (
    DuplicateProjectCodeError,
    EntryAlreadyInvoicedError,
    ExpenseAlreadyInvoicedError,
    InvalidTimerDataError,
    NothingToInvoiceError,
    ProjectCustomerRequiredError,
    ProjectInactiveError,
    ProjectInUseError,
    ProjectNotFoundError,
    RebillExpenseNotFoundError,
    TimeEntryNotFoundError,
    TimesheetPeriodLockedError,
)
from myntos.domain.timer.models import (
    LOCKED_TIMESHEET_STATUSES,
    VALID_BILLING_TYPES,
    VALID_ENTRY_KINDS,
    ActiveClockIn,
    Project,
    ProjectBillingType,
    ProjectMilestoneInvoice,
    ProjectRebillExpense,
    TimeEntry,
    TimeEntryKind,
    TimesheetPeriod,
)
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_HUNDRED = Decimal("100")
MAX_HOURS_PER_ENTRY = Decimal("24.00")
MAX_MARKUP_PERCENT = Decimal("1000.00")


# Sentinel so PATCH callers can distinguish omitted fields from explicit ``None``.
class _Unset:
    pass


UNSET: Final[_Unset] = _Unset()


@dataclass(frozen=True)
class ProjectSummary:
    """Computed hour, budget, and unbilled amount summary for one project."""

    total_hours: Decimal
    billable_hours: Decimal
    unbilled_hours: Decimal
    billed_hours: Decimal
    unbilled_hours_amount: Decimal
    unbilled_expenses_total: Decimal
    unbilled_amount: Decimal
    budget_hours_remaining: Decimal | None
    unbilled_entry_count: int
    unbilled_expense_count: int


@dataclass(frozen=True)
class ProjectOverview:
    """A project paired with its live derived summary."""

    project: Project
    summary: ProjectSummary


@dataclass(frozen=True)
class BilledDraftSummary:
    """Result returned after billing unbilled hours and outlays to a draft invoice."""

    company_id: int
    document_id: int
    status: str
    buyer_name: str
    project_id: int
    project_code: str
    project_name: str
    billed_entry_count: int
    billed_hours: Decimal
    billed_expense_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    line_count: int
    attached_receipt_count: int = 0


def _quantize_2(value: Decimal, *, field: str) -> Decimal:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        raise InvalidTimerDataError(f"{field} må være et gyldig tall")
    if exponent < -2:
        raise InvalidTimerDataError(f"{field} kan ha høyst to desimaler")
    return value.quantize(_TWO_DECIMALS)


def compute_entry_amount(hours: Decimal, hourly_rate: Decimal) -> Decimal:
    """Exact net NOK amount for one time entry, rounded half-up to øre."""
    return (hours * hourly_rate).quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


def compute_expense_billable_amount(cost_amount: Decimal, markup_percent: Decimal) -> Decimal:
    """Exact net NOK re-invoicing amount for an outlay with percentage markup."""
    factor = (_HUNDRED + markup_percent) / _HUNDRED
    return (cost_amount * factor).quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


def _validate_tax_code(company: Company, tax_code: str | None) -> str:
    cleaned = (
        tax_code.strip()
        if tax_code is not None and tax_code.strip()
        else ("3" if company.vat_registered else "0")
    )
    if cleaned not in SALES_TAX_OPTIONS_BY_CODE:
        raise InvalidTimerDataError(
            f"mva-koden {cleaned!r} kan ikke brukes på salgsfakturaer. Velg en gyldig utgående "
            "mva-kode (for eksempel 3, 31, 33, 5, 6, 52 eller 0)"
        )
    return cleaned


async def _resolve_customer(db: AsyncSession, company: Company, party_id: int) -> Party:
    party = await party_service.get_party(db, company=company, party_pk=party_id)
    if party.party_type is not PartyType.KUNDE:
        raise InvalidTimerDataError(
            f"«{party.name}» er registrert som leverandør. Velg en kunde for prosjektet"
        )
    return party


async def _resolve_dimension_value(
    db: AsyncSession, company: Company, value_id: int
) -> DimensionValue:
    return await dimension_service.get_value(db, company=company, value_pk=value_id)


async def _next_project_code(db: AsyncSession, company: Company) -> str:
    """Generate the next unused ``P-001`` style code within ``company``."""
    existing = set(await db.scalars(select(Project.code).where(Project.company_id == company.id)))
    existing_lower = {code.casefold() for code in existing}
    seq = len(existing) + 1
    while True:
        candidate = f"P-{seq:03d}"
        if candidate.casefold() not in existing_lower:
            return candidate
        seq += 1


async def _check_code_unique(
    db: AsyncSession, company: Company, code: str, *, exclude_id: int | None = None
) -> None:
    existing = await db.scalars(select(Project).where(Project.company_id == company.id))
    for item in existing:
        if exclude_id is not None and item.id == exclude_id:
            continue
        if item.code.casefold() == code.casefold():
            raise DuplicateProjectCodeError(
                f"selskapet har allerede et prosjekt med koden «{item.code}»"
            )


def _project_query() -> Select[tuple[Project]]:
    return select(Project).options(
        selectinload(Project.party),
        selectinload(Project.dimension_value).selectinload(DimensionValue.dimension_type),
        selectinload(Project.parent_project),
    )


def _validate_billing_type(billing_type: str) -> str:
    cleaned = billing_type.strip().lower()
    if cleaned not in VALID_BILLING_TYPES:
        raise InvalidTimerDataError("ugyldig faktureringstype. Velg «timepris» eller «fastpris»")
    return cleaned


def _validate_entry_kind(entry_kind: str) -> str:
    cleaned = entry_kind.strip().lower()
    if cleaned not in VALID_ENTRY_KINDS:
        raise InvalidTimerDataError(
            "ugyldig timetype. Velg normal, overtid_50, overtid_100, kveld_helg eller avspasering"
        )
    return cleaned


def _validate_break_minutes(break_minutes: int) -> int:
    if break_minutes < 0 or break_minutes > 1440:
        raise InvalidTimerDataError("pause i minutter må være mellom 0 og 1440")
    return break_minutes


def _validate_progress_percent(value: Decimal) -> Decimal:
    checked = _quantize_2(value, field="fremdrift (%)")
    if checked < ZERO or checked > _HUNDRED:
        raise InvalidTimerDataError("fremdrift i prosent må være mellom 0 og 100")
    return checked


async def _validate_parent_project(
    db: AsyncSession,
    *,
    company: Company,
    parent_project_id: int,
    self_project_id: int | None = None,
) -> Project:
    if self_project_id is not None and parent_project_id == self_project_id:
        raise InvalidTimerDataError("et prosjekt kan ikke være sitt eget overordnede prosjekt")
    parent = await get_project(db, company=company, project_id=parent_project_id)
    if self_project_id is not None:
        # Walk up the ancestor chain within this company to guarantee an acyclic tree.
        seen: set[int] = {self_project_id}
        cursor: int | None = parent.id
        while cursor is not None:
            if cursor in seen:
                raise InvalidTimerDataError(
                    "valgt overordnet prosjekt ville skapt en sirkulær prosjektstruktur"
                )
            seen.add(cursor)
            cursor = await db.scalar(
                select(Project.parent_project_id).where(
                    Project.id == cursor,
                    Project.company_id == company.id,
                )
            )
    return parent


async def assert_date_not_in_locked_period(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int | None,
    worked_on: date,
    user_id: int | None = None,
) -> None:
    """Refuse edits/inserts/deletes when a date falls in a locked timesheet period."""
    if employee_id is not None:
        locked = await db.scalar(
            select(TimesheetPeriod.id).where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id == employee_id,
                TimesheetPeriod.period_start <= worked_on,
                TimesheetPeriod.period_end >= worked_on,
                TimesheetPeriod.status.in_(LOCKED_TIMESHEET_STATUSES),
            )
        )
        if locked is not None:
            raise TimesheetPeriodLockedError(
                "timelisten for denne perioden er godkjent eller overført til lønn og er låst"
            )
    if user_id is not None:
        locked_user = await db.scalar(
            select(TimesheetPeriod.id).where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id.is_(None),
                TimesheetPeriod.user_id == user_id,
                TimesheetPeriod.period_start <= worked_on,
                TimesheetPeriod.period_end >= worked_on,
                TimesheetPeriod.status.in_(LOCKED_TIMESHEET_STATUSES),
            )
        )
        if locked_user is not None:
            raise TimesheetPeriodLockedError("timelisten for denne perioden er godkjent og er låst")


async def _assert_entry_mutable(db: AsyncSession, *, company: Company, entry: TimeEntry) -> None:
    """Check invoice lock, payroll transfer lock, and approved timesheet period lock."""
    if entry.invoiced_document_id is not None:
        raise EntryAlreadyInvoicedError(
            "timeregistreringen er allerede fakturert og kan ikke endres eller slettes"
        )
    if entry.payroll_run_id is not None:
        raise TimesheetPeriodLockedError(
            "timeregistreringen er allerede overført til lønn og kan ikke endres eller slettes"
        )
    if entry.timesheet_period_id is not None:
        period_status = await db.scalar(
            select(TimesheetPeriod.status).where(
                TimesheetPeriod.id == entry.timesheet_period_id,
                TimesheetPeriod.company_id == company.id,
            )
        )
        if period_status in LOCKED_TIMESHEET_STATUSES:
            raise TimesheetPeriodLockedError(
                "timeregistreringen tilhører en godkjent eller lønnsoverført timeliste og er låst"
            )
    await assert_date_not_in_locked_period(
        db,
        company=company,
        employee_id=entry.employee_id,
        user_id=entry.user_id,
        worked_on=entry.worked_on,
    )


async def get_project(db: AsyncSession, *, company: Company, project_id: int) -> Project:
    """One project belonging to ``company``; another company's is 404."""
    project = await db.scalar(
        _project_query().where(Project.id == project_id, Project.company_id == company.id)
    )
    if project is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    return project


async def get_time_entry(db: AsyncSession, *, company: Company, entry_id: int) -> TimeEntry:
    """One time entry belonging to ``company``; another company's is 404."""
    entry = await db.scalar(
        select(TimeEntry)
        .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
        .where(TimeEntry.id == entry_id, TimeEntry.company_id == company.id)
    )
    if entry is None:
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    return entry


async def get_rebill_expense(
    db: AsyncSession, *, company: Company, expense_id: int
) -> ProjectRebillExpense:
    """One rebill expense belonging to ``company``; another company's is 404."""
    expense = await db.scalar(
        select(ProjectRebillExpense)
        .options(selectinload(ProjectRebillExpense.project))
        .where(
            ProjectRebillExpense.id == expense_id,
            ProjectRebillExpense.company_id == company.id,
        )
    )
    if expense is None:
        raise RebillExpenseNotFoundError("finner ikke utlegget til viderefakturering")
    return expense


async def resolve_user_names(db: AsyncSession, user_ids: Sequence[int | None]) -> dict[int, str]:
    """Resolve display names for user IDs read off this company's own time entries.

    Never pass caller-supplied IDs here: IDs come strictly from ``time_entry``
    rows already filtered by ``company_id`` (see docs/company-isolation.md).
    """
    ids = sorted({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {int(uid): str(name) for uid, name in rows}


async def _summaries_for_projects(
    db: AsyncSession, company: Company, projects: Sequence[Project]
) -> dict[int, ProjectSummary]:
    if not projects:
        return {}
    project_ids = [p.id for p in projects]
    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.project_id.in_(project_ids),
            )
        )
    )
    expenses = list(
        await db.scalars(
            select(ProjectRebillExpense).where(
                ProjectRebillExpense.company_id == company.id,
                ProjectRebillExpense.project_id.in_(project_ids),
            )
        )
    )

    entries_by_project: dict[int, list[TimeEntry]] = defaultdict(list)
    for entry in entries:
        entries_by_project[entry.project_id].append(entry)

    expenses_by_project: dict[int, list[ProjectRebillExpense]] = defaultdict(list)
    for expense in expenses:
        expenses_by_project[expense.project_id].append(expense)

    result: dict[int, ProjectSummary] = {}
    for project in projects:
        proj_entries = entries_by_project.get(project.id, [])
        proj_expenses = expenses_by_project.get(project.id, [])

        total_hours = ZERO
        billable_hours = ZERO
        unbilled_hours = ZERO
        billed_hours = ZERO
        unbilled_hours_amount = ZERO
        unbilled_entry_count = 0

        for entry in proj_entries:
            total_hours += entry.hours
            if entry.billable:
                billable_hours += entry.hours
            if entry.invoiced_document_id is not None:
                billed_hours += entry.hours
            elif entry.billable:
                unbilled_hours += entry.hours
                unbilled_hours_amount += compute_entry_amount(entry.hours, entry.hourly_rate)
                unbilled_entry_count += 1

        unbilled_expenses_total = ZERO
        unbilled_expense_count = 0
        for expense in proj_expenses:
            if expense.invoiced_document_id is None:
                unbilled_expenses_total += compute_expense_billable_amount(
                    expense.cost_amount, expense.markup_percent
                )
                unbilled_expense_count += 1

        budget_remaining = (
            (project.budget_hours - total_hours).quantize(_TWO_DECIMALS)
            if project.budget_hours is not None
            else None
        )
        result[project.id] = ProjectSummary(
            total_hours=total_hours.quantize(_TWO_DECIMALS),
            billable_hours=billable_hours.quantize(_TWO_DECIMALS),
            unbilled_hours=unbilled_hours.quantize(_TWO_DECIMALS),
            billed_hours=billed_hours.quantize(_TWO_DECIMALS),
            unbilled_hours_amount=unbilled_hours_amount.quantize(_TWO_DECIMALS),
            unbilled_expenses_total=unbilled_expenses_total.quantize(_TWO_DECIMALS),
            unbilled_amount=(unbilled_hours_amount + unbilled_expenses_total).quantize(
                _TWO_DECIMALS
            ),
            budget_hours_remaining=budget_remaining,
            unbilled_entry_count=unbilled_entry_count,
            unbilled_expense_count=unbilled_expense_count,
        )
    return result


# --- Projects CRUD -------------------------------------------------------------------


async def list_projects(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[ProjectOverview]:
    """List company projects (active first, then by code) with live summaries."""
    query = _project_query().where(Project.company_id == company.id)
    if active_only:
        query = query.where(Project.active.is_(True))
    projects = list(await db.scalars(query.order_by(Project.active.desc(), Project.code)))
    summaries = await _summaries_for_projects(db, company, projects)
    return [ProjectOverview(project=p, summary=summaries[p.id]) for p in projects]


async def get_project_overview(
    db: AsyncSession, *, company: Company, project_id: int
) -> ProjectOverview:
    """Fetch a single project together with its computed hours and billing summary."""
    project = await get_project(db, company=company, project_id=project_id)
    summaries = await _summaries_for_projects(db, company, [project])
    return ProjectOverview(project=project, summary=summaries[project.id])


async def create_project(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    name: str,
    code: str | None = None,
    party_id: int | None = None,
    dimension_value_id: int | None = None,
    default_hourly_rate: Decimal = ZERO,
    default_tax_code: str | None = None,
    budget_hours: Decimal | None = None,
    billing_type: str = ProjectBillingType.TIMEPRIS.value,
    fixed_price_amount: Decimal | None = None,
    budget_amount_nok: Decimal | None = None,
    parent_project_id: int | None = None,
    progress_percent: Decimal = ZERO,
    active: bool = True,
) -> ProjectOverview:
    """Create a project for tracking hours, profitability, and customer billing."""
    cleaned_name = name.strip()
    if not cleaned_name:
        raise InvalidTimerDataError("prosjektet må ha et navn")
    if len(cleaned_name) > 255:
        raise InvalidTimerDataError("prosjektnavnet kan ha høyst 255 tegn")

    if code is not None and code.strip():
        cleaned_code = code.strip()
        if len(cleaned_code) > 32:
            raise InvalidTimerDataError("prosjektkoden kan ha høyst 32 tegn")
        await _check_code_unique(db, company, cleaned_code)
    else:
        cleaned_code = await _next_project_code(db, company)

    rate = _quantize_2(default_hourly_rate, field="standard timepris")
    if rate < ZERO:
        raise InvalidTimerDataError("standard timepris kan ikke være negativ")

    checked_budget: Decimal | None = None
    if budget_hours is not None:
        checked_budget = _quantize_2(budget_hours, field="timebudsjett")
        if checked_budget <= ZERO:
            raise InvalidTimerDataError("timebudsjettet må være større enn null")

    checked_billing_type = _validate_billing_type(billing_type)

    checked_fixed_price: Decimal | None = None
    if fixed_price_amount is not None:
        checked_fixed_price = _quantize_2(fixed_price_amount, field="fastpris")
        if checked_fixed_price < ZERO:
            raise InvalidTimerDataError("fastpris kan ikke være negativ")

    checked_budget_nok: Decimal | None = None
    if budget_amount_nok is not None:
        checked_budget_nok = _quantize_2(budget_amount_nok, field="kostnadsbudsjett (NOK)")
        if checked_budget_nok <= ZERO:
            raise InvalidTimerDataError("kostnadsbudsjettet må være større enn null")

    checked_progress = _validate_progress_percent(progress_percent)
    checked_tax_code = _validate_tax_code(company, default_tax_code)

    if party_id is not None:
        await _resolve_customer(db, company, party_id)
    if dimension_value_id is not None:
        await _resolve_dimension_value(db, company, dimension_value_id)
    if parent_project_id is not None:
        await _validate_parent_project(db, company=company, parent_project_id=parent_project_id)

    project = Project(
        company_id=company.id,
        code=cleaned_code,
        name=cleaned_name,
        party_id=party_id,
        dimension_value_id=dimension_value_id,
        default_hourly_rate=rate,
        default_tax_code=checked_tax_code,
        budget_hours=checked_budget,
        billing_type=checked_billing_type,
        fixed_price_amount=checked_fixed_price,
        budget_amount_nok=checked_budget_nok,
        parent_project_id=parent_project_id,
        progress_percent=checked_progress,
        active=active,
        created_by_user_id=user.id,
    )
    db.add(project)
    await db.flush()
    loaded = await get_project(db, company=company, project_id=project.id)
    summaries = await _summaries_for_projects(db, company, [loaded])
    return ProjectOverview(project=loaded, summary=summaries[loaded.id])


async def update_project(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    code: str | _Unset = UNSET,
    name: str | _Unset = UNSET,
    party_id: int | _Unset | None = UNSET,
    dimension_value_id: int | _Unset | None = UNSET,
    default_hourly_rate: Decimal | _Unset = UNSET,
    default_tax_code: str | _Unset = UNSET,
    budget_hours: Decimal | _Unset | None = UNSET,
    billing_type: str | _Unset = UNSET,
    fixed_price_amount: Decimal | _Unset | None = UNSET,
    budget_amount_nok: Decimal | _Unset | None = UNSET,
    parent_project_id: int | _Unset | None = UNSET,
    progress_percent: Decimal | _Unset = UNSET,
    active: bool | _Unset = UNSET,
) -> ProjectOverview:
    """Update a project's metadata, billing type, rate, budgets, progress, or active flag."""
    project = await get_project(db, company=company, project_id=project_id)

    if not isinstance(code, _Unset):
        cleaned_code = code.strip()
        if not cleaned_code:
            raise InvalidTimerDataError("prosjektkoden kan ikke være tom")
        if len(cleaned_code) > 32:
            raise InvalidTimerDataError("prosjektkoden kan ha høyst 32 tegn")
        await _check_code_unique(db, company, cleaned_code, exclude_id=project.id)
        project.code = cleaned_code

    if not isinstance(name, _Unset):
        cleaned_name = name.strip()
        if not cleaned_name:
            raise InvalidTimerDataError("prosjektet må ha et navn")
        if len(cleaned_name) > 255:
            raise InvalidTimerDataError("prosjektnavnet kan ha høyst 255 tegn")
        project.name = cleaned_name

    if not isinstance(party_id, _Unset):
        if party_id is not None:
            await _resolve_customer(db, company, party_id)
        project.party_id = party_id

    if not isinstance(dimension_value_id, _Unset):
        if dimension_value_id is not None:
            await _resolve_dimension_value(db, company, dimension_value_id)
        project.dimension_value_id = dimension_value_id

    if not isinstance(default_hourly_rate, _Unset):
        rate = _quantize_2(default_hourly_rate, field="standard timepris")
        if rate < ZERO:
            raise InvalidTimerDataError("standard timepris kan ikke være negativ")
        project.default_hourly_rate = rate

    if not isinstance(default_tax_code, _Unset):
        project.default_tax_code = _validate_tax_code(company, default_tax_code)

    if not isinstance(budget_hours, _Unset):
        if budget_hours is None:
            project.budget_hours = None
        else:
            checked_budget = _quantize_2(budget_hours, field="timebudsjett")
            if checked_budget <= ZERO:
                raise InvalidTimerDataError("timebudsjettet må være større enn null")
            project.budget_hours = checked_budget

    if not isinstance(billing_type, _Unset):
        project.billing_type = _validate_billing_type(billing_type)

    if not isinstance(fixed_price_amount, _Unset):
        if fixed_price_amount is None:
            project.fixed_price_amount = None
        else:
            checked_fp = _quantize_2(fixed_price_amount, field="fastpris")
            if checked_fp < ZERO:
                raise InvalidTimerDataError("fastpris kan ikke være negativ")
            project.fixed_price_amount = checked_fp

    if not isinstance(budget_amount_nok, _Unset):
        if budget_amount_nok is None:
            project.budget_amount_nok = None
        else:
            checked_bnok = _quantize_2(budget_amount_nok, field="kostnadsbudsjett (NOK)")
            if checked_bnok <= ZERO:
                raise InvalidTimerDataError("kostnadsbudsjettet må være større enn null")
            project.budget_amount_nok = checked_bnok

    if not isinstance(parent_project_id, _Unset):
        if parent_project_id is None:
            project.parent_project_id = None
        else:
            await _validate_parent_project(
                db,
                company=company,
                parent_project_id=parent_project_id,
                self_project_id=project.id,
            )
            project.parent_project_id = parent_project_id

    if not isinstance(progress_percent, _Unset):
        project.progress_percent = _validate_progress_percent(progress_percent)

    if not isinstance(active, _Unset):
        project.active = active

    await db.flush()
    db.expire(project)
    loaded = await get_project(db, company=company, project_id=project_id)
    summaries = await _summaries_for_projects(db, company, [loaded])
    return ProjectOverview(project=loaded, summary=summaries[loaded.id])


async def delete_project(db: AsyncSession, *, company: Company, project_id: int) -> None:
    """Delete a project that has no time entries, outlays, sub-projects, clocks, or milestones."""
    project = await get_project(db, company=company, project_id=project_id)
    entry_count = await db.scalar(
        select(func.count())
        .select_from(TimeEntry)
        .where(TimeEntry.company_id == company.id, TimeEntry.project_id == project.id)
    )
    expense_count = await db.scalar(
        select(func.count())
        .select_from(ProjectRebillExpense)
        .where(
            ProjectRebillExpense.company_id == company.id,
            ProjectRebillExpense.project_id == project.id,
        )
    )
    child_count = await db.scalar(
        select(func.count())
        .select_from(Project)
        .where(Project.company_id == company.id, Project.parent_project_id == project.id)
    )
    clock_count = await db.scalar(
        select(func.count())
        .select_from(ActiveClockIn)
        .where(ActiveClockIn.company_id == company.id, ActiveClockIn.project_id == project.id)
    )
    milestone_count = await db.scalar(
        select(func.count())
        .select_from(ProjectMilestoneInvoice)
        .where(
            ProjectMilestoneInvoice.company_id == company.id,
            ProjectMilestoneInvoice.project_id == project.id,
        )
    )
    if (
        (entry_count or 0) > 0
        or (expense_count or 0) > 0
        or (child_count or 0) > 0
        or (clock_count or 0) > 0
        or (milestone_count or 0) > 0
    ):
        raise ProjectInUseError(
            "prosjektet har registrerte timer, utlegg, a-konto fakturaer eller underprosjekter "
            "og kan ikke slettes. Deaktiver prosjektet i stedet"
        )
    await db.delete(project)
    await db.flush()


# --- Time Entries CRUD ---------------------------------------------------------------


async def list_time_entries(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int | None = None,
    employee_id: int | None = None,
    entry_kind: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    unbilled_only: bool = False,
    billable_only: bool = False,
) -> list[TimeEntry]:
    """List time entries for ``company``, newest date first."""
    query = (
        select(TimeEntry)
        .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
        .where(TimeEntry.company_id == company.id)
    )
    if project_id is not None:
        # Verify the project belongs to this company so a sibling id is never silently empty.
        await get_project(db, company=company, project_id=project_id)
        query = query.where(TimeEntry.project_id == project_id)
    if employee_id is not None:
        await lonn_service.get_employee(db, company, employee_id)
        query = query.where(TimeEntry.employee_id == employee_id)
    if entry_kind is not None:
        query = query.where(TimeEntry.entry_kind == _validate_entry_kind(entry_kind))
    if date_from is not None:
        query = query.where(TimeEntry.worked_on >= date_from)
    if date_to is not None:
        query = query.where(TimeEntry.worked_on <= date_to)
    if unbilled_only:
        query = query.where(TimeEntry.invoiced_document_id.is_(None))
    if billable_only:
        query = query.where(TimeEntry.billable.is_(True))
    return list(await db.scalars(query.order_by(TimeEntry.worked_on.desc(), TimeEntry.id.desc())))


async def create_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    worked_on: date,
    hours: Decimal,
    activity: str,
    description: str = "",
    hourly_rate: Decimal | None = None,
    billable: bool = True,
    employee_id: int | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    break_minutes: int = 0,
    entry_kind: str = TimeEntryKind.NORMAL.value,
) -> TimeEntry:
    """Log hours against an active project in ``company``."""
    project = await get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du fører timer"
        )

    if employee_id is not None:
        await lonn_service.get_employee(db, company, employee_id)
    await assert_date_not_in_locked_period(
        db, company=company, employee_id=employee_id, worked_on=worked_on, user_id=user.id
    )

    checked_hours = _quantize_2(hours, field="timer")
    if checked_hours <= ZERO or checked_hours > MAX_HOURS_PER_ENTRY:
        raise InvalidTimerDataError(
            "antall timer må være større enn 0 og høyst 24 per registrering"
        )

    resolved_rate = (
        project.default_hourly_rate
        if hourly_rate is None
        else _quantize_2(hourly_rate, field="timepris")
    )
    if resolved_rate < ZERO:
        raise InvalidTimerDataError("timeprisen kan ikke være negativ")

    checked_kind = _validate_entry_kind(entry_kind)
    checked_break = _validate_break_minutes(break_minutes)
    utc_start = as_utc(started_at) if started_at is not None else None
    utc_end = as_utc(ended_at) if ended_at is not None else None
    if utc_start is not None and utc_end is not None and utc_end < utc_start:
        raise InvalidTimerDataError("sluttidspunkt kan ikke være før starttidspunkt")

    cleaned_activity = activity.strip()
    if not cleaned_activity:
        raise InvalidTimerDataError("aktivitet må fylles ut")
    if len(cleaned_activity) > 80:
        raise InvalidTimerDataError("aktivitet kan ha høyst 80 tegn")

    cleaned_description = description.strip()
    if len(cleaned_description) > 500:
        raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")

    entry = TimeEntry(
        company_id=company.id,
        project_id=project.id,
        user_id=user.id,
        employee_id=employee_id,
        worked_on=worked_on,
        started_at=utc_start,
        ended_at=utc_end,
        break_minutes=checked_break,
        hours=checked_hours,
        hourly_rate=resolved_rate,
        billable=billable,
        entry_kind=checked_kind,
        activity=cleaned_activity,
        description=cleaned_description,
    )
    db.add(entry)
    await db.flush()
    return await get_time_entry(db, company=company, entry_id=entry.id)


async def update_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    entry_id: int,
    worked_on: date | _Unset = UNSET,
    hours: Decimal | _Unset = UNSET,
    hourly_rate: Decimal | _Unset = UNSET,
    billable: bool | _Unset = UNSET,
    activity: str | _Unset = UNSET,
    description: str | _Unset = UNSET,
    employee_id: int | _Unset | None = UNSET,
    started_at: datetime | _Unset | None = UNSET,
    ended_at: datetime | _Unset | None = UNSET,
    break_minutes: int | _Unset = UNSET,
    entry_kind: str | _Unset = UNSET,
) -> TimeEntry:
    """Update an unbilled, unlocked time entry. Refuses with 409 once invoiced or locked."""
    entry = await get_time_entry(db, company=company, entry_id=entry_id)
    await _assert_entry_mutable(db, company=company, entry=entry)

    target_emp_id = entry.employee_id if isinstance(employee_id, _Unset) else employee_id
    target_date = entry.worked_on if isinstance(worked_on, _Unset) else worked_on
    if not isinstance(employee_id, _Unset) and employee_id is not None:
        await lonn_service.get_employee(db, company, employee_id)
    if target_emp_id != entry.employee_id or target_date != entry.worked_on:
        await assert_date_not_in_locked_period(
            db,
            company=company,
            employee_id=target_emp_id,
            user_id=entry.user_id,
            worked_on=target_date,
        )

    if not isinstance(employee_id, _Unset):
        entry.employee_id = employee_id
    if not isinstance(worked_on, _Unset):
        entry.worked_on = worked_on

    if not isinstance(hours, _Unset):
        checked_hours = _quantize_2(hours, field="timer")
        if checked_hours <= ZERO or checked_hours > MAX_HOURS_PER_ENTRY:
            raise InvalidTimerDataError(
                "antall timer må være større enn 0 og høyst 24 per registrering"
            )
        entry.hours = checked_hours

    if not isinstance(hourly_rate, _Unset):
        rate = _quantize_2(hourly_rate, field="timepris")
        if rate < ZERO:
            raise InvalidTimerDataError("timeprisen kan ikke være negativ")
        entry.hourly_rate = rate

    if not isinstance(billable, _Unset):
        entry.billable = billable

    if not isinstance(entry_kind, _Unset):
        entry.entry_kind = _validate_entry_kind(entry_kind)

    if not isinstance(break_minutes, _Unset):
        entry.break_minutes = _validate_break_minutes(break_minutes)

    new_start = (
        entry.started_at
        if isinstance(started_at, _Unset)
        else (as_utc(started_at) if started_at is not None else None)
    )
    new_end = (
        entry.ended_at
        if isinstance(ended_at, _Unset)
        else (as_utc(ended_at) if ended_at is not None else None)
    )
    if new_start is not None and new_end is not None and new_end < new_start:
        raise InvalidTimerDataError("sluttidspunkt kan ikke være før starttidspunkt")
    entry.started_at = new_start
    entry.ended_at = new_end

    if not isinstance(activity, _Unset):
        cleaned_activity = activity.strip()
        if not cleaned_activity:
            raise InvalidTimerDataError("aktivitet må fylles ut")
        if len(cleaned_activity) > 80:
            raise InvalidTimerDataError("aktivitet kan ha høyst 80 tegn")
        entry.activity = cleaned_activity

    if not isinstance(description, _Unset):
        cleaned_description = description.strip()
        if len(cleaned_description) > 500:
            raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")
        entry.description = cleaned_description

    await db.flush()
    return await get_time_entry(db, company=company, entry_id=entry.id)


async def delete_time_entry(db: AsyncSession, *, company: Company, entry_id: int) -> None:
    """Delete an unbilled, unlocked time entry. Refuses with 409 once invoiced or locked."""
    entry = await get_time_entry(db, company=company, entry_id=entry_id)
    await _assert_entry_mutable(db, company=company, entry=entry)
    await db.delete(entry)
    await db.flush()


# --- Rebill Expenses (Viderefakturering) ---------------------------------------------


async def list_rebill_expenses(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int | None = None,
    unbilled_only: bool = False,
) -> list[ProjectRebillExpense]:
    """List project outlays marked for re-invoicing, newest first."""
    query = (
        select(ProjectRebillExpense)
        .options(selectinload(ProjectRebillExpense.project))
        .where(ProjectRebillExpense.company_id == company.id)
    )
    if project_id is not None:
        await get_project(db, company=company, project_id=project_id)
        query = query.where(ProjectRebillExpense.project_id == project_id)
    if unbilled_only:
        query = query.where(ProjectRebillExpense.invoiced_document_id.is_(None))
    return list(await db.scalars(query.order_by(ProjectRebillExpense.id.desc())))


async def create_rebill_expense(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    description: str,
    cost_amount: Decimal,
    markup_percent: Decimal = ZERO,
    tax_code: str | None = None,
    transaction_pk: int | None = None,
) -> ProjectRebillExpense:
    """Mark a project cost (optionally linked to a posted voucher) for re-invoicing."""
    project = await get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du legger til utlegg"
        )

    cleaned_desc = description.strip()
    if not cleaned_desc:
        raise InvalidTimerDataError("utlegget må ha en beskrivelse")
    if len(cleaned_desc) > 500:
        raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")

    checked_cost = _quantize_2(cost_amount, field="kostnadsbeløp")
    if checked_cost <= ZERO:
        raise InvalidTimerDataError("kostnadsbeløpet må være større enn null")

    checked_markup = _quantize_2(markup_percent, field="påslag (%)")
    if checked_markup < ZERO or checked_markup > MAX_MARKUP_PERCENT:
        raise InvalidTimerDataError("påslag i prosent må være mellom 0 og 1000")

    resolved_tax = _validate_tax_code(
        company, tax_code if tax_code is not None and tax_code.strip() else project.default_tax_code
    )

    if transaction_pk is not None:
        # Enforce company boundary on the optional voucher link.
        await ledger_service.get_voucher(db, company=company, voucher_pk=transaction_pk)

    expense = ProjectRebillExpense(
        company_id=company.id,
        project_id=project.id,
        transaction_pk=transaction_pk,
        description=cleaned_desc,
        cost_amount=checked_cost,
        markup_percent=checked_markup,
        tax_code=resolved_tax,
        created_by_user_id=user.id,
    )
    db.add(expense)
    await db.flush()
    return await get_rebill_expense(db, company=company, expense_id=expense.id)


async def delete_rebill_expense(db: AsyncSession, *, company: Company, expense_id: int) -> None:
    """Delete an unbilled rebill outlay. Refuses with 409 once invoiced."""
    expense = await get_rebill_expense(db, company=company, expense_id=expense_id)
    if expense.invoiced_document_id is not None:
        raise ExpenseAlreadyInvoicedError("utlegget er allerede fakturert og kan ikke slettes")
    await db.delete(expense)
    await db.flush()


# --- 1-click Bill to Draft Invoice ---------------------------------------------------


async def bill_project_to_draft(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    group_by: Literal["aktivitet", "linje"] = "aktivitet",
    entry_ids: Sequence[int] | None = None,
    expense_ids: Sequence[int] | None = None,
    include_expenses: bool = True,
    party_id: int | None = None,
    delivery_date: date | None = None,
    due_date: date | None = None,
    note: str | None = None,
    storage: DocumentStorage | None = None,
    include_outlay_attachments: bool = True,
    uploaded_by_user_id: int | None = None,
) -> BilledDraftSummary:
    """Create a draft sales invoice from unbilled project hours and outlays.

    Calls :func:`myntos.domain.faktura.service.create_draft` and stamps every
    included ``TimeEntry`` and ``ProjectRebillExpense`` atomically inside the
    same database transaction using a conditional ``WHERE invoiced_document_id
    IS NULL`` update so no entry can ever be double-billed.
    """
    project = await get_project(db, company=company, project_id=project_id)

    target_party_id = party_id if party_id is not None else project.party_id
    if target_party_id is None:
        raise ProjectCustomerRequiredError(
            "prosjektet mangler kunde. Velg en kunde på prosjektet eller i forespørselen før "
            "fakturautkastet kan opprettes"
        )
    customer = await _resolve_customer(db, company, target_party_id)

    # 1. Select time entries.
    selected_entries: list[TimeEntry] = []
    if entry_ids is None:
        selected_entries = list(
            await db.scalars(
                select(TimeEntry)
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.project_id == project.id,
                    TimeEntry.billable.is_(True),
                    TimeEntry.invoiced_document_id.is_(None),
                )
                .order_by(TimeEntry.worked_on, TimeEntry.id)
            )
        )
    elif len(entry_ids) > 0:
        unique_entry_ids = list(dict.fromkeys(entry_ids))
        found_entries = list(
            await db.scalars(
                select(TimeEntry)
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.project_id == project.id,
                    TimeEntry.id.in_(unique_entry_ids),
                )
                .order_by(TimeEntry.worked_on, TimeEntry.id)
            )
        )
        if len(found_entries) != len(unique_entry_ids):
            raise TimeEntryNotFoundError(
                "en eller flere valgte timeregistreringer finnes ikke på dette prosjektet"
            )
        for entry in found_entries:
            if entry.invoiced_document_id is not None:
                raise EntryAlreadyInvoicedError(
                    "en eller flere valgte timeregistreringer er allerede fakturert"
                )
            if not entry.billable:
                raise InvalidTimerDataError(
                    "en valgt timeregistrering er merket som ikke fakturerbar"
                )
        selected_entries = found_entries

    # 2. Select rebill expenses.
    selected_expenses: list[ProjectRebillExpense] = []
    if expense_ids is None:
        if include_expenses:
            selected_expenses = list(
                await db.scalars(
                    select(ProjectRebillExpense)
                    .where(
                        ProjectRebillExpense.company_id == company.id,
                        ProjectRebillExpense.project_id == project.id,
                        ProjectRebillExpense.invoiced_document_id.is_(None),
                    )
                    .order_by(ProjectRebillExpense.created_at, ProjectRebillExpense.id)
                )
            )
    elif len(expense_ids) > 0:
        unique_expense_ids = list(dict.fromkeys(expense_ids))
        found_expenses = list(
            await db.scalars(
                select(ProjectRebillExpense)
                .where(
                    ProjectRebillExpense.company_id == company.id,
                    ProjectRebillExpense.project_id == project.id,
                    ProjectRebillExpense.id.in_(unique_expense_ids),
                )
                .order_by(ProjectRebillExpense.created_at, ProjectRebillExpense.id)
            )
        )
        if len(found_expenses) != len(unique_expense_ids):
            raise RebillExpenseNotFoundError(
                "ett eller flere valgte utlegg finnes ikke på dette prosjektet"
            )
        for expense in found_expenses:
            if expense.invoiced_document_id is not None:
                raise ExpenseAlreadyInvoicedError(
                    "ett eller flere valgte utlegg er allerede fakturert"
                )
        selected_expenses = found_expenses

    if not selected_entries and not selected_expenses:
        raise NothingToInvoiceError(
            "det finnes ingen ufakturerte fakturerbare timer eller utlegg på dette prosjektet"
        )

    # 3. Build SalesDocument line inputs.
    line_inputs: list[faktura_service.LineInput] = []
    if selected_entries:
        if group_by == "aktivitet":
            grouped: dict[tuple[str, Decimal], Decimal] = defaultdict(lambda: ZERO)
            for entry in selected_entries:
                grouped[(entry.activity, entry.hourly_rate)] += entry.hours
            for (activity, rate), summed_hours in sorted(
                grouped.items(), key=lambda item: (item[0][0].casefold(), item[0][1])
            ):
                label = f"{project.name} - {activity}"[:500]
                line_inputs.append(
                    faktura_service.LineInput(
                        description=label,
                        quantity=summed_hours.quantize(_TWO_DECIMALS),
                        unit_code="HUR",
                        unit_price=rate,
                        tax_code=project.default_tax_code,
                    )
                )
        else:
            for entry in selected_entries:
                detail = f": {entry.description}" if entry.description else ""
                label = f"{entry.worked_on.isoformat()} {entry.activity}{detail}"[:500]
                line_inputs.append(
                    faktura_service.LineInput(
                        description=label,
                        quantity=entry.hours.quantize(_TWO_DECIMALS),
                        unit_code="HUR",
                        unit_price=entry.hourly_rate,
                        tax_code=project.default_tax_code,
                    )
                )

    for expense in selected_expenses:
        billable_price = compute_expense_billable_amount(
            expense.cost_amount, expense.markup_percent
        )
        markup_note = (
            f" (+{expense.markup_percent.quantize(_TWO_DECIMALS)} % påslag)"
            if expense.markup_percent > ZERO
            else ""
        )
        label = f"Utlegg: {expense.description}{markup_note}"[:500]
        line_inputs.append(
            faktura_service.LineInput(
                description=label,
                quantity=Decimal("1"),
                unit_code="EA",
                unit_price=billable_price,
                tax_code=expense.tax_code,
            )
        )

    resolved_note = (
        note.strip()
        if note is not None and note.strip()
        else f"Prosjekt {project.code}: {project.name}"
    )[:1000]

    # 4. Create the draft invoice via domain/faktura/service.create_draft (read-only call).
    document = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer.id,
        delivery_date=delivery_date,
        due_date=due_date,
        project_reference=project.code[:128],
        note=resolved_note,
        lines=line_inputs,
    )

    # 5. Stamp entries and expenses atomically so concurrent requests can never double-bill.
    now = utc_now()
    if selected_entries:
        ids_to_stamp = [entry.id for entry in selected_entries]
        entry_result = await db.execute(
            update(TimeEntry)
            .where(
                TimeEntry.id.in_(ids_to_stamp),
                TimeEntry.company_id == company.id,
                TimeEntry.project_id == project.id,
                TimeEntry.invoiced_document_id.is_(None),
            )
            .values(invoiced_document_id=document.id, invoiced_at=now)
            .execution_options(synchronize_session="fetch")
        )
        if int(cast(CursorResult[Any], entry_result).rowcount or 0) != len(ids_to_stamp):
            raise EntryAlreadyInvoicedError(
                "en eller flere timeregistreringer ble fakturert av en annen forespørsel"
            )

    if selected_expenses:
        exp_ids_to_stamp = [expense.id for expense in selected_expenses]
        exp_result = await db.execute(
            update(ProjectRebillExpense)
            .where(
                ProjectRebillExpense.id.in_(exp_ids_to_stamp),
                ProjectRebillExpense.company_id == company.id,
                ProjectRebillExpense.project_id == project.id,
                ProjectRebillExpense.invoiced_document_id.is_(None),
            )
            .values(invoiced_document_id=document.id, invoiced_at=now)
            .execution_options(synchronize_session="fetch")
        )
        if int(cast(CursorResult[Any], exp_result).rowcount or 0) != len(exp_ids_to_stamp):
            raise ExpenseAlreadyInvoicedError(
                "ett eller flere utlegg ble fakturert av en annen forespørsel"
            )

    # 6. Carry over EHF-compatible receipt attachments from linked outlay vouchers
    # onto the draft invoice as InvoiceExtraAttachment rows (best-effort so
    # missing blobs or EHF attachment caps never block project billing).
    attached_receipt_count = 0
    if storage is not None and include_outlay_attachments and selected_expenses:
        tx_to_expense: dict[int, ProjectRebillExpense] = {}
        for expense in selected_expenses:
            if expense.transaction_pk is not None and expense.transaction_pk not in tx_to_expense:
                tx_to_expense[expense.transaction_pk] = expense
        if tx_to_expense:
            bilag_rows = list(
                await db.scalars(
                    select(BilagAttachment)
                    .where(
                        BilagAttachment.company_id == company.id,
                        BilagAttachment.transaction_pk.in_(list(tx_to_expense.keys())),
                    )
                    .order_by(BilagAttachment.id)
                )
            )
            seen_sha256: set[str] = set()
            for bilag_att in bilag_rows:
                if not portal_service.is_ehf_compatible_type(bilag_att.content_type):
                    continue
                if bilag_att.sha256 in seen_sha256:
                    continue
                try:
                    raw_content = await storage.load(bilag_att.storage_key)
                except (ObjectNotFoundError, OSError):
                    logger.warning(
                        "Skipped missing outlay receipt attachment %s when billing project %s",
                        bilag_att.id,
                        project.id,
                    )
                    continue
                linked_expense = tx_to_expense.get(bilag_att.transaction_pk)
                att_desc = (
                    f"Utlegg: {linked_expense.description}"[:255]
                    if linked_expense is not None
                    else None
                )
                try:
                    async with db.begin_nested():
                        await portal_service.upload_extra_attachment(
                            db,
                            storage,
                            company=company,
                            document_pk=document.id,
                            filename=bilag_att.filename,
                            content=raw_content,
                            description=att_desc,
                            uploaded_by_user_id=uploaded_by_user_id,
                        )
                except InvalidInvoiceAttachmentError:
                    logger.warning(
                        "Skipped outlay receipt attachment %s on draft invoice %s due to EHF cap",
                        bilag_att.id,
                        document.id,
                    )
                    continue
                seen_sha256.add(bilag_att.sha256)
                attached_receipt_count += 1

    await db.flush()
    doc_totals = faktura_totals.totals(document)
    billed_hours = sum((entry.hours for entry in selected_entries), ZERO).quantize(_TWO_DECIMALS)

    return BilledDraftSummary(
        company_id=company.id,
        document_id=document.id,
        status=document.status.value,
        buyer_name=document.buyer_name,
        project_id=project.id,
        project_code=project.code,
        project_name=project.name,
        billed_entry_count=len(selected_entries),
        billed_hours=billed_hours,
        billed_expense_count=len(selected_expenses),
        net_total=doc_totals.tax_exclusive,
        vat_total=doc_totals.tax_total,
        gross_total=doc_totals.payable,
        line_count=len(document.lines),
        attached_receipt_count=attached_receipt_count,
    )
