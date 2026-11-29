"""Budget operations: CRUD, prior-year seeding, and budget vs. actual variance.

Actuals are read straight from the ledger with the exact same scope and sign
convention as ``/analyse/`` (:mod:`myntos.domain.analyse.figures`):

- Posted vouchers (``Transaction.posted_at IS NOT NULL``)
- All journals except ``IB`` (opening balance) and ``AVS`` (year-end closing)
- Accounts of type ``inntekt`` (credit minus debit) and ``kostnad`` (debit
  minus credit)
- Excluding NS 4102 groups ``skattekostnad`` and ``disponering`` (accounts
  83-89) so a SAF-T ``IMPORT`` closing voucher never turns tax or equity
  allocations into operating costs.
- Grouped by the calendar month of ``Transaction.transaction_date``.

All money is :class:`~decimal.Decimal` end to end. Annual amounts split across
12 months put any øre remainder on December so ``sum(months) == annual`` to
the exact øre.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.analyse.charts import Chart, ChartAxis, ChartSeries, ChartSource
from myntos.domain.budsjett.errors import (
    BudgetNotFoundError,
    InvalidBudgetError,
    NoPriorYearDataError,
)
from myntos.domain.budsjett.models import Budget, BudgetLine
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_PCT = Decimal("0.1")
_HUNDRED = Decimal("100")
_TWELVE = Decimal("12")
_OSLO = ZoneInfo("Europe/Oslo")

#: Groups excluded from operating budgets (after result before tax).
_AFTER_THE_RESULT = frozenset({"skattekostnad", "disponering"})

#: Canonical NS 4102 P&L group order, labels, side, and default representative
#: account numbers when a caller submits a budget line by group key alone.
PL_GROUPS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("salgsinntekter", "Salgsinntekter", "inntekt", ("3000", "3100", "3200")),
    ("andre_driftsinntekter", "Andre driftsinntekter", "inntekt", ("3900", "3400", "3600")),
    ("varekostnad", "Varekostnad", "kostnad", ("4000", "4300", "4500")),
    ("lonnskostnad", "Lønnskostnad", "kostnad", ("5000", "5400", "5900")),
    ("avskrivninger", "Avskrivninger", "kostnad", ("6000", "6010")),
    ("andre_driftskostnader", "Andre driftskostnader", "kostnad", ("6800", "6300", "6900", "7700")),
    ("finansinntekter", "Finansinntekter", "inntekt", ("8050", "8060", "8000")),
    ("finanskostnader", "Finanskostnader", "kostnad", ("8150", "8160", "8100")),
)
_GROUP_META: dict[str, tuple[str, str, tuple[str, ...]]] = {
    key: (label, side, preferred) for key, label, side, preferred in PL_GROUPS
}
_GROUP_ORDER: dict[str, int] = {key: idx for idx, (key, _, _, _) in enumerate(PL_GROUPS)}

MIN_ADJUSTMENT_PERCENT = Decimal("-100")
MAX_ADJUSTMENT_PERCENT = Decimal("1000")


def today_in_norway() -> date:
    return utc_now().astimezone(_OSLO).date()


def _money(value: Decimal) -> Decimal:
    return value.quantize(_ORE, rounding=ROUND_HALF_UP)


def _require_year(year: int) -> None:
    if not (2000 <= year <= 2100):
        raise InvalidBudgetError(f"ugyldig regnskapsår: {year}")


def _require_finite(value: Decimal, field_name: str) -> Decimal:
    if not value.is_finite():
        raise InvalidBudgetError(f"{field_name} må være et gyldig tall")
    return value


def split_annual_amount(annual: Decimal) -> list[Decimal]:
    """Split an annual amount evenly across 12 months with exact øre remainder in December."""
    total = _money(_require_finite(annual, "arsbelop"))
    monthly = (total / _TWELVE).quantize(_ORE, rounding=ROUND_HALF_UP)
    december = _money(total - monthly * 11)
    return [monthly] * 11 + [december]


# --- Views --------------------------------------------------------------------------


@dataclass(frozen=True)
class EligibleAccount:
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    is_active: bool


@dataclass(frozen=True)
class BudgetSummaryItem:
    year: int
    name: str
    notes: str | None
    inntekter: Decimal
    kostnader: Decimal
    resultat: Decimal
    account_count: int
    updated_at: datetime


@dataclass(frozen=True)
class BudgetAccountRow:
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    months: tuple[Decimal, ...]  # length 12, Jan..Dec
    annual_total: Decimal


@dataclass(frozen=True)
class BudgetView:
    year: int
    name: str
    notes: str | None
    created_at: datetime
    updated_at: datetime
    rows: tuple[BudgetAccountRow, ...]
    monthly_inntekter: tuple[Decimal, ...]
    monthly_kostnader: tuple[Decimal, ...]
    monthly_resultat: tuple[Decimal, ...]
    total_inntekter: Decimal
    total_kostnader: Decimal
    total_resultat: Decimal
    eligible_accounts: tuple[EligibleAccount, ...]


@dataclass(frozen=True)
class BudgetLineInput:
    """One budgeted account (or NS 4102 group) with either 12 monthly amounts or an annual total."""

    account_number: str | None = None
    group_key: str | None = None
    months: dict[int, Decimal] | None = None
    annual_amount: Decimal | None = None


@dataclass(frozen=True)
class VarianceFigure:
    budsjett: Decimal
    regnskap: Decimal
    avvik_kr: Decimal
    avvik_prosent: Decimal | None
    gunstig: bool


@dataclass(frozen=True)
class VarianceTotals:
    inntekter: VarianceFigure
    kostnader: VarianceFigure
    resultat: VarianceFigure


@dataclass(frozen=True)
class MonthlyVariance:
    month: int
    label: str  # YYYY-MM
    inntekter: VarianceFigure
    kostnader: VarianceFigure
    resultat: VarianceFigure


@dataclass(frozen=True)
class AccountVariance:
    account_number: str
    description: str
    side: str
    group_key: str
    ytd: VarianceFigure
    ar: VarianceFigure
    months: tuple[VarianceFigure, ...]  # length 12


@dataclass(frozen=True)
class GroupVariance:
    key: str
    label: str
    side: str
    ytd: VarianceFigure
    ar: VarianceFigure
    months: tuple[VarianceFigure, ...]  # length 12
    accounts: tuple[AccountVariance, ...]


@dataclass(frozen=True)
class BudgetComparison:
    year: int
    name: str
    notes: str | None
    ytd_month: int  # 0..12
    ytd: VarianceTotals
    ar: VarianceTotals
    months: tuple[MonthlyVariance, ...]
    groups: tuple[GroupVariance, ...]
    charts: tuple[Chart, Chart]


# --- Ledger queries -----------------------------------------------------------------


async def eligible_accounts(db: AsyncSession, *, company: Company) -> list[EligibleAccount]:
    """Company's P&L accounts (inntekt/kostnad, excluding 83-89) ordered by NS 4102 group."""
    accounts = list(
        await db.scalars(
            select(Account)
            .where(
                Account.company_id == company.id,
                Account.account_type.in_((AccountType.INNTEKT, AccountType.KOSTNAD)),
            )
            .order_by(Account.account_number)
        )
    )
    result: list[EligibleAccount] = []
    for account in accounts:
        group = ledger_report.group_of(account.account_number, account.account_type)
        if group.key in _AFTER_THE_RESULT:
            continue
        side = "inntekt" if account.account_type is AccountType.INNTEKT else "kostnad"
        result.append(
            EligibleAccount(
                account_number=account.account_number,
                description=account.description,
                side=side,
                group_key=group.key,
                group_label=group.label,
                is_active=account.is_active,
            )
        )
    return result


