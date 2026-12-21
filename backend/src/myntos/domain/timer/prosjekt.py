"""Full project accounting, WIP, profitability (dekningsbidrag), fixed-price a-konto & CSV export.

Strictly company-scoped through ``company.id`` and exact ``Decimal`` throughout.
Integrates read-only with:

- ``sales_document`` (:mod:`myntos.domain.faktura`): computes issued and draft
  net NOK revenue (minus issued credit notes) and creates draft ``a-konto``
  milestone invoices via :func:`myntos.domain.faktura.service.create_draft`.
- ``gl_line_analysis`` (:mod:`myntos.domain.ledger`): pulls posted GL expenses
  on ``AccountType.KOSTNAD`` accounts tagged with the project's linked
  ``dimension_value_id``, skipping any vouchers already linked as rebill
  outlays so costs are never double-counted.
- ``employee_time_settings``: values logged hours using each employee's
  ``internal_cost_rate`` to compute internal labor cost and gross margin.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.identity.models import User
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.ledger.report_csv import (
    _company_header,
    _encode_csv,
    _fmt_amount,
    _fmt_date,
    _safe_text,
)
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.duration import compute_amount_from_seconds, seconds_to_hours_2dp
from myntos.domain.timer.errors import (
    InvalidTimerDataError,
    MilestoneExceedsContractError,
    ProjectCustomerRequiredError,
)
from myntos.domain.timer.models import (
    EmployeeTimeSettings,
    Project,
    ProjectBillingType,
    ProjectMilestoneInvoice,
    ProjectRebillExpense,
    TimeEntry,
)

ZERO = Decimal("0.00")
_HUNDRED = Decimal("100")


@dataclass(frozen=True)
class MilestoneInvoiceItem:
    """One draft or issued fixed-price a-konto invoice linked to a project."""

    id: int
    sales_document_id: int
    document_number: str | None
    status: str
    description: str
    percent_billed: Decimal | None
    amount_nok: Decimal
    created_at: datetime


@dataclass(frozen=True)
class ProjectProfitability:
    """Complete Norwegian project accounting & profitability breakdown (prosjektregnskap)."""

    company_id: int
    project_id: int
    project_code: str
    project_name: str
    party_id: int | None
    party_name: str | None
    billing_type: str
    active: bool
    parent_project_id: int | None
    parent_project_code: str | None
    sub_project_count: int
    included_project_ids: tuple[int, ...]
    fixed_price_amount: Decimal | None
    progress_percent: Decimal
    budget_hours: Decimal | None
    budget_hours_remaining: Decimal | None
    budget_amount_nok: Decimal | None
    budget_nok_remaining: Decimal | None
    total_hours: Decimal
    billable_hours: Decimal
    unbilled_hours: Decimal
    billed_hours: Decimal
    billed_revenue_nok: Decimal
    draft_billed_nok: Decimal
    unbilled_wip_nok: Decimal
    total_revenue_nok: Decimal
    internal_labor_cost_nok: Decimal
    rebill_expenses_cost_nok: Decimal
    gl_dimension_expenses_nok: Decimal
    direct_expenses_nok: Decimal
    total_cost_nok: Decimal
    gross_margin_nok: Decimal
    gross_margin_percent: Decimal | None
    remaining_contract_value_nok: Decimal | None
    milestone_invoices: tuple[MilestoneInvoiceItem, ...]
    total_duration_seconds: int = 0
    billable_duration_seconds: int = 0
    unbilled_duration_seconds: int = 0
    billed_duration_seconds: int = 0


@dataclass(frozen=True)
class MilestoneBilledResult:
    """Result returned after creating a draft fixed-price a-konto sales invoice."""

    company_id: int
    project_id: int
    project_code: str
    project_name: str
    milestone_id: int
    document_id: int
    status: str
    buyer_name: str
    description: str
    percent_billed: Decimal | None
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    remaining_contract_value_nok: Decimal
    progress_percent: Decimal


def _doc_net_nok(doc: SalesDocument) -> Decimal:
    """Exact net NOK amount ex VAT for a SalesDocument (handles FX restatement)."""
    nok = faktura_totals.nok_restatement(doc)
    if nok is not None:
        return _q2(nok.tax_exclusive_nok)
    return _q2(faktura_totals.totals(doc).tax_exclusive)


def _descendant_ids(root_id: int, children_by_parent: dict[int, list[int]]) -> list[int]:
    """Return ``[root_id, ...descendants]`` safely without cycles."""
    ordered: list[int] = []
    seen: set[int] = set()
    stack = [root_id]
    while stack:
        current = stack.pop(0)
        if current in seen:
            continue
        seen.add(current)
        ordered.append(current)
        stack.extend(children_by_parent.get(current, ()))
    return ordered


async def _gl_dimension_expenses(
    db: AsyncSession,
    *,
    company: Company,
    dimension_value_ids: Sequence[int],
    exclude_transaction_pks: Sequence[int],
) -> Decimal:
    """Sum posted GL cost-account lines allocated to ``dimension_value_ids``."""
    unique_dims = sorted(set(dimension_value_ids))
    if not unique_dims:
        return ZERO

    query = (
        select(
            func.coalesce(
                func.sum(
                    case((TransactionLine.debit > 0, TransactionLineAnalysis.amount), else_=ZERO)
                ),
                ZERO,
            ),
            func.coalesce(
                func.sum(
                    case((TransactionLine.credit > 0, TransactionLineAnalysis.amount), else_=ZERO)
                ),
                ZERO,
            ),
        )
        .select_from(TransactionLineAnalysis)
        .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
            Transaction.posted_at.is_not(None),
            Account.account_type == AccountType.KOSTNAD,
            TransactionLineAnalysis.dimension_value_id.in_(unique_dims),
        )
    )
    if exclude_transaction_pks:
        query = query.where(Transaction.id.not_in(sorted(set(exclude_transaction_pks))))

    row = (await db.execute(query)).one()
    debit = Decimal(str(row[0]))
    credit = Decimal(str(row[1]))
    return _q2(debit - credit)


async def _load_company_cost_rates(db: AsyncSession, company: Company) -> dict[int, Decimal]:
    rows = await db.execute(
        select(EmployeeTimeSettings.employee_id, EmployeeTimeSettings.internal_cost_rate).where(
            EmployeeTimeSettings.company_id == company.id
        )
    )
    return {int(emp_id): _q2(Decimal(str(rate))) for emp_id, rate in rows}


async def _compute_profitability_for_projects(
    db: AsyncSession,
    *,
    company: Company,
    target_projects: Sequence[Project],
    all_company_projects: Sequence[Project],
    include_subprojects: bool,
) -> list[ProjectProfitability]:
    if not target_projects:
        return []

    children_by_parent: dict[int, list[int]] = defaultdict(list)
    projects_by_id: dict[int, Project] = {}
    for proj in all_company_projects:
        projects_by_id[proj.id] = proj
        if proj.parent_project_id is not None:
            children_by_parent[proj.parent_project_id].append(proj.id)

    scope_ids_by_target: dict[int, list[int]] = {}
    needed_project_ids: set[int] = set()
    for proj in target_projects:
        ids = _descendant_ids(proj.id, children_by_parent) if include_subprojects else [proj.id]
        scope_ids_by_target[proj.id] = ids
        needed_project_ids.update(ids)

    all_entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.project_id.in_(sorted(needed_project_ids)),
            )
        )
    )
    all_expenses = list(
        await db.scalars(
            select(ProjectRebillExpense).where(
                ProjectRebillExpense.company_id == company.id,
                ProjectRebillExpense.project_id.in_(sorted(needed_project_ids)),
            )
        )
    )
    all_milestones = list(
        await db.scalars(
            select(ProjectMilestoneInvoice)
            .where(
                ProjectMilestoneInvoice.company_id == company.id,
                ProjectMilestoneInvoice.project_id.in_(sorted(needed_project_ids)),
            )
            .order_by(ProjectMilestoneInvoice.created_at.asc(), ProjectMilestoneInvoice.id.asc())
        )
    )
    cost_rates = await _load_company_cost_rates(db, company)

    # Load all referenced SalesDocuments + any issued credit notes against them.
    linked_doc_ids: set[int] = set()
    for entry in all_entries:
        if entry.invoiced_document_id is not None:
            linked_doc_ids.add(entry.invoiced_document_id)
    for exp in all_expenses:
        if exp.invoiced_document_id is not None:
            linked_doc_ids.add(exp.invoiced_document_id)
    for ms in all_milestones:
        linked_doc_ids.add(ms.sales_document_id)

    docs_by_id: dict[int, SalesDocument] = {}
    credited_by_doc_id: dict[int, Decimal] = defaultdict(lambda: ZERO)
    if linked_doc_ids:
        docs = list(
            await db.scalars(
                select(SalesDocument)
                .options(selectinload(SalesDocument.lines))
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.id.in_(sorted(linked_doc_ids)),
                )
            )
        )
        docs_by_id = {d.id: d for d in docs}
        credit_notes = list(
            await db.scalars(
                select(SalesDocument)
                .options(selectinload(SalesDocument.lines))
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.document_type == DocumentType.KREDITNOTA,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                    SalesDocument.credits_document_pk.in_(sorted(linked_doc_ids)),
                )
            )
        )
        for cn in credit_notes:
            if cn.credits_document_pk is not None:
                credited_by_doc_id[cn.credits_document_pk] += _doc_net_nok(cn)

    entries_by_proj: dict[int, list[TimeEntry]] = defaultdict(list)
    for entry in all_entries:
        entries_by_proj[entry.project_id].append(entry)

    expenses_by_proj: dict[int, list[ProjectRebillExpense]] = defaultdict(list)
    for exp in all_expenses:
        expenses_by_proj[exp.project_id].append(exp)

    milestones_by_proj: dict[int, list[ProjectMilestoneInvoice]] = defaultdict(list)
    for ms in all_milestones:
        milestones_by_proj[ms.project_id].append(ms)

    results: list[ProjectProfitability] = []
    for project in target_projects:
        scope_ids = scope_ids_by_target[project.id]
        proj_entries: list[TimeEntry] = []
        proj_expenses: list[ProjectRebillExpense] = []
        proj_milestones: list[ProjectMilestoneInvoice] = []
        dim_value_ids: list[int] = []

        for pid in scope_ids:
            proj_entries.extend(entries_by_proj.get(pid, ()))
            proj_expenses.extend(expenses_by_proj.get(pid, ()))
            proj_milestones.extend(milestones_by_proj.get(pid, ()))
            member = projects_by_id.get(pid)
            if member is not None and member.dimension_value_id is not None:
                dim_value_ids.append(member.dimension_value_id)

        total_seconds = 0
        billable_seconds = 0
        unbilled_seconds = 0
        billed_seconds = 0
        unbilled_by_group: dict[tuple[str, Decimal], int] = defaultdict(int)
        labor_seconds_by_emp: dict[int, int] = defaultdict(int)

        proj_doc_ids: set[int] = set()
        for entry in proj_entries:
            secs = entry.duration_seconds
            total_seconds += secs
            if entry.billable:
                billable_seconds += secs
            if entry.invoiced_document_id is not None:
                billed_seconds += secs
                proj_doc_ids.add(entry.invoiced_document_id)
            elif entry.billable:
                unbilled_seconds += secs
                unbilled_by_group[(entry.activity, entry.hourly_rate)] += secs
            if entry.employee_id is not None:
                labor_seconds_by_emp[entry.employee_id] += secs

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
        internal_labor_cost = ZERO
        for emp_id, emp_secs in labor_seconds_by_emp.items():
            rate = cost_rates.get(emp_id, ZERO)
            if rate > ZERO:
                internal_labor_cost += compute_amount_from_seconds(emp_secs, rate)

        rebill_cost_nok = ZERO
        unbilled_expenses_billable = ZERO
        rebill_tx_pks: list[int] = []
        for exp in proj_expenses:
            rebill_cost_nok += exp.cost_amount
            if exp.transaction_pk is not None:
                rebill_tx_pks.append(exp.transaction_pk)
            if exp.invoiced_document_id is not None:
                proj_doc_ids.add(exp.invoiced_document_id)
            else:
                unbilled_expenses_billable += timer_service.compute_expense_billable_amount(
                    exp.cost_amount, exp.markup_percent
                )

        milestone_items: list[MilestoneInvoiceItem] = []
        milestone_billed_or_draft_net = ZERO
        for ms in proj_milestones:
            proj_doc_ids.add(ms.sales_document_id)
            doc = docs_by_id.get(ms.sales_document_id)
            if doc is None:
                continue
            net_nok = _doc_net_nok(doc)
            credited = credited_by_doc_id.get(doc.id, ZERO)
            effective_ms_net = max(ZERO, net_nok - credited)
            milestone_billed_or_draft_net += effective_ms_net
            milestone_items.append(
                MilestoneInvoiceItem(
                    id=ms.id,
                    sales_document_id=doc.id,
                    document_number=doc.document_number,
                    status=doc.status.value,
                    description=ms.description,
                    percent_billed=(
                        _q2(ms.percent_billed) if ms.percent_billed is not None else None
                    ),
                    amount_nok=effective_ms_net,
                    created_at=as_utc(ms.created_at),
                )
            )

        billed_revenue = ZERO
        draft_billed = ZERO
        for doc_id in sorted(proj_doc_ids):
            doc = docs_by_id.get(doc_id)
            if doc is None:
                continue
            if doc.document_type is DocumentType.KREDITNOTA:
                continue
            net_nok = _doc_net_nok(doc)
            if doc.status is InvoiceStatus.UTSTEDT:
                credited = credited_by_doc_id.get(doc.id, ZERO)
                billed_revenue += net_nok - credited
            else:
                draft_billed += net_nok

        billed_revenue = _q2(billed_revenue)
        draft_billed = _q2(draft_billed)

        if project.billing_type == ProjectBillingType.FASTPRIS.value:
            contract_value = project.fixed_price_amount or ZERO
            earned_fixed = _q2(contract_value * project.progress_percent / _HUNDRED)
            unbilled_wip = _q2(earned_fixed - billed_revenue + unbilled_expenses_billable)
            total_revenue = _q2(billed_revenue + unbilled_wip)
            remaining_contract = (
                _q2(project.fixed_price_amount - milestone_billed_or_draft_net)
                if project.fixed_price_amount is not None
                else None
            )
        else:
            unbilled_wip = _q2(unbilled_hours_amount + unbilled_expenses_billable)
            total_revenue = _q2(billed_revenue + draft_billed + unbilled_wip)
            remaining_contract = None

        gl_dim_expenses = await _gl_dimension_expenses(
            db,
            company=company,
            dimension_value_ids=dim_value_ids,
            exclude_transaction_pks=rebill_tx_pks,
        )
        direct_expenses = _q2(rebill_cost_nok + gl_dim_expenses)
        internal_labor_cost = _q2(internal_labor_cost)
        total_cost = _q2(internal_labor_cost + direct_expenses)

        gross_margin = _q2(total_revenue - total_cost)
        gross_margin_pct: Decimal | None = None
        if total_revenue > ZERO:
            gross_margin_pct = _q2((gross_margin / total_revenue) * _HUNDRED)

        budget_hours_remaining = (
            _q2(project.budget_hours - total_hours) if project.budget_hours is not None else None
        )
        budget_nok_remaining = (
            _q2(project.budget_amount_nok - total_cost)
            if project.budget_amount_nok is not None
            else None
        )

        sub_count = len(_descendant_ids(project.id, children_by_parent)) - 1
        results.append(
            ProjectProfitability(
                company_id=company.id,
                project_id=project.id,
                project_code=project.code,
                project_name=project.name,
                party_id=project.party_id,
                party_name=project.party.name if project.party is not None else None,
                billing_type=project.billing_type,
                active=project.active,
                parent_project_id=project.parent_project_id,
                parent_project_code=(
                    project.parent_project.code if project.parent_project is not None else None
                ),
                sub_project_count=sub_count,
                included_project_ids=tuple(scope_ids),
                fixed_price_amount=(
                    _q2(project.fixed_price_amount)
                    if project.fixed_price_amount is not None
                    else None
                ),
                progress_percent=_q2(project.progress_percent),
                budget_hours=(
                    _q2(project.budget_hours) if project.budget_hours is not None else None
                ),
                budget_hours_remaining=budget_hours_remaining,
                budget_amount_nok=(
                    _q2(project.budget_amount_nok)
                    if project.budget_amount_nok is not None
                    else None
                ),
                budget_nok_remaining=budget_nok_remaining,
                total_hours=_q2(total_hours),
                billable_hours=_q2(billable_hours),
                unbilled_hours=_q2(unbilled_hours),
                billed_hours=_q2(billed_hours),
                billed_revenue_nok=billed_revenue,
                draft_billed_nok=draft_billed,
                unbilled_wip_nok=unbilled_wip,
                total_revenue_nok=total_revenue,
                internal_labor_cost_nok=internal_labor_cost,
                rebill_expenses_cost_nok=_q2(rebill_cost_nok),
                gl_dimension_expenses_nok=gl_dim_expenses,
                direct_expenses_nok=direct_expenses,
                total_cost_nok=total_cost,
                gross_margin_nok=gross_margin,
                gross_margin_percent=gross_margin_pct,
                remaining_contract_value_nok=remaining_contract,
                milestone_invoices=tuple(milestone_items),
                total_duration_seconds=total_seconds,
                billable_duration_seconds=billable_seconds,
                unbilled_duration_seconds=unbilled_seconds,
                billed_duration_seconds=billed_seconds,
            )
        )
    return results


async def project_profitability(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    include_subprojects: bool = False,
) -> ProjectProfitability:
    """Compute live profitability, WIP, cost breakdown, and gross margin for one project."""
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    all_projects = list(
        await db.scalars(timer_service._project_query().where(Project.company_id == company.id))
    )
    items = await _compute_profitability_for_projects(
        db,
        company=company,
        target_projects=[project],
        all_company_projects=all_projects,
        include_subprojects=include_subprojects,
    )
    return items[0]


async def list_projects_profitability(
    db: AsyncSession,
    *,
    company: Company,
    active_only: bool = False,
) -> list[ProjectProfitability]:
    """Compute profitability for every project in ``company`` (used by CSV export)."""
    all_projects = list(
        await db.scalars(
            timer_service._project_query()
            .where(Project.company_id == company.id)
            .order_by(Project.active.desc(), Project.code.asc())
        )
    )
    target = [p for p in all_projects if p.active] if active_only else all_projects
    return await _compute_profitability_for_projects(
        db,
        company=company,
        target_projects=target,
        all_company_projects=all_projects,
        include_subprojects=False,
    )


# --- Fixed-price a-konto / milestone draft invoice -----------------------------------


async def bill_fixed_price_milestone(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    percent: Decimal | None = None,
    amount_nok: Decimal | None = None,
    description: str | None = None,
    party_id: int | None = None,
    delivery_date: date | None = None,
    due_date: date | None = None,
    note: str | None = None,
    update_progress: bool = False,
    allow_exceed_contract: bool = False,
) -> MilestoneBilledResult:
    """Create a draft ``a-konto`` milestone invoice for a fixed-price project.

    Caller supplies either ``percent`` (percentage of ``fixed_price_amount``)
    or an explicit ``amount_nok`` ex VAT. Refuses with 422
    :class:`MilestoneExceedsContractError` if the milestone exceeds the
    remaining contract value unless ``allow_exceed_contract=True``.
    """
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    if project.billing_type != ProjectBillingType.FASTPRIS.value:
        raise InvalidTimerDataError(
            "a-konto fakturering kan bare brukes på prosjekter med faktureringstype «fastpris»"
        )
    if project.fixed_price_amount is None or project.fixed_price_amount <= ZERO:
        raise InvalidTimerDataError(
            "fastprisbeløp (fixed_price_amount) må være satt større enn 0 før a-konto fakturering"
        )

    if (percent is None and amount_nok is None) or (percent is not None and amount_nok is not None):
        raise InvalidTimerDataError(
            "oppgi enten prosentandel (percent) eller eksakt beløp i NOK (amount_nok), ikke begge"
        )

    contract_total = _q2(project.fixed_price_amount)
    resolved_percent: Decimal | None
    resolved_amount: Decimal
    if percent is not None:
        checked_pct = timer_service._quantize_2(percent, field="prosentandel")
        if checked_pct <= ZERO or checked_pct > _HUNDRED:
            raise InvalidTimerDataError("prosentandel for a-konto må være mellom 0 og 100")
        resolved_percent = checked_pct
        resolved_amount = _q2(contract_total * checked_pct / _HUNDRED)
        if resolved_amount <= ZERO:
            raise InvalidTimerDataError("beregnet a-konto beløp må være større enn null")
    else:
        assert amount_nok is not None  # noqa: S101 - checked above
        checked_amt = timer_service._quantize_2(amount_nok, field="beløp (NOK)")
        if checked_amt <= ZERO:
            raise InvalidTimerDataError("a-konto beløpet må være større enn null")
        resolved_amount = checked_amt
        pct_calc = _q2(resolved_amount / contract_total * _HUNDRED)
        resolved_percent = pct_calc if ZERO < pct_calc <= _HUNDRED else None

    target_party_id = party_id if party_id is not None else project.party_id
    if target_party_id is None:
        raise ProjectCustomerRequiredError(
            "prosjektet mangler kunde. Velg en kunde på prosjektet eller i forespørselen før "
            "a-konto fakturautkast kan opprettes"
        )
    customer = await timer_service._resolve_customer(db, company, target_party_id)

    current_prof = await project_profitability(db, company=company, project_id=project.id)
    remaining_before = (
        current_prof.remaining_contract_value_nok
        if current_prof.remaining_contract_value_nok is not None
        else contract_total
    )
    if not allow_exceed_contract and resolved_amount > remaining_before:
        raise MilestoneExceedsContractError(
            f"a-konto beløpet ({resolved_amount:.2f} kr) overstiger gjenstående kontraktsverdi "
            f"({remaining_before:.2f} kr). Send allow_exceed_contract=true for å overstyre"
        )

    cleaned_desc = (description or "").strip()
    if not cleaned_desc:
        pct_suffix = f" ({resolved_percent} %)" if resolved_percent is not None else ""
        cleaned_desc = f"A-konto fakturering {project.name}{pct_suffix}"
    cleaned_desc = cleaned_desc[:500]

    resolved_note = (
        note.strip()
        if note is not None and note.strip()
        else f"A-konto fastprisprosjekt {project.code}: {project.name}"
    )[:1000]

    document = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer.id,
        delivery_date=delivery_date,
        delivery_place=customer.city or company.city,
        due_date=due_date,
        project_reference=project.code[:128],
        note=resolved_note,
        lines=[
            faktura_service.LineInput(
                description=cleaned_desc,
                quantity=Decimal("1"),
                unit_code="EA",
                unit_price=resolved_amount,
                tax_code=project.default_tax_code,
            )
        ],
    )

    milestone = ProjectMilestoneInvoice(
        company_id=company.id,
        project_id=project.id,
        sales_document_id=document.id,
        description=cleaned_desc,
        percent_billed=resolved_percent,
        amount_nok=resolved_amount,
        created_by_user_id=user.id,
    )
    db.add(milestone)

    remaining_after = _q2(remaining_before - resolved_amount)
    if update_progress:
        already_billed_after = contract_total - remaining_after
        new_progress = min(
            _HUNDRED, max(ZERO, _q2(already_billed_after / contract_total * _HUNDRED))
        )
        project.progress_percent = new_progress

    await db.flush()
    doc_totals = faktura_totals.totals(document)
    return MilestoneBilledResult(
        company_id=company.id,
        project_id=project.id,
        project_code=project.code,
        project_name=project.name,
        milestone_id=milestone.id,
        document_id=document.id,
        status=document.status.value,
        buyer_name=document.buyer_name,
        description=cleaned_desc,
        percent_billed=resolved_percent,
        net_total=doc_totals.tax_exclusive,
        vat_total=doc_totals.tax_total,
        gross_total=doc_totals.payable,
        remaining_contract_value_nok=remaining_after,
        progress_percent=_q2(project.progress_percent),
    )


# --- Norwegian Excel CSV export ------------------------------------------------------


def render_project_profitability_csv(
    company: Company,
    rows: Sequence[ProjectProfitability],
    *,
    as_of: date | None = None,
) -> bytes:
    """Render project profitability report as Norwegian Excel CSV (UTF-8 BOM, ``;``, ``,``)."""
    report_date = as_of or utc_now().date()
    csv_rows = _company_header(
        company,
        "Prosjektlønnsomhet (prosjektregnskap)",
        f"Per {_fmt_date(report_date)}",
    )
    csv_rows.append(
        [
            "Kode",
            "Prosjekt",
            "Kunde",
            "Faktureringstype",
            "Status",
            "Fastpris (NOK)",
            "Fremdrift (%)",
            "Timer totalt",
            "Fakturerbare timer",
            "Fakturerte timer",
            "Ufakturerte timer",
            "Fakturert inntekt (NOK)",
            "Utkast faktura (NOK)",
            "Opptjent ikke fakturert / WIP (NOK)",
            "Total inntekt (NOK)",
            "Intern lønnskostnad (NOK)",
            "Direkte kostnader (NOK)",
            "Sum kostnader (NOK)",
            "Dekningsbidrag (NOK)",
            "Dekningsgrad (%)",
            "Kostnadsbudsjett (NOK)",
            "Gjenstående budsjett (NOK)",
        ]
    )

    sum_total_s = 0
    sum_billable_s = 0
    sum_billed_s = 0
    sum_unbilled_s = 0
    sum_billed_rev = ZERO
    sum_draft_rev = ZERO
    sum_wip = ZERO
    sum_total_rev = ZERO
    sum_labor = ZERO
    sum_direct = ZERO
    sum_total_cost = ZERO
    sum_margin = ZERO

    for item in rows:
        sum_total_s += item.total_duration_seconds
        sum_billable_s += item.billable_duration_seconds
        sum_billed_s += item.billed_duration_seconds
        sum_unbilled_s += item.unbilled_duration_seconds
        sum_billed_rev += item.billed_revenue_nok
        sum_draft_rev += item.draft_billed_nok
        sum_wip += item.unbilled_wip_nok
        sum_total_rev += item.total_revenue_nok
        sum_labor += item.internal_labor_cost_nok
        sum_direct += item.direct_expenses_nok
        sum_total_cost += item.total_cost_nok
        sum_margin += item.gross_margin_nok

        billing_label = (
            "Fastpris" if item.billing_type == ProjectBillingType.FASTPRIS.value else "Timepris"
        )
        csv_rows.append(
            [
                _safe_text(item.project_code),
                _safe_text(item.project_name),
                _safe_text(item.party_name),
                billing_label,
                "Aktiv" if item.active else "Deaktivert",
                _fmt_amount(item.fixed_price_amount),
                _fmt_amount(item.progress_percent),
                _fmt_amount(item.total_hours),
                _fmt_amount(item.billable_hours),
                _fmt_amount(item.billed_hours),
                _fmt_amount(item.unbilled_hours),
                _fmt_amount(item.billed_revenue_nok),
                _fmt_amount(item.draft_billed_nok),
                _fmt_amount(item.unbilled_wip_nok),
                _fmt_amount(item.total_revenue_nok),
                _fmt_amount(item.internal_labor_cost_nok),
                _fmt_amount(item.direct_expenses_nok),
                _fmt_amount(item.total_cost_nok),
                _fmt_amount(item.gross_margin_nok),
                _fmt_amount(item.gross_margin_percent),
                _fmt_amount(item.budget_amount_nok),
                _fmt_amount(item.budget_nok_remaining),
            ]
        )

    sum_hours = seconds_to_hours_2dp(sum_total_s)
    sum_billable = seconds_to_hours_2dp(sum_billable_s)
    sum_billed_h = seconds_to_hours_2dp(sum_billed_s)
    sum_unbilled_h = seconds_to_hours_2dp(sum_unbilled_s)
    total_margin_pct = _q2(sum_margin / sum_total_rev * _HUNDRED) if sum_total_rev > ZERO else None
    csv_rows.append([])
    csv_rows.append(
        [
            "SUM",
            "Totalt alle prosjekter",
            "",
            "",
            "",
            "",
            "",
            _fmt_amount(sum_hours),
            _fmt_amount(sum_billable),
            _fmt_amount(sum_billed_h),
            _fmt_amount(sum_unbilled_h),
            _fmt_amount(sum_billed_rev),
            _fmt_amount(sum_draft_rev),
            _fmt_amount(sum_wip),
            _fmt_amount(sum_total_rev),
            _fmt_amount(sum_labor),
            _fmt_amount(sum_direct),
            _fmt_amount(sum_total_cost),
            _fmt_amount(sum_margin),
            _fmt_amount(total_margin_pct),
            "",
            "",
        ]
    )
    return _encode_csv(csv_rows)
