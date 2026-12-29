"""Budget CRUD operations, view building, and prior-year seeding."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.budsjett.errors import (
    BudgetNotFoundError,
    InvalidBudgetError,
    NoPriorYearDataError,
)
from myntos.domain.budsjett.models import (
    DEFAULT_SCENARIO,
    Budget,
    BudgetKind,
    BudgetLine,
    make_scope_key,
)
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.models import Company

from ._common import (
    _GROUP_META,
    _GROUP_ORDER,
    _HUNDRED,
    MAX_ADJUSTMENT_PERCENT,
    MIN_ADJUSTMENT_PERCENT,
    ZERO,
    BudgetAccountRow,
    BudgetLineInput,
    BudgetSummaryItem,
    BudgetView,
    EligibleAccount,
    _fallback_account_type,
    _is_positive_bucket,
    _money,
    _require_finite,
    _require_year,
    _side_for_type,
    clean_scenario,
    groups_for_kind,
    split_annual_amount,
)
from .actuals import (
    _actuals_by_account_month,
    _dimension_labels,
    _validate_dimension_value,
    eligible_accounts,
)


async def _load_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
    for_update: bool = False,
) -> Budget | None:
    scope = make_scope_key(clean_scenario(scenario), budget_kind, dimension_value_id)
    stmt = (
        select(Budget)
        .where(
            Budget.company_id == company.id,
            Budget.financial_year == year,
            Budget.scope_key == scope,
        )
        .options(selectinload(Budget.lines))
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


def _to_budget_view(
    budget: Budget,
    accounts: Sequence[EligibleAccount],
    *,
    dimension_label: str | None = None,
) -> BudgetView:
    kind = BudgetKind(budget.budget_kind)
    by_number = {a.account_number: a for a in accounts}
    per_account: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for line in budget.lines:
        if 1 <= line.month <= 12:
            per_account[line.account_number][line.month - 1] = _money(line.amount)

    rows: list[BudgetAccountRow] = []
    m_inc = [ZERO] * 12
    m_cost = [ZERO] * 12
    for acc_no in sorted(per_account):
        months = per_account[acc_no]
        meta = by_number.get(acc_no)
        if meta is not None:
            desc = meta.description
            side = meta.side
            g_key = meta.group_key
            g_label = meta.group_label
        else:
            acc_type = _fallback_account_type(acc_no)
            side = _side_for_type(acc_type)
            group = ledger_report.group_of(acc_no, acc_type)
            desc = acc_no
            g_key = group.key
            g_label = group.label
        total = months[11] if kind is BudgetKind.BALANSE else _money(sum(months, ZERO))
        positive_bucket = _is_positive_bucket(kind, side, g_key)
        for idx in range(12):
            if positive_bucket:
                m_inc[idx] = _money(m_inc[idx] + months[idx])
            else:
                m_cost[idx] = _money(m_cost[idx] + months[idx])
        rows.append(
            BudgetAccountRow(
                account_number=acc_no,
                description=desc,
                side=side,
                group_key=g_key,
                group_label=g_label,
                months=tuple(months),
                annual_total=total,
            )
        )

    rows.sort(key=lambda r: (_GROUP_ORDER.get(r.group_key, 99), r.account_number))
    m_res = [_money(m_inc[i] - m_cost[i]) for i in range(12)]
    if kind is BudgetKind.BALANSE:
        tot_inc = m_inc[11]
        tot_cost = m_cost[11]
    else:
        tot_inc = _money(sum(m_inc, ZERO))
        tot_cost = _money(sum(m_cost, ZERO))
    return BudgetView(
        id=budget.id,
        year=budget.financial_year,
        scenario=budget.scenario,
        budget_kind=kind,
        dimension_value_id=budget.dimension_value_id,
        dimension_label=dimension_label,
        name=budget.name or f"Budsjett {budget.financial_year}",
        notes=budget.notes,
        created_at=budget.created_at,
        updated_at=budget.updated_at,
        rows=tuple(rows),
        monthly_inntekter=tuple(m_inc),
        monthly_kostnader=tuple(m_cost),
        monthly_resultat=tuple(m_res),
        total_inntekter=tot_inc,
        total_kostnader=tot_cost,
        total_resultat=_money(tot_inc - tot_cost),
        eligible_accounts=tuple(accounts),
    )


async def list_budgets(
    db: AsyncSession,
    *,
    company: Company,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
) -> tuple[list[BudgetSummaryItem], list[EligibleAccount]]:
    """Return every budget saved for ``company`` plus eligible accounts for ``budget_kind``."""
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    all_accounts = await eligible_accounts(db, company=company, budget_kind=BudgetKind.LIKVIDITET)
    by_number = {a.account_number: a for a in all_accounts}
    budgets = list(
        await db.scalars(
            select(Budget)
            .where(Budget.company_id == company.id)
            .options(selectinload(Budget.lines))
            .order_by(
                Budget.financial_year.desc(),
                Budget.budget_kind.asc(),
                Budget.scenario.asc(),
                Budget.id.asc(),
            )
        )
    )
    dim_labels = await _dimension_labels(db, company, [b.dimension_value_id for b in budgets])
    items: list[BudgetSummaryItem] = []
    for b in budgets:
        kind = BudgetKind(b.budget_kind)
        m_inc = [ZERO] * 12
        m_cost = [ZERO] * 12
        accts: set[str] = set()
        for line in b.lines:
            accts.add(line.account_number)
            if not (1 <= line.month <= 12):
                continue
            meta = by_number.get(line.account_number)
            if meta is not None:
                side = meta.side
                g_key = meta.group_key
            else:
                acc_type = _fallback_account_type(line.account_number)
                side = _side_for_type(acc_type)
                g_key = ledger_report.group_of(line.account_number, acc_type).key
            if _is_positive_bucket(kind, side, g_key):
                m_inc[line.month - 1] += line.amount
            else:
                m_cost[line.month - 1] += line.amount
        if kind is BudgetKind.BALANSE:
            inc = _money(m_inc[11])
            cost = _money(m_cost[11])
        else:
            inc = _money(sum(m_inc, ZERO))
            cost = _money(sum(m_cost, ZERO))
        items.append(
            BudgetSummaryItem(
                id=b.id,
                year=b.financial_year,
                scenario=b.scenario,
                budget_kind=kind,
                dimension_value_id=b.dimension_value_id,
                dimension_label=(
                    dim_labels.get(b.dimension_value_id)
                    if b.dimension_value_id is not None
                    else None
                ),
                name=b.name or f"Budsjett {b.financial_year}",
                notes=b.notes,
                inntekter=inc,
                kostnader=cost,
                resultat=_money(inc - cost),
                account_count=len(accts),
                updated_at=b.updated_at,
            )
        )
    return items, accounts


async def get_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetView:
    """Return one company's budget for ``(year, scenario, budget_kind, dimension)`` or 404."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    dim_id, dim_label = await _validate_dimension_value(db, company, dimension_value_id)
    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year} ({clean_scen})")
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    return _to_budget_view(budget, accounts, dimension_label=dim_label)