async def _actuals_by_account_month(
    db: AsyncSession, *, company: Company, year: int
) -> tuple[dict[str, list[Decimal]], dict[str, EligibleAccount]]:
    """Actual monthly income/costs for ``year`` in ``company`` (excluding IB/AVS/83-89)."""
    accounts = await eligible_accounts(db, company=company)
    by_number = {a.account_number: a for a in accounts}
    if not by_number:
        return {}, {}

    start = date(year, 1, 1)
    end = date(year, 12, 31)
    month_col = extract("month", Transaction.transaction_date)

    rows = await db.execute(
        select(
            Account.account_number,
            Account.account_type,
            month_col,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Account.account_number.in_(tuple(by_number)),
            Transaction.posted_at.is_not(None),
            Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
            Transaction.transaction_date >= start,
            Transaction.transaction_date <= end,
        )
        .group_by(Account.account_number, Account.account_type, month_col)
    )
    actuals: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for acc_no, acc_type, m_raw, debit_raw, credit_raw in rows:
        m = int(m_raw)
        if not (1 <= m <= 12):
            continue
        debit = Decimal(str(debit_raw))
        credit = Decimal(str(credit_raw))
        amount = (credit - debit) if acc_type is AccountType.INNTEKT else (debit - credit)
        actuals[str(acc_no)][m - 1] = _money(actuals[str(acc_no)][m - 1] + amount)
    return dict(actuals), by_number


