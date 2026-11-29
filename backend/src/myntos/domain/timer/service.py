"""Time tracking, projects, and re-invoicing domain service.

Every lookup is strictly scoped to ``company.id`` (docs/company-isolation.md),
all hours and amounts are exact ``Decimal`` values, and billing into a draft
invoice calls :func:`myntos.domain.faktura.service.create_draft` read-only
without duplicating invoice logic or touching posted history.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Literal, cast

from sqlalchemy import CursorResult, Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.identity.models import User
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, DimensionValue, Party, PartyType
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
)
from myntos.domain.timer.models import Project, ProjectRebillExpense, TimeEntry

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
        .options(selectinload(TimeEntry.project))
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
    active: bool = True,
) -> ProjectOverview:
    """Create a project for tracking hours and customer re-invoicing."""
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

    checked_tax_code = _validate_tax_code(company, default_tax_code)

    if party_id is not None:
        await _resolve_customer(db, company, party_id)
    if dimension_value_id is not None:
        await _resolve_dimension_value(db, company, dimension_value_id)

    project = Project(
        company_id=company.id,
        code=cleaned_code,
        name=cleaned_name,
        party_id=party_id,
        dimension_value_id=dimension_value_id,
        default_hourly_rate=rate,
        default_tax_code=checked_tax_code,
        budget_hours=checked_budget,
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
    party_id: int | None | _Unset = UNSET,
    dimension_value_id: int | None | _Unset = UNSET,
    default_hourly_rate: Decimal | _Unset = UNSET,
    default_tax_code: str | _Unset = UNSET,
    budget_hours: Decimal | None | _Unset = UNSET,
    active: bool | _Unset = UNSET,
) -> ProjectOverview:
    """Update a project's metadata, default rate, budget, or active flag."""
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

    if not isinstance(active, _Unset):
        project.active = active

    await db.flush()
    db.expire(project)
    loaded = await get_project(db, company=company, project_id=project_id)
    summaries = await _summaries_for_projects(db, company, [loaded])
    return ProjectOverview(project=loaded, summary=summaries[loaded.id])


async def delete_project(db: AsyncSession, *, company: Company, project_id: int) -> None:
    """Delete a project that has no time entries or rebill expenses yet."""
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
    if (entry_count or 0) > 0 or (expense_count or 0) > 0:
        raise ProjectInUseError(
            "prosjektet har registrerte timer eller utlegg og kan ikke slettes. Deaktiver "
            "prosjektet i stedet"
        )
    await db.delete(project)
    await db.flush()


# --- Time Entries CRUD ---------------------------------------------------------------


async def list_time_entries(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    unbilled_only: bool = False,
    billable_only: bool = False,
) -> list[TimeEntry]:
    """List time entries for ``company``, newest date first."""
    query = (
        select(TimeEntry)
        .options(selectinload(TimeEntry.project))
        .where(TimeEntry.company_id == company.id)
    )
    if project_id is not None:
        # Verify the project belongs to this company so a sibling id is never silently empty.
        await get_project(db, company=company, project_id=project_id)
        query = query.where(TimeEntry.project_id == project_id)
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
) -> TimeEntry:
    """Log hours against an active project in ``company``."""
    project = await get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du fører timer"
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
        worked_on=worked_on,
        hours=checked_hours,
        hourly_rate=resolved_rate,
        billable=billable,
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
) -> TimeEntry:
    """Update an unbilled time entry. Refuses with 409 once invoiced."""
    entry = await get_time_entry(db, company=company, entry_id=entry_id)
    if entry.invoiced_document_id is not None:
        raise EntryAlreadyInvoicedError(
            "timeregistreringen er allerede fakturert og kan ikke endres"
        )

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
    """Delete an unbilled time entry. Refuses with 409 once invoiced."""
    entry = await get_time_entry(db, company=company, entry_id=entry_id)
    if entry.invoiced_document_id is not None:
        raise EntryAlreadyInvoicedError(
            "timeregistreringen er allerede fakturert og kan ikke slettes"
        )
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
        order_reference=project.code[:128],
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
    )
