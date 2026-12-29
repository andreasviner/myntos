"""Climate and ESG accounting service: spend-based ledger + activity overrides + YoY."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.klima.errors import ClimateOverrideNotFoundError, InvalidClimateDataError
from myntos.domain.klima.factors import (
    compute_activity_co2e_kg,
    compute_spend_co2e_kg,
    replaced_spend_keys,
    spend_rule_for_account,
)
from myntos.domain.klima.models import (
    VALID_ACTIVITY_UNITS,
    VALID_SCOPES,
    ClimateActivityOverride,
    ClimateScope,
)
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import quantize_money as _q2

ZERO = Decimal("0.00")
MILLION = Decimal("1000000.00")
THOUSAND = Decimal("1000.00")
HUNDRED = Decimal("100.00")
# Column bounds matching ClimateActivityOverride (Numeric(14, 3) and Numeric(14, 2)).
MAX_ACTIVITY_AMOUNT = Decimal("99999999999.999")
MAX_CO2E_KG = Decimal("999999999999.99")
_MAX_PG_INT32 = 2_147_483_647


def _require_year(financial_year: int) -> None:
    if not 2000 <= financial_year <= 2100:
        raise InvalidClimateDataError("Regnskapsår må være mellom 2000 og 2100")


def _require_no_nul(*values: str) -> None:
    for val in values:
        if "\x00" in val:
            raise InvalidClimateDataError("feltet inneholder ugyldige tegn")


@dataclass(frozen=True)
class SpendEmissionLine:
    account_number: str
    account_description: str
    scope: str
    category: str
    category_label: str
    spend_nok: Decimal
    factor_kg_per_1000_nok: Decimal
    co2e_kg: Decimal


@dataclass(frozen=True)
class CategoryEmissionSummary:
    scope: str
    category: str
    label: str
    source: str  # "regnskap" | "aktivitet" | "kombinert"
    co2e_kg: Decimal
    share_percent: Decimal


@dataclass(frozen=True)
class YearTotals:
    scope_1_kg: Decimal
    scope_2_kg: Decimal
    scope_3_kg: Decimal
    total_co2e_kg: Decimal
    revenue_nok: Decimal
    spend_lines: tuple[SpendEmissionLine, ...]
    overrides: tuple[ClimateActivityOverride, ...]


@dataclass(frozen=True)
class ClimateReport:
    company_id: int
    financial_year: int
    scope_1_kg: Decimal
    scope_2_kg: Decimal
    scope_3_kg: Decimal
    spend_based_kg: Decimal
    activity_based_kg: Decimal
    total_co2e_kg: Decimal
    total_co2e_tonnes: Decimal
    prior_year: int
    prior_year_total_kg: Decimal
    yoy_change_kg: Decimal
    yoy_change_percent: Decimal | None
    revenue_nok: Decimal
    intensity_kg_per_mnok: Decimal | None
    spend_lines: tuple[SpendEmissionLine, ...]
    overrides: tuple[ClimateActivityOverride, ...]
    categories: tuple[CategoryEmissionSummary, ...]


# --- Activity Overrides CRUD ------------------------------------------------------------


async def list_overrides(
    db: AsyncSession, *, company: Company, financial_year: int | None = None
) -> list[ClimateActivityOverride]:
    query = select(ClimateActivityOverride).where(ClimateActivityOverride.company_id == company.id)
    if financial_year is not None:
        _require_year(financial_year)
        query = query.where(ClimateActivityOverride.financial_year == financial_year)
    query = query.order_by(
        ClimateActivityOverride.financial_year.desc(), ClimateActivityOverride.id.desc()
    )
    return list(await db.scalars(query))


async def create_override(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    financial_year: int,
    scope: str,
    category: str,
    description: str,
    activity_amount: Decimal,
    activity_unit: str,
    co2e_kg: Decimal | None = None,
) -> ClimateActivityOverride:
    _require_year(financial_year)
    _require_no_nul(scope, activity_unit, category, description)
    sc = scope.strip().lower()
    if sc not in VALID_SCOPES:
        raise InvalidClimateDataError("Scope må være 'scope_1', 'scope_2' eller 'scope_3'")
    unit = activity_unit.strip()
    if unit not in VALID_ACTIVITY_UNITS:
        raise InvalidClimateDataError(f"Ukjent aktivitetsenhet: {activity_unit!r}")
    cat = category.strip()
    desc = description.strip()
    if not cat or not desc:
        raise InvalidClimateDataError("Kategori og beskrivelse må fylles ut")
    if len(cat) > 80:
        raise InvalidClimateDataError("Kategori kan være høyst 80 tegn")
    if len(desc) > 255:
        raise InvalidClimateDataError("Beskrivelse kan være høyst 255 tegn")
    if not activity_amount.is_finite() or activity_amount > MAX_ACTIVITY_AMOUNT:
        raise InvalidClimateDataError(
            "Aktivitetsmengde må være et endelig tall innenfor tillatt område"
        )
    if activity_amount < ZERO:
        raise InvalidClimateDataError("Aktivitetsmengde kan ikke være negativ")

    amt_q3 = activity_amount.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    if co2e_kg is not None:
        if not co2e_kg.is_finite() or co2e_kg > MAX_CO2E_KG:
            raise InvalidClimateDataError(
                "CO2e-utslipp (kg) må være et endelig tall innenfor tillatt område"
            )
        if co2e_kg < ZERO:
            raise InvalidClimateDataError("CO2e-utslipp (kg) kan ikke være negativt")
        resolved_co2e = _q2(co2e_kg)
    else:
        resolved_co2e = compute_activity_co2e_kg(amt_q3, unit)
        if resolved_co2e > MAX_CO2E_KG:
            raise InvalidClimateDataError("Beregnet CO2e-utslipp overstiger tillatt maksimumsverdi")

    row = ClimateActivityOverride(
        company_id=company.id,
        financial_year=financial_year,
        scope=sc,
        category=cat,
        description=desc,
        activity_amount=amt_q3,
        activity_unit=unit,
        co2e_kg=resolved_co2e,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def delete_override(db: AsyncSession, *, company: Company, override_id: int) -> None:
    if override_id < 1 or override_id > _MAX_PG_INT32:
        raise ClimateOverrideNotFoundError("finner ikke klimaregistreringen")
    row = await db.scalar(
        select(ClimateActivityOverride)
        .where(
            ClimateActivityOverride.id == override_id,
            ClimateActivityOverride.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise ClimateOverrideNotFoundError("finner ikke klimaregistreringen")
    await db.delete(row)
    await db.flush()


# --- Emissions Aggregation Engine -------------------------------------------------------


async def _compute_year(db: AsyncSession, *, company: Company, financial_year: int) -> YearTotals:
    if financial_year < 2000:
        return YearTotals(
            scope_1_kg=ZERO,
            scope_2_kg=ZERO,
            scope_3_kg=ZERO,
            total_co2e_kg=ZERO,
            revenue_nok=ZERO,
            spend_lines=(),
            overrides=(),
        )
    raw = (
        await db.execute(
            select(
                Account.account_number,
                Account.description,
                Account.account_type,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.financial_year == financial_year,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
            )
            .group_by(Account.account_number, Account.description, Account.account_type)
            .order_by(Account.account_number)
        )
    ).all()

    overrides = await list_overrides(db, company=company, financial_year=financial_year)
    superseded_spend = replaced_spend_keys(overrides)

    revenue = ZERO
    spend_lines: list[SpendEmissionLine] = []
    scope_totals: dict[str, Decimal] = {
        ClimateScope.SCOPE_1.value: ZERO,
        ClimateScope.SCOPE_2.value: ZERO,
        ClimateScope.SCOPE_3.value: ZERO,
    }

    for acc_no, acc_desc, acc_type, deb, cred in raw:
        net_debit = _q2(Decimal(str(deb)) - Decimal(str(cred)))
        acc_str = str(acc_no)
        if acc_str.startswith("3"):
            revenue = _q2(revenue - net_debit)
            continue
        if acc_type is AccountType.INNTEKT or acc_str.startswith("8"):
            # Exclude financial income (class 80xx) from operating revenue
            # (Driftsinntekter) and never classify income accounts as spend.
            continue
        if net_debit <= ZERO:
            continue
        rule = spend_rule_for_account(acc_str)
        if rule is None:
            continue
        if (rule.scope.value, rule.category) in superseded_spend:
            # Primary measured activity data supersedes the spend-based estimate
            # for the same GHG category (GHG Protocol / EFRAG VSME B3).
            continue
        co2e = compute_spend_co2e_kg(net_debit, rule.kg_co2e_per_1000_nok)
        if co2e <= ZERO:
            continue
        scope_totals[rule.scope.value] = _q2(scope_totals[rule.scope.value] + co2e)
        spend_lines.append(
            SpendEmissionLine(
                account_number=acc_str,
                account_description=str(acc_desc),
                scope=rule.scope.value,
                category=rule.category,
                category_label=rule.category_label,
                spend_nok=net_debit,
                factor_kg_per_1000_nok=rule.kg_co2e_per_1000_nok,
                co2e_kg=co2e,
            )
        )

    for ov in overrides:
        scope_totals[ov.scope] = _q2(scope_totals[ov.scope] + ov.co2e_kg)

    total = _q2(
        scope_totals[ClimateScope.SCOPE_1.value]
        + scope_totals[ClimateScope.SCOPE_2.value]
        + scope_totals[ClimateScope.SCOPE_3.value]
    )
    return YearTotals(
        scope_1_kg=scope_totals[ClimateScope.SCOPE_1.value],
        scope_2_kg=scope_totals[ClimateScope.SCOPE_2.value],
        scope_3_kg=scope_totals[ClimateScope.SCOPE_3.value],
        total_co2e_kg=total,
        revenue_nok=max(ZERO, revenue),
        spend_lines=tuple(spend_lines),
        overrides=tuple(overrides),
    )


async def build_climate_report(
    db: AsyncSession, *, company: Company, financial_year: int
) -> ClimateReport:
    """Build full Scope 1/2/3 climate & ESG report with YoY comparison and intensity."""
    _require_year(financial_year)
    current = await _compute_year(db, company=company, financial_year=financial_year)
    prior_year = financial_year - 1
    prior = await _compute_year(db, company=company, financial_year=prior_year)

    spend_total = _q2(sum((ln.co2e_kg for ln in current.spend_lines), ZERO))
    activity_total = _q2(sum((ov.co2e_kg for ov in current.overrides), ZERO))

    yoy_change_kg = _q2(current.total_co2e_kg - prior.total_co2e_kg)
    yoy_change_pct: Decimal | None = None
    if prior.total_co2e_kg > ZERO:
        yoy_change_pct = _q2((yoy_change_kg / prior.total_co2e_kg) * HUNDRED)

    intensity: Decimal | None = None
    if current.revenue_nok > ZERO:
        revenue_mnok = current.revenue_nok / MILLION
        intensity = _q2(current.total_co2e_kg / revenue_mnok)

    # Aggregate categories across spend-based & activity-based entries.
    cat_kg: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    cat_label: dict[tuple[str, str], str] = {}
    cat_sources: dict[tuple[str, str], set[str]] = defaultdict(set)

    for ln in current.spend_lines:
        key = (ln.scope, ln.category)
        cat_kg[key] = _q2(cat_kg[key] + ln.co2e_kg)
        cat_label[key] = ln.category_label
        cat_sources[key].add("regnskap")

    for ov in current.overrides:
        key = (ov.scope, ov.category)
        cat_kg[key] = _q2(cat_kg[key] + ov.co2e_kg)
        cat_label.setdefault(key, ov.category)
        cat_sources[key].add("aktivitet")

    categories: list[CategoryEmissionSummary] = []
    for (sc, cat), kg in sorted(cat_kg.items(), key=lambda kv: (-kv[1], kv[0])):
        srcs = cat_sources[(sc, cat)]
        src_label = "kombinert" if len(srcs) > 1 else next(iter(srcs))
        share = (
            _q2((kg / current.total_co2e_kg) * HUNDRED) if current.total_co2e_kg > ZERO else ZERO
        )
        categories.append(
            CategoryEmissionSummary(
                scope=sc,
                category=cat,
                label=cat_label[(sc, cat)],
                source=src_label,
                co2e_kg=kg,
                share_percent=share,
            )
        )

    tonnes = (current.total_co2e_kg / THOUSAND).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    return ClimateReport(
        company_id=company.id,
        financial_year=financial_year,
        scope_1_kg=current.scope_1_kg,
        scope_2_kg=current.scope_2_kg,
        scope_3_kg=current.scope_3_kg,
        spend_based_kg=spend_total,
        activity_based_kg=activity_total,
        total_co2e_kg=current.total_co2e_kg,
        total_co2e_tonnes=tonnes,
        prior_year=prior_year,
        prior_year_total_kg=prior.total_co2e_kg,
        yoy_change_kg=yoy_change_kg,
        yoy_change_percent=yoy_change_pct,
        revenue_nok=current.revenue_nok,
        intensity_kg_per_mnok=intensity,
        spend_lines=current.spend_lines,
        overrides=current.overrides,
        categories=tuple(categories),
    )