# --- CRUD & seeding -----------------------------------------------------------------


async def _load_budget(db: AsyncSession, *, company: Company, year: int) -> Budget | None:
    result = await db.execute(
        select(Budget)
        .where(Budget.company_id == company.id, Budget.financial_year == year)
        .options(selectinload(Budget.lines))
    )
    return result.scalar_one_or_none()


def _to_budget_view(budget: Budget, accounts: Sequence[EligibleAccount]) -> BudgetView:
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
            side = "inntekt" if acc_no.startswith("3") else "kostnad"
            group = ledger_report.group_of(
                acc_no, AccountType.INNTEKT if side == "inntekt" else AccountType.KOSTNAD
            )
            desc = acc_no
            g_key = group.key
            g_label = group.label
        total = _money(sum(months, ZERO))
        for idx in range(12):
            if side == "inntekt":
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
    tot_inc = _money(sum(m_inc, ZERO))
    tot_cost = _money(sum(m_cost, ZERO))
    return BudgetView(
        year=budget.financial_year,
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
    db: AsyncSession, *, company: Company
) -> tuple[list[BudgetSummaryItem], list[EligibleAccount]]:
    """Return every budget saved for ``company`` (newest year first) plus eligible accounts."""
    accounts = await eligible_accounts(db, company=company)
    by_number = {a.account_number: a for a in accounts}
    budgets = list(
        await db.scalars(
            select(Budget)
            .where(Budget.company_id == company.id)
            .options(selectinload(Budget.lines))
            .order_by(Budget.financial_year.desc())
        )
    )
    items: list[BudgetSummaryItem] = []
    for b in budgets:
        inc = ZERO
        cost = ZERO
        accts: set[str] = set()
        for line in b.lines:
            accts.add(line.account_number)
            meta = by_number.get(line.account_number)
            side = (
                meta.side
                if meta is not None
                else ("inntekt" if line.account_number.startswith("3") else "kostnad")
            )
            if side == "inntekt":
                inc += line.amount
            else:
                cost += line.amount
        inc = _money(inc)
        cost = _money(cost)
        items.append(
            BudgetSummaryItem(
                year=b.financial_year,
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


async def get_budget(db: AsyncSession, *, company: Company, year: int) -> BudgetView:
    """Return one company's budget for ``year``, or raise ``BudgetNotFoundError``."""
    _require_year(year)
    budget = await _load_budget(db, company=company, year=year)
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year}")
    accounts = await eligible_accounts(db, company=company)
    return _to_budget_view(budget, accounts)


def _resolve_target_account(
    item: BudgetLineInput,
    by_number: dict[str, EligibleAccount],
    by_group: dict[str, list[EligibleAccount]],
) -> str:
    if item.account_number:
        acc_no = item.account_number.strip()
        if acc_no not in by_number:
            raise InvalidBudgetError(
                f"Konto {acc_no} finnes ikke som resultat- eller kostnadskonto (3000-8299) "
                "i selskapets kontoplan."
            )
        return acc_no
    if item.group_key:
        group_key = item.group_key.strip()
        if group_key not in _GROUP_META:
            raise InvalidBudgetError(f"ukjent kontogruppe for budsjett: «{group_key}»")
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
) -> BudgetView:
    """Create or replace ``company``'s budget for ``year``."""
    _require_year(year)
    accounts = await eligible_accounts(db, company=company)
    by_number = {a.account_number: a for a in accounts}
    by_group: dict[str, list[EligibleAccount]] = defaultdict(list)
    for acc in accounts:
        by_group[acc.group_key].append(acc)

    normalized: dict[str, list[Decimal]] = {}
    for item in lines:
        acc_no = _resolve_target_account(item, by_number, by_group)
        if acc_no in normalized:
            raise InvalidBudgetError(f"konto {acc_no} er oppgitt mer enn en gang i budsjettet")
        if item.months is not None and item.annual_amount is not None:
            raise InvalidBudgetError(
                f"konto {acc_no} kan ikke ha både månedsbeløp og årsbeløp samtidig"
            )
        if item.annual_amount is not None:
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

    clean_name = (name or "").strip()[:120] or f"Budsjett {year}"
    clean_notes = notes.strip()[:2000] if isinstance(notes, str) and notes.strip() else None

    budget = await _load_budget(db, company=company, year=year)
    if budget is None:
        budget = Budget(
            company_id=company.id,
            financial_year=year,
            name=clean_name,
            notes=clean_notes,
            created_by_user_id=user_id,
            lines=[],
        )
        db.add(budget)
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
    return _to_budget_view(budget, accounts)