def _resolve_target_account(
    item: BudgetLineInput,
    by_number: dict[str, EligibleAccount],
    by_group: dict[str, list[EligibleAccount]],
    budget_kind: BudgetKind,
) -> str:
    allowed_group_keys = {k for k, _, _, _ in groups_for_kind(budget_kind)}
    if item.account_number:
        acc_no = item.account_number.strip()
        if acc_no not in by_number:
            if budget_kind is BudgetKind.RESULTAT:
                raise InvalidBudgetError(
                    f"Konto {acc_no} finnes ikke som resultat- eller kostnadskonto (3000-8299) "
                    "i selskapets kontoplan."
                )
            if budget_kind is BudgetKind.BALANSE:
                raise InvalidBudgetError(
                    f"Konto {acc_no} finnes ikke som balansekonto (1000-2999) "
                    "i selskapets kontoplan."
                )
            raise InvalidBudgetError(
                f"Konto {acc_no} finnes ikke som tillatt konto (1000-8299) i selskapets kontoplan."
            )
        return acc_no
    if item.group_key:
        group_key = item.group_key.strip()
        if group_key not in allowed_group_keys or group_key not in _GROUP_META:
            raise InvalidBudgetError(
                f"ukjent kontogruppe for {budget_kind.value}-budsjett: «{group_key}»"
            )
        candidates = by_group.get(group_key, [])
        if not candidates:
            raise InvalidBudgetError(
                f"selskapets kontoplan har ingen kontoer i gruppen «{group_key}»"
            )
        active = [a for a in candidates if a.is_active] or candidates
        preferred = _GROUP_META[group_key][2]
        active_by_no = {a.account_number: a for a in active}
        for pref in preferred:
            if pref in active_by_no:
                return pref
        return active[0].account_number
    raise InvalidBudgetError("hver budsjettlinje må oppgi enten kontonummer eller kontogruppe")


