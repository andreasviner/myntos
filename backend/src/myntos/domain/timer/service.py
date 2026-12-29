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
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.identity.models import User
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, DimensionValue, Party, PartyType
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import project_dimension, project_ledger
from myntos.domain.timer.billing import (
    MAX_MARKUP_PERCENT,
    BilledDraftSummary,
    bill_project_to_draft,
    compute_expense_billable_amount,
    create_rebill_expense,
    delete_rebill_expense,
    list_rebill_expenses,
)
from myntos.domain.timer.duration import compute_amount_from_seconds, seconds_to_hours_2dp
from myntos.domain.timer.entries import (
    UNSET,
    _Unset,
    assert_date_not_in_locked_period,
    create_time_entry,
    delete_time_entry,
    get_time_entry,
    list_time_entries,
    update_time_entry,
)
from myntos.domain.timer.errors import (
    DuplicateProjectCodeError,
    InvalidTimerDataError,
    ProjectInUseError,
    ProjectNotFoundError,
    RebillExpenseNotFoundError,
)
from myntos.domain.timer.models import (
    VALID_BILLING_TYPES,
    VALID_ENTRY_KINDS,
    ActiveClockIn,
    Project,
    ProjectBillingType,
    ProjectMilestoneInvoice,
    ProjectRebillExpense,
    TimeEntry,
)

ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_HUNDRED = Decimal("100")
MAX_TIMER_MONEY = Decimal("999999999999.99")
MAX_TIMER_HOURS = Decimal("99999999.99")
_MAX_DECIMAL_ADJUSTED = 20
_MIN_TIMER_YEAR = 1900
_MAX_TIMER_YEAR = 2150
_MAX_PG_INT32 = 2_147_483_647


def _is_valid_pg_id(value: int) -> bool:
    """True when ``value`` fits a positive PostgreSQL signed 32-bit PK (``INT4``)."""
    return 1 <= value <= _MAX_PG_INT32


async def _lock_open_company(db: AsyncSession, company: Company) -> None:
    """Lock an active (non-closed) ``Company`` row ``FOR UPDATE``, or raise 404."""
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")