async def delete_budget(db: AsyncSession, *, company: Company, year: int) -> None:
    """Delete ``company``'s budget for ``year``, or raise ``BudgetNotFoundError``."""
    _require_year(year)
    budget = await _load_budget(db, company=company, year=year)
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year}")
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
) -> BudgetView:
    """Seed ``year``'s budget from ``year - 1`` ledger actuals, adjusted by percent."""
    _require_year(year)
    adj = _require_finite(adjustment_percent, "justering_prosent")
    if adj < MIN_ADJUSTMENT_PERCENT or adj > MAX_ADJUSTMENT_PERCENT:
        raise InvalidBudgetError("justering i prosent må være mellom -100 og 1000")

    prior_year = year - 1
    prior_actuals, _ = await _actuals_by_account_month(db, company=company, year=prior_year)
    factor = (_HUNDRED + adj) / _HUNDRED

    line_inputs: list[BudgetLineInput] = []
    for acc_no, monthly in sorted(prior_actuals.items()):
        adjusted = {idx + 1: _money(val * factor) for idx, val in enumerate(monthly) if val != ZERO}
        if any(v != ZERO for v in adjusted.values()):
            line_inputs.append(BudgetLineInput(account_number=acc_no, months=adjusted))

    if not line_inputs:
        raise NoPriorYearDataError(
            f"Det finnes ingen bokførte inntekter eller kostnader i {prior_year} å kopiere fra."
        )

    existing = await _load_budget(db, company=company, year=year)
    default_name = (existing.name if existing is not None else "") or f"Budsjett {year}"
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
    )


# --- Variance comparison & charts ---------------------------------------------------


def _variance(budsjett: Decimal, regnskap: Decimal, *, cost_side: bool) -> VarianceFigure:
    b = _money(budsjett)
    r = _money(regnskap)
    diff = _money(r - b)
    pct = ((diff / abs(b)) * _HUNDRED).quantize(_PCT, rounding=ROUND_HALF_UP) if b != ZERO else None
    favorable = (diff <= ZERO) if cost_side else (diff >= ZERO)
    return VarianceFigure(
        budsjett=b,
        regnskap=r,
        avvik_kr=diff,
        avvik_prosent=pct,
        gunstig=favorable,
    )