async def upsert_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    name: str | None,
    notes: str | None,
    lines: Sequence[BudgetLineInput],
    user_id: int | None,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetView:
    """Create or replace a budget for ``(company, year, scenario, budget_kind, dimension)``."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    # Lock Company BEFORE validating dimension_value_id so concurrent
    # dimensions.delete_value / delete_dimension (which also lock Company)
    # serialize with budget creation and never orphan Budget.dimension_value_id.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    dim_id, dim_label = await _validate_dimension_value(db, company, dimension_value_id)
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    by_number = {a.account_number: a for a in accounts}
    by_group: dict[str, list[EligibleAccount]] = defaultdict(list)
    for acc in accounts:
        by_group[acc.group_key].append(acc)

    normalized: dict[str, list[Decimal]] = {}
    for item in lines:
        acc_no = _resolve_target_account(item, by_number, by_group, budget_kind)
        if acc_no in normalized:
            raise InvalidBudgetError(f"konto {acc_no} er oppgitt mer enn en gang i budsjettet")
        if item.months is not None and item.annual_amount is not None:
            raise InvalidBudgetError(
                f"konto {acc_no} kan ikke ha både månedsbeløp og årsbeløp samtidig"
            )
        if item.annual_amount is not None:
            if budget_kind is BudgetKind.BALANSE:
                # For balance-sheet budgets, an annual balance target applies as ending balance
                # across all 12 months unless specific monthly ending balances are given.
                val = _money(_require_finite(item.annual_amount, "arsbelop"))
                month_values = [val] * 12
            else:
                month_values = split_annual_amount(item.annual_amount)
        elif item.months is not None:
            month_values = [ZERO] * 12
            for month_num, raw_amt in item.months.items():
                if not (1 <= month_num <= 12):
                    raise InvalidBudgetError(f"ugyldig måned {month_num} på konto {acc_no}")
                amt = _money(
                    _require_finite(raw_amt, f"beløp for konto {acc_no} måned {month_num}")
                )
                month_values[month_num - 1] = amt
        else:
            month_values = [ZERO] * 12

        if any(v != ZERO for v in month_values):
            normalized[acc_no] = month_values

    if (name is not None and "\x00" in name) or (notes is not None and "\x00" in notes):
        raise InvalidBudgetError("feltet inneholder ugyldige tegn")
    default_title = (
        f"Budsjett {year}"
        if clean_scen == DEFAULT_SCENARIO and budget_kind is BudgetKind.RESULTAT
        else f"{clean_scen} {year}"
    )
    clean_name = (name or "").strip()[:120] or default_title
    clean_notes = notes.strip()[:2000] if isinstance(notes, str) and notes.strip() else None
    scope = make_scope_key(clean_scen, budget_kind, dim_id)
    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
        for_update=True,
    )
    if budget is None:
        new_budget = Budget(
            company_id=company.id,
            financial_year=year,
            scenario=clean_scen,
            budget_kind=budget_kind.value,
            dimension_value_id=dim_id,
            scope_key=scope,
            name=clean_name,
            notes=clean_notes,
            created_by_user_id=user_id,
            lines=[],
        )
        try:
            async with db.begin_nested():
                db.add(new_budget)
                await db.flush()
            budget = new_budget
        except IntegrityError:
            budget = await _load_budget(
                db,
                company=company,
                year=year,
                scenario=clean_scen,
                budget_kind=budget_kind,
                dimension_value_id=dim_id,
                for_update=True,
            )
            if budget is None:
                raise
            budget.name = clean_name
            budget.notes = clean_notes
            budget.updated_at = utc_now()
            await db.execute(
                delete(BudgetLine).where(
                    BudgetLine.budget_id == budget.id, BudgetLine.company_id == company.id
                )
            )
            await db.flush()
    else:
        budget.name = clean_name
        budget.notes = clean_notes
        budget.updated_at = utc_now()
        await db.execute(
            delete(BudgetLine).where(
                BudgetLine.budget_id == budget.id, BudgetLine.company_id == company.id
            )
        )
        await db.flush()

    new_lines: list[BudgetLine] = []
    for acc_no in sorted(normalized):
        for month_idx, amt in enumerate(normalized[acc_no], start=1):
            if amt == ZERO:
                continue
            new_lines.append(
                BudgetLine(
                    budget_id=budget.id,
                    company_id=company.id,
                    account_number=acc_no,
                    month=month_idx,
                    amount=amt,
                )
            )
    db.add_all(new_lines)
    await db.flush()
    await db.refresh(budget, attribute_names=["lines", "created_at", "updated_at"])
    return _to_budget_view(budget, accounts, dimension_label=dim_label)


async def delete_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> None:
    """Delete one scoped budget or raise ``BudgetNotFoundError``."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    dim_id, _ = await _validate_dimension_value(db, company, dimension_value_id)
    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
        for_update=True,
    )
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year} ({clean_scen})")
    await db.delete(budget)
    await db.flush()