async def _require_employee(db: AsyncSession, company: Company, employee_id: int) -> Employee:
    """Load an employee scoped to ``company``, rejecting out-of-range int32 IDs as 404."""
    if not _is_valid_pg_id(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return await lonn_service.get_employee(db, company, employee_id)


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
    total_duration_seconds: int = 0
    billable_duration_seconds: int = 0
    unbilled_duration_seconds: int = 0
    billed_duration_seconds: int = 0


@dataclass(frozen=True)
class ProjectOverview:
    """A project paired with its live derived summary."""

    project: Project
    summary: ProjectSummary


def _check_timer_date(value: date, *, field: str = "dato") -> date:
    """Reject dates outside [1900, 2150] before holiday/timedelta math runs."""
    if value.year < _MIN_TIMER_YEAR or value.year > _MAX_TIMER_YEAR:
        raise InvalidTimerDataError(
            f"{field} må ligge mellom år {_MIN_TIMER_YEAR} og {_MAX_TIMER_YEAR}"
        )
    return value


def _quantize_2(value: Decimal, *, field: str, max_abs: Decimal = MAX_TIMER_MONEY) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidTimerDataError(f"{field} må være et gyldig tall")
    if abs(value.adjusted()) > _MAX_DECIMAL_ADJUSTED or abs(value) > max_abs:
        raise InvalidTimerDataError(f"{field} er utenfor gyldig område")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        raise InvalidTimerDataError(f"{field} må være et gyldig tall")
    if exponent < -2:
        raise InvalidTimerDataError(f"{field} kan ha høyst to desimaler")
    return value.quantize(_TWO_DECIMALS)


def compute_entry_amount_exact(entry: TimeEntry) -> Decimal:
    """Exact net NOK amount for ``entry`` computed from ``duration_seconds``."""
    return compute_amount_from_seconds(entry.duration_seconds, entry.hourly_rate)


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
    await _lock_open_company(db, company)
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


async def get_project(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    for_update: bool = False,
) -> Project:
    """One project belonging to ``company``; another company's is 404."""
    if not _is_valid_pg_id(project_id):
        raise ProjectNotFoundError("finner ikke prosjektet")
    stmt = _project_query().where(Project.id == project_id, Project.company_id == company.id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    project = await db.scalar(stmt)
    if project is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    return project


async def get_rebill_expense(
    db: AsyncSession,
    *,
    company: Company,
    expense_id: int,
    for_update: bool = False,
) -> ProjectRebillExpense:
    """One rebill expense belonging to ``company``; another company's is 404."""
    if not _is_valid_pg_id(expense_id):
        raise RebillExpenseNotFoundError("finner ikke utlegget til viderefakturering")
    stmt = (
        select(ProjectRebillExpense)
        .options(selectinload(ProjectRebillExpense.project))
        .where(
            ProjectRebillExpense.id == expense_id,
            ProjectRebillExpense.company_id == company.id,
        )
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    expense = await db.scalar(stmt)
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

        total_seconds = 0
        billable_seconds = 0
        unbilled_seconds = 0
        billed_seconds = 0
        unbilled_by_group: dict[tuple[str, Decimal], int] = defaultdict(int)
        unbilled_entry_count = 0

        for entry in proj_entries:
            secs = entry.duration_seconds
            total_seconds += secs
            if entry.billable:
                billable_seconds += secs
            if entry.invoiced_document_id is not None:
                billed_seconds += secs
            elif entry.billable:
                unbilled_seconds += secs
                unbilled_by_group[(entry.activity, entry.hourly_rate)] += secs
                unbilled_entry_count += 1

        total_hours = seconds_to_hours_2dp(total_seconds)
        billable_hours = seconds_to_hours_2dp(billable_seconds)
        unbilled_hours = seconds_to_hours_2dp(unbilled_seconds)
        billed_hours = seconds_to_hours_2dp(billed_seconds)
        unbilled_hours_amount = sum(
            (
                compute_amount_from_seconds(group_secs, rate)
                for (_, rate), group_secs in unbilled_by_group.items()
            ),
            ZERO,
        )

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
            total_hours=total_hours,
            billable_hours=billable_hours,
            unbilled_hours=unbilled_hours,
            billed_hours=billed_hours,
            unbilled_hours_amount=unbilled_hours_amount.quantize(_TWO_DECIMALS),
            unbilled_expenses_total=unbilled_expenses_total.quantize(_TWO_DECIMALS),
            unbilled_amount=(unbilled_hours_amount + unbilled_expenses_total).quantize(
                _TWO_DECIMALS
            ),
            budget_hours_remaining=budget_remaining,
            unbilled_entry_count=unbilled_entry_count,
            unbilled_expense_count=unbilled_expense_count,
            total_duration_seconds=total_seconds,
            billable_duration_seconds=billable_seconds,
            unbilled_duration_seconds=unbilled_seconds,
            billed_duration_seconds=billed_seconds,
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
        await _lock_open_company(db, company)
        await _check_code_unique(db, company, cleaned_code)
    else:
        cleaned_code = await _next_project_code(db, company)

    rate = _quantize_2(default_hourly_rate, field="standard timepris")
    if rate < ZERO:
        raise InvalidTimerDataError("standard timepris kan ikke være negativ")

    checked_budget: Decimal | None = None
    if budget_hours is not None:
        checked_budget = _quantize_2(budget_hours, field="timebudsjett", max_abs=MAX_TIMER_HOURS)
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
    try:
        async with db.begin_nested():
            db.add(project)
            await db.flush()
    except IntegrityError as err:
        await _check_code_unique(db, company, cleaned_code)
        err_text = str(err)
        if "uq_time_project_company_id" in err_text or (
            "time_project.company_id" in err_text and "time_project.code" in err_text
        ):
            raise DuplicateProjectCodeError(
                f"selskapet har allerede et prosjekt med koden «{cleaned_code}»"
            ) from err
        raise
    if dimension_value_id is None:
        # Automatically unify every new project with the company's SAF-T PROSJEKT
        # dimension so it is immediately selectable across Innboks, Faktura,
        # Kontantstrøm, Bank, Reise/mobile drives, and SAF-T exports.
        await project_dimension.ensure_project_dimension_value(db, company=company, project=project)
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
    if not isinstance(code, _Unset) or not isinstance(parent_project_id, _Unset):
        # Lock Company before loading Project so concurrent code renames or
        # hierarchy changes serialize in canonical Company -> Project order.
        await _lock_open_company(db, company)
    project = await get_project(db, company=company, project_id=project_id, for_update=True)
    code_changed = False
    name_changed = False
    active_changed = False
    explicit_dimension = not isinstance(dimension_value_id, _Unset)
    target_code: str | None = None

    try:
        async with db.begin_nested():
            if not isinstance(code, _Unset):
                cleaned_code = code.strip()
                if not cleaned_code:
                    raise InvalidTimerDataError("prosjektkoden kan ikke være tom")
                if len(cleaned_code) > 32:
                    raise InvalidTimerDataError("prosjektkoden kan ha høyst 32 tegn")
                await _check_code_unique(db, company, cleaned_code, exclude_id=project.id)
                code_changed = cleaned_code != project.code
                target_code = cleaned_code
                project.code = cleaned_code

            if not isinstance(name, _Unset):
                cleaned_name = name.strip()
                if not cleaned_name:
                    raise InvalidTimerDataError("prosjektet må ha et navn")
                if len(cleaned_name) > 255:
                    raise InvalidTimerDataError("prosjektnavnet kan ha høyst 255 tegn")
                name_changed = cleaned_name != project.name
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
                    checked_budget = _quantize_2(
                        budget_hours, field="timebudsjett", max_abs=MAX_TIMER_HOURS
                    )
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
                active_changed = active != project.active
                project.active = active

            await db.flush()
    except IntegrityError as err:
        db.expire(project)
        if code_changed and target_code is not None:
            await _check_code_unique(db, company, target_code, exclude_id=project_id)
            err_text = str(err)
            if "uq_time_project_company_id" in err_text or (
                "time_project.company_id" in err_text and "time_project.code" in err_text
            ):
                raise DuplicateProjectCodeError(
                    f"selskapet har allerede et prosjekt med koden «{target_code}»"
                ) from err
        raise
    if not explicit_dimension and project.dimension_value_id is None:
        await project_dimension.ensure_project_dimension_value(db, company=company, project=project)
    elif name_changed or active_changed or code_changed:
        await project_dimension.sync_project_dimension_value(
            db,
            company=company,
            project=project,
            name_changed=name_changed,
            active_changed=active_changed,
            code_changed=code_changed,
        )
    db.expire(project)
    loaded = await get_project(db, company=company, project_id=project_id)
    summaries = await _summaries_for_projects(db, company, [loaded])
    return ProjectOverview(project=loaded, summary=summaries[loaded.id])


async def delete_project(db: AsyncSession, *, company: Company, project_id: int) -> None:
    """Delete a project that has no time entries, outlays, sub-projects, clocks, or milestones."""
    from myntos.domain.vaktplan.models import ResourceAllocation

    project = await get_project(db, company=company, project_id=project_id, for_update=True)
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
    allocation_count = await db.scalar(
        select(func.count())
        .select_from(ResourceAllocation)
        .where(
            ResourceAllocation.company_id == company.id,
            ResourceAllocation.project_id == project.id,
        )
    )
    linked_doc_count = await project_ledger.count_project_linked_documents(
        db, company=company, project_id=project.id
    )
    has_gl_lines = (
        await project_dimension.project_dimension_has_gl_lines(
            db, dimension_value_id=project.dimension_value_id
        )
        if project.dimension_value_id is not None
        else False
    )
    if (
        (entry_count or 0) > 0
        or (expense_count or 0) > 0
        or (child_count or 0) > 0
        or (clock_count or 0) > 0
        or (milestone_count or 0) > 0
        or (allocation_count or 0) > 0
        or linked_doc_count > 0
        or has_gl_lines
    ):
        raise ProjectInUseError(
            "prosjektet har registrerte timer, utlegg, fakturaer, kjøreturer, bokførte bilag "
            "eller underprosjekter og kan ikke slettes. Deaktiver prosjektet i stedet"
        )
    await db.delete(project)
    await db.flush()


# Time entry CRUD (entries.py) and rebill/invoicing (billing.py) are re-exported
# here for backwards compatibility with existing API routers and tests.
__all__ = [
    "MAX_MARKUP_PERCENT",
    "UNSET",
    "ZERO",
    "BilledDraftSummary",
    "ProjectOverview",
    "ProjectSummary",
    "_Unset",
    "assert_date_not_in_locked_period",
    "bill_project_to_draft",
    "compute_entry_amount_exact",
    "compute_expense_billable_amount",
    "create_project",
    "create_rebill_expense",
    "create_time_entry",
    "delete_project",
    "delete_rebill_expense",
    "delete_time_entry",
    "get_project",
    "get_project_overview",
    "get_rebill_expense",
    "get_time_entry",
    "list_projects",
    "list_rebill_expenses",
    "list_time_entries",
    "update_project",
    "update_time_entry",
]