def _variance_totals(
    b_inc: Decimal, r_inc: Decimal, b_cost: Decimal, r_cost: Decimal
) -> VarianceTotals:
    return VarianceTotals(
        inntekter=_variance(b_inc, r_inc, cost_side=False),
        kostnader=_variance(b_cost, r_cost, cost_side=True),
        resultat=_variance(_money(b_inc - b_cost), _money(r_inc - r_cost), cost_side=False),
    )


def _build_charts(year: int, months: Sequence[MonthlyVariance]) -> tuple[Chart, Chart]:
    """Two Chart specs rendered natively by ``frontend/src/lib/charts.ts``."""
    axis = ChartAxis(kind="maned", labels=[m.label for m in months])
    income_chart = Chart(
        id="budsjett_inntekter_per_maned",
        view="kolonner",
        title=f"Inntekter: budsjett mot regnskap {year}",
        caption="Bokførte inntekter per måned sammenlignet med budsjett (ekskl. mva).",
        unit="kr",
        x=axis,
        series=[
            ChartSeries(
                key="regnskap",
                label="Regnskap",
                role="hoved",
                values=[m.inntekter.regnskap for m in months],
            ),
            ChartSeries(
                key="budsjett",
                label="Budsjett",
                role="sammenligning",
                values=[m.inntekter.budsjett for m in months],
            ),
        ],
        dataset=ChartSource(name="budsjett_inntekter", params={"aar": str(year)}),
    )
    cost_chart = Chart(
        id="budsjett_kostnader_per_maned",
        view="kolonner",
        title=f"Kostnader: budsjett mot regnskap {year}",
        caption="Bokførte kostnader per måned sammenlignet med budsjett (ekskl. mva).",
        unit="kr",
        x=axis,
        series=[
            ChartSeries(
                key="regnskap",
                label="Regnskap",
                role="hoved",
                values=[m.kostnader.regnskap for m in months],
            ),
            ChartSeries(
                key="budsjett",
                label="Budsjett",
                role="sammenligning",
                values=[m.kostnader.budsjett for m in months],
            ),
        ],
        dataset=ChartSource(name="budsjett_kostnader", params={"aar": str(year)}),
    )
    return income_chart, cost_chart