async def copy_from_prior_year(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    adjustment_percent: Decimal = ZERO,
    name: str | None = None,
    notes: str | None = None,
    user_id: int | None = None,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetView:
    """Seed ``year``'s budget from ``year - 1`` ledger actuals, adjusted by percent."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    if (name is not None and "\x00" in name) or (notes is not None and "\x00" in notes):
        raise InvalidBudgetError("feltet inneholder ugyldige tegn")
    dim_id, _ = await _validate_dimension_value(db, company, dimension_value_id)
    adj = _require_finite(adjustment_percent, "justering_prosent")
    if adj < MIN_ADJUSTMENT_PERCENT or adj > MAX_ADJUSTMENT_PERCENT:
        raise InvalidBudgetError("justering i prosent må være mellom -100 og 1000")

    prior_year = year - 1
    prior_actuals, _ = await _actuals_by_account_month(
        db,
        company=company,
        year=prior_year,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    factor = (_HUNDRED + adj) / _HUNDRED

    line_inputs: list[BudgetLineInput] = []
    for acc_no, monthly in sorted(prior_actuals.items()):
        adjusted = {idx + 1: _money(val * factor) for idx, val in enumerate(monthly) if val != ZERO}
        if any(v != ZERO for v in adjusted.values()):
            line_inputs.append(BudgetLineInput(account_number=acc_no, months=adjusted))

    if not line_inputs:
        raise NoPriorYearDataError(
            f"Det finnes ingen bokførte tall for valgt budsjettype/dimensjon i {prior_year} "
            "å kopiere fra."
        )

    existing = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    default_name = (existing.name if existing is not None else "") or (
        f"Budsjett {year}" if clean_scen == DEFAULT_SCENARIO else f"{clean_scen} {year}"
    )
    adj_text = f" ({'+' if adj > 0 else ''}{adj.normalize()} %)" if adj != ZERO else ""
    default_notes = (
        notes
        if notes is not None
        else (
            existing.notes
            if existing is not None and existing.notes
            else f"Kopiert fra regnskapet for {prior_year}{adj_text}."
        )
    )
    return await upsert_budget(
        db,
        company=company,
        year=year,
        name=name or default_name,
        notes=default_notes,
        lines=line_inputs,
        user_id=user_id,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