async def compare_budget_vs_actual(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    through_month: int | None = None,
    today: date | None = None,
) -> BudgetComparison:
    """Compare ``company``'s budget for ``year`` against posted ledger actuals."""
    _require_year(year)
    if through_month is not None and not (1 <= through_month <= 12):
        raise InvalidBudgetError("tom_maned må være mellom 1 og 12")

    budget = await _load_budget(db, company=company, year=year)
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year}")

    actuals, by_number = await _actuals_by_account_month(db, company=company, year=year)

    ref_today = today or today_in_norway()
    if through_month is not None:
        ytd_month = through_month
    elif year < ref_today.year:
        ytd_month = 12
    elif year == ref_today.year:
        ytd_month = ref_today.month
    else:
        ytd_month = 0

    budgeted: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for line in budget.lines:
        if 1 <= line.month <= 12:
            budgeted[line.account_number][line.month - 1] = _money(line.amount)

    all_account_numbers = sorted(set(budgeted) | set(actuals))

    # Group accounts by NS 4102 group.
    grouped_accounts: dict[str, list[AccountVariance]] = defaultdict(list)
    m_b_inc = [ZERO] * 12
    m_r_inc = [ZERO] * 12
    m_b_cost = [ZERO] * 12
    m_r_cost = [ZERO] * 12

    for acc_no in all_account_numbers:
        meta = by_number.get(acc_no)
        if meta is not None:
            desc = meta.description
            side = meta.side
            g_key = meta.group_key
        else:
            side = "inntekt" if acc_no.startswith("3") else "kostnad"
            group = ledger_report.group_of(
                acc_no, AccountType.INNTEKT if side == "inntekt" else AccountType.KOSTNAD
            )
            desc = acc_no
            g_key = group.key
        is_cost = side == "kostnad"
        b_arr = budgeted.get(acc_no, [ZERO] * 12)
        r_arr = actuals.get(acc_no, [ZERO] * 12)
        if all(v == ZERO for v in b_arr) and all(v == ZERO for v in r_arr):
            continue

        acc_months = tuple(_variance(b_arr[i], r_arr[i], cost_side=is_cost) for i in range(12))
        ytd_b = _money(sum(b_arr[:ytd_month], ZERO))
        ytd_r = _money(sum(r_arr[:ytd_month], ZERO))
        ar_b = _money(sum(b_arr, ZERO))
        ar_r = _money(sum(r_arr, ZERO))

        for i in range(12):
            if is_cost:
                m_b_cost[i] = _money(m_b_cost[i] + b_arr[i])
                m_r_cost[i] = _money(m_r_cost[i] + r_arr[i])
            else:
                m_b_inc[i] = _money(m_b_inc[i] + b_arr[i])
                m_r_inc[i] = _money(m_r_inc[i] + r_arr[i])

        grouped_accounts[g_key].append(
            AccountVariance(
                account_number=acc_no,
                description=desc,
                side=side,
                group_key=g_key,
                ytd=_variance(ytd_b, ytd_r, cost_side=is_cost),
                ar=_variance(ar_b, ar_r, cost_side=is_cost),
                months=acc_months,
            )
        )

    groups: list[GroupVariance] = []
    for g_key, g_label, g_side, _ in PL_GROUPS:
        acc_list = grouped_accounts.get(g_key, [])
        if not acc_list:
            continue
        is_cost = g_side == "kostnad"
        g_months = tuple(
            _variance(
                sum((a.months[i].budsjett for a in acc_list), ZERO),
                sum((a.months[i].regnskap for a in acc_list), ZERO),
                cost_side=is_cost,
            )
            for i in range(12)
        )
        g_ytd = _variance(
            sum((a.ytd.budsjett for a in acc_list), ZERO),
            sum((a.ytd.regnskap for a in acc_list), ZERO),
            cost_side=is_cost,
        )
        g_ar = _variance(
            sum((a.ar.budsjett for a in acc_list), ZERO),
            sum((a.ar.regnskap for a in acc_list), ZERO),
            cost_side=is_cost,
        )
        groups.append(
            GroupVariance(
                key=g_key,
                label=g_label,
                side=g_side,
                ytd=g_ytd,
                ar=g_ar,
                months=g_months,
                accounts=tuple(acc_list),
            )
        )

    months = tuple(
        MonthlyVariance(
            month=i + 1,
            label=f"{year:04d}-{i + 1:02d}",
            inntekter=_variance(m_b_inc[i], m_r_inc[i], cost_side=False),
            kostnader=_variance(m_b_cost[i], m_r_cost[i], cost_side=True),
            resultat=_variance(
                _money(m_b_inc[i] - m_b_cost[i]),
                _money(m_r_inc[i] - m_r_cost[i]),
                cost_side=False,
            ),
        )
        for i in range(12)
    )

    ytd_totals = _variance_totals(
        sum(m_b_inc[:ytd_month], ZERO),
        sum(m_r_inc[:ytd_month], ZERO),
        sum(m_b_cost[:ytd_month], ZERO),
        sum(m_r_cost[:ytd_month], ZERO),
    )
    ar_totals = _variance_totals(
        sum(m_b_inc, ZERO),
        sum(m_r_inc, ZERO),
        sum(m_b_cost, ZERO),
        sum(m_r_cost, ZERO),
    )

    return BudgetComparison(
        year=year,
        name=budget.name or f"Budsjett {year}",
        notes=budget.notes,
        ytd_month=ytd_month,
        ytd=ytd_totals,
        ar=ar_totals,
        months=months,
        groups=tuple(groups),
        charts=_build_charts(year, months),
    )
