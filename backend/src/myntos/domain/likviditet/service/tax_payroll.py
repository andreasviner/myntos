"""Upcoming MVA settlements and payroll/tax/AGA obligation projections."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.likviditet.service.types import (
    _MONTH_NAMES_NB,
    _MVA_OVERDUE_LOOKBACK_DAYS,
    CATEGORY_LABELS,
    CashForecastEvent,
    ForecastCategory,
    _aga_term_label,
    _next_month,
    _to_decimal,
)
from myntos.domain.lonn import aga, feriepenger, skattetrekk
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunStatus
from myntos.domain.lonn.service._preview_rules import (
    _loaded_tax_cards,
    resolve_default_base_salary_for_employments,
)
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import termin_for


def _forecast_tax_card_for_year(emp: Employee, *, year: int, prev_gross: Decimal) -> TaxCardInput:
    """Resolve the best tax card for ``year`` in a multi-year liquidity forecast.

    Prefers the exact ``EmployeeTaxCard`` row for ``year`` so registering next
    year's card in December never distorts December's projection (and vice
    versa). When no card exists yet for a future forecast year, falls back to
    the most recent prior-year card (resetting ``frikort_brukt`` to 0 for a new
    tax year) rather than distorting forecasts with a 50 % missing-card jump.
    """
    cards = _loaded_tax_cards(emp)
    if cards:
        by_year = {c.year: c for c in cards}
        chosen = by_year.get(year)
        if chosen is None:
            prior_years = [yr for yr in by_year if yr < year]
            fallback_year = max(prior_years) if prior_years else min(by_year)
            chosen = by_year[fallback_year]
        base_frikort_used = chosen.skattekort_frikort_brukt if chosen.year == year else ZERO
        return TaxCardInput(
            skattekort_type=SkattekortType(chosen.skattekort_type),
            tabellnummer=chosen.skattekort_tabell,
            prosent=chosen.skattekort_prosent,
            frikort_belop=chosen.skattekort_frikort_belop,
            frikort_brukt=base_frikort_used + prev_gross,
        )

    base_frikort_used = (
        emp.skattekort_frikort_brukt
        if (emp.skattekort_year is None or emp.skattekort_year == year)
        else ZERO
    )
    return TaxCardInput(
        skattekort_type=SkattekortType(emp.skattekort_type),
        tabellnummer=emp.skattekort_tabell,
        prosent=emp.skattekort_prosent,
        frikort_belop=emp.skattekort_frikort_belop,
        frikort_brukt=base_frikort_used + prev_gross,
    )


async def _mva_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Project net MVA payable/refundable from unsettled open periods and unpaid 2740."""
    if not company.vat_registered and company.vat_registered_until is None:
        return [], []

    setup = await naering_module.load(db, company)
    years = sorted({as_of.year - 1, as_of.year, horizon_end.year})
    overdue_cutoff = as_of - timedelta(days=_MVA_OVERDUE_LOOKBACK_DAYS)

    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    # 4A. Unsettled open periods on 2700 / 2710.
    if not setup.is_split:
        range_start = date(years[0], 1, 1)
        range_end = date(years[-1], 12, 31)
        vat_rows = (
            await db.execute(
                select(
                    Transaction.gl_posting_date,
                    Account.account_number,
                    TransactionLine.debit,
                    TransactionLine.credit,
                )
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Account.account_number.in_(
                        (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
                    ),
                    Transaction.gl_posting_date >= range_start,
                    Transaction.gl_posting_date <= range_end,
                )
            )
        ).all()

        # Bucket posted 2700/2710 net liability per (year, period_index) in one pass.
        net_by_termin: dict[tuple[int, int], Decimal] = defaultdict(lambda: ZERO)
        for posting_date, acc_no, raw_debit, raw_credit in vat_rows:
            t = termin_for(setup.main.period_type, posting_date)
            debit = _to_decimal(raw_debit)
            credit = _to_decimal(raw_credit)
            if acc_no == OUTPUT_VAT_ACCOUNT:
                net_by_termin[(t.year, t.index)] += credit - debit
            else:
                net_by_termin[(t.year, t.index)] -= debit - credit

        for year in years:
            for termin in setup.main.terminer(year):
                if not vatstatus.was_registered_during(company, termin.start, termin.end):
                    continue
                deadline = termin.deadline(setup.main.category)
                if deadline > horizon_end or deadline < overdue_cutoff:
                    continue
                net = quantize_money(net_by_termin.get((termin.year, termin.index), ZERO))
                if net == ZERO:
                    continue
                is_overdue = deadline < as_of
                desc = (
                    f"MVA-oppgjør {termin.label}" if net > ZERO else f"MVA til gode {termin.label}"
                )
                event = CashForecastEvent(
                    event_date=deadline,
                    category=ForecastCategory.MVA,
                    category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                    description=desc,
                    counterparty="Skatteetaten",
                    reference=termin.label,
                    amount=-net,
                    is_projected=True,
                    is_overdue=is_overdue,
                    source_route="/mva/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)
    else:
        for naering in setup.all:
            for year in years:
                for termin in naering.terminer(year):
                    if not vatstatus.was_registered_during(company, termin.start, termin.end):
                        continue
                    deadline = termin.deadline(naering.category)
                    if deadline > horizon_end or deadline < overdue_cutoff:
                        continue
                    balances = await mva_service.to_settle(db, company, termin, naering, setup)
                    net = quantize_money(balances.net)
                    if net == ZERO:
                        continue
                    is_overdue = deadline < as_of
                    desc = (
                        f"MVA-oppgjør {termin.label} ({naering.label.lower()})"
                        if net > ZERO
                        else f"MVA til gode {termin.label} ({naering.label.lower()})"
                    )
                    event = CashForecastEvent(
                        event_date=deadline,
                        category=ForecastCategory.MVA,
                        category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                        description=desc,
                        counterparty="Skatteetaten",
                        reference=termin.label,
                        amount=-net,
                        is_projected=True,
                        is_overdue=is_overdue,
                        source_route="/mva/",
                    )
                    if is_overdue:
                        overdue.append(event)
                    else:
                        upcoming.append(event)

    # 4B. Already-settled unpaid balance on 2740 Oppgjørskonto mva.
    settled_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
                func.max(Transaction.transaction_date),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Account.account_number == VAT_SETTLEMENT_ACCOUNT,
            )
        )
    ).one()
    owed_2740 = _to_decimal(settled_row[1]) - _to_decimal(settled_row[0])
    last_2740_date: date | None = settled_row[2]

    if owed_2740 != ZERO:
        closing_statuses = [s.value for s in FilingStatus if s.closes_term]
        latest_filing = await db.scalar(
            select(MvaFiling)
            .where(
                MvaFiling.company_id == company.id,
                MvaFiling.status.in_(closing_statuses),
            )
            .order_by(MvaFiling.year.desc(), MvaFiling.period_index.desc(), MvaFiling.id.desc())
            .limit(1)
        )
        if latest_filing is not None:
            filing_termin = mva_service.termin_of_filing(latest_filing)
            due_date = latest_filing.payment_due or filing_termin.deadline(
                Meldingskategori(latest_filing.category)
            )
            ref_label = filing_termin.label
        else:
            ref_date = last_2740_date or as_of
            fallback_termin = termin_for(setup.main.period_type, ref_date)
            due_date = fallback_termin.deadline(setup.main.category)
            ref_label = fallback_termin.label

        if due_date <= horizon_end:
            is_overdue = due_date < as_of
            desc = (
                f"Ubetalt mva på oppgjørskonto 2740 ({ref_label})"
                if owed_2740 > ZERO
                else f"Mva til gode på oppgjørskonto 2740 ({ref_label})"
            )
            event = CashForecastEvent(
                event_date=due_date,
                category=ForecastCategory.MVA,
                category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                description=desc,
                counterparty="Skatteetaten",
                reference="Konto 2740",
                amount=-owed_2740,
                is_projected=False,
                is_overdue=is_overdue,
                source_route="/mva/",
            )
            if is_overdue:
                overdue.append(event)
            else:
                upcoming.append(event)

    return upcoming, overdue


def _resolve_forecast_rates_year(year: int, supported_years: tuple[int, ...]) -> tuple[int, bool]:
    """Clamp ``year`` to ``supported_years`` for forward projections, flagging fallbacks.

    Statutory payroll runs strictly refuse unsupported years (never silently
    reusing another year's rates), whereas a multi-month liquidity forecast
    starting in 2027 naturally looks into 2028 before Stortinget enacts 2028
    tax/AGA tables. Falling back to the latest known year keeps the forecast
    operational while surfacing ``provisional=True`` and an explicit warning.
    """
    if year > supported_years[-1]:
        return supported_years[-1], True
    if year < supported_years[0]:
        return supported_years[0], True
    return year, False


async def _payroll_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
    provisional_years: set[int] | None = None,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Collect posted unpaid payroll liabilities and project upcoming payroll runs."""
    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    # 5A. Query posted unpaid balances up to ``as_of`` on 2930, 2600, 2770.
    liability_accounts = (SALARY_PAYABLE_ACCOUNT, WITHHOLDING_TAX_ACCOUNT, AGA_PAYABLE_ACCOUNT)
    bal_rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
                func.max(Transaction.transaction_date),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of,
                Account.account_number.in_(liability_accounts),
            )
            .group_by(Account.account_number)
        )
    ).all()
    balances: dict[str, tuple[Decimal, date | None]] = {}
    for acc_no, raw_debit, raw_credit, max_dt in bal_rows:
        balances[str(acc_no)] = (_to_decimal(raw_credit) - _to_decimal(raw_debit), max_dt)

    # Load posted payroll runs across prior, current, and horizon years.
    run_years = sorted({as_of.year - 1, as_of.year, horizon_end.year})
    posted_runs = list(
        await db.scalars(
            select(PayrollRun)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.year.in_(run_years),
            )
            .order_by(PayrollRun.payday, PayrollRun.id)
        )
    )
    past_or_today_runs = [run for run in posted_runs if run.payday <= as_of]
    future_posted_runs = [run for run in posted_runs if as_of < run.payday <= horizon_end]
    covered_months = {(run.year, run.month) for run in posted_runs}

    # Unpaid posted net salary (2930)
    bal_2930, last_2930_date = balances.get(SALARY_PAYABLE_ACCOUNT, (ZERO, None))
    if bal_2930 > ZERO:
        due_2930 = (
            past_or_today_runs[-1].payday if past_or_today_runs else (last_2930_date or as_of)
        )
        if due_2930 <= horizon_end:
            is_overdue = due_2930 < as_of
            event = CashForecastEvent(
                event_date=due_2930,
                category=ForecastCategory.LONN,
                category_label=CATEGORY_LABELS[ForecastCategory.LONN],
                description="Skyldig nettolønn (konto 2930)",
                counterparty="Ansatte",
                reference="Konto 2930",
                amount=-bal_2930,
                is_projected=False,
                is_overdue=is_overdue,
                source_route="/lonn/",
            )
            if is_overdue:
                overdue.append(event)
            else:
                upcoming.append(event)

    # Unpaid posted forskuddstrekk (2600), due next business day after payday (2026 reform)
    bal_2600, last_2600_date = balances.get(WITHHOLDING_TAX_ACCOUNT, (ZERO, None))
    if bal_2600 > ZERO:
        base_payday = (
            past_or_today_runs[-1].payday if past_or_today_runs else (last_2600_date or as_of)
        )
        due_2600 = aga.forskuddstrekk_due_date(base_payday)
        if due_2600 <= horizon_end:
            is_overdue = due_2600 < as_of
            event = CashForecastEvent(
                event_date=due_2600,
                category=ForecastCategory.FORSKUDDSTREKK,
                category_label=CATEGORY_LABELS[ForecastCategory.FORSKUDDSTREKK],
                description="Skyldig forskuddstrekk (konto 2600)",
                counterparty="Skatteetaten",
                reference="Konto 2600",
                amount=-bal_2600,
                is_projected=False,
                is_overdue=is_overdue,
                source_route="/lonn/",
            )
            if is_overdue:
                overdue.append(event)
            else:
                upcoming.append(event)

    # Unpaid posted AGA (2770), allocated backwards across posted bimonthly terms
    bal_2770, last_2770_date = balances.get(AGA_PAYABLE_ACCOUNT, (ZERO, None))
    if bal_2770 > ZERO:
        aga_by_term: dict[tuple[date, str], Decimal] = defaultdict(lambda: ZERO)
        for run in past_or_today_runs:
            if run.total_aga > ZERO:
                key = (
                    aga.bimonthly_aga_due_date(run.year, run.month),
                    _aga_term_label(run.year, run.month),
                )
                aga_by_term[key] += quantize_money(run.total_aga)

        remaining_2770 = bal_2770
        for (aga_due, term_label), term_aga in sorted(
            aga_by_term.items(), key=lambda item: item[0][0], reverse=True
        ):
            if remaining_2770 <= ZERO:
                break
            alloc = min(remaining_2770, term_aga)
            remaining_2770 -= alloc
            if alloc > ZERO and aga_due <= horizon_end:
                is_overdue = aga_due < as_of
                event = CashForecastEvent(
                    event_date=aga_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Skyldig arbeidsgiveravgift {term_label} (konto 2770)",
                    counterparty="Skatteetaten",
                    reference="Konto 2770",
                    amount=-alloc,
                    is_projected=False,
                    is_overdue=is_overdue,
                    source_route="/lonn/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)

        if remaining_2770 > ZERO:
            ref_date = last_2770_date or as_of
            fallback_due = aga.bimonthly_aga_due_date(ref_date.year, ref_date.month)
            fallback_label = _aga_term_label(ref_date.year, ref_date.month)
            if fallback_due <= horizon_end:
                is_overdue = fallback_due < as_of
                event = CashForecastEvent(
                    event_date=fallback_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Skyldig arbeidsgiveravgift {fallback_label} (konto 2770)",
                    counterparty="Skatteetaten",
                    reference="Konto 2770",
                    amount=-remaining_2770,
                    is_projected=False,
                    is_overdue=is_overdue,
                    source_route="/lonn/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)

    # 5B. Already-posted future-dated payroll runs (exact booked amounts, not projected).
    posted_future_aga: dict[tuple[date, str], Decimal] = defaultdict(lambda: ZERO)
    for run in future_posted_runs:
        month_name = _MONTH_NAMES_NB[run.month - 1].lower()
        if run.total_net > ZERO:
            upcoming.append(
                CashForecastEvent(
                    event_date=run.payday,
                    category=ForecastCategory.LONN,
                    category_label=CATEGORY_LABELS[ForecastCategory.LONN],
                    description=f"Lønnsutbetaling {month_name} {run.year} (bokført)",
                    counterparty="Ansatte",
                    reference=run.period,
                    amount=-quantize_money(run.total_net),
                    is_projected=False,
                    is_overdue=False,
                    source_route="/lonn/",
                    source_id=run.id,
                )
            )
        ft_due = aga.forskuddstrekk_due_date(run.payday)
        if run.total_forskuddstrekk > ZERO and ft_due <= horizon_end:
            upcoming.append(
                CashForecastEvent(
                    event_date=ft_due,
                    category=ForecastCategory.FORSKUDDSTREKK,
                    category_label=CATEGORY_LABELS[ForecastCategory.FORSKUDDSTREKK],
                    description=f"Forskuddstrekk {month_name} {run.year} (bokført)",
                    counterparty="Skatteetaten",
                    reference=run.period,
                    amount=-quantize_money(run.total_forskuddstrekk),
                    is_projected=False,
                    is_overdue=False,
                    source_route="/lonn/",
                    source_id=run.id,
                )
            )
        aga_due = aga.bimonthly_aga_due_date(run.year, run.month)
        if run.total_aga > ZERO and aga_due <= horizon_end:
            posted_future_aga[(aga_due, _aga_term_label(run.year, run.month))] += quantize_money(
                run.total_aga
            )

    for (aga_due, term_label), amount in sorted(posted_future_aga.items()):
        if amount > ZERO:
            upcoming.append(
                CashForecastEvent(
                    event_date=aga_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Arbeidsgiveravgift {term_label} (bokført)",
                    counterparty="Skatteetaten",
                    reference=term_label,
                    amount=-amount,
                    is_projected=False,
                    is_overdue=False,
                    source_route="/lonn/",
                )
            )

    # 5C. Project future unposted payroll months from active employees/employments.
    employees = await lonn_service.list_employees(db, company, include_inactive=False)
    has_salaried_employment = any(
        emp_rel.monthly_salary > ZERO for emp in employees for emp_rel in emp.employments
    )
    if not has_salaried_employment:
        return upcoming, overdue

    settings_row = await lonn_service.get_settings_for_company(db, company)
    ytd_cache: dict[int, tuple[dict[int, dict[str, Decimal]], Decimal]] = {}
    running_emp_gross: dict[tuple[int, int], Decimal] = {}
    running_emp_otp_basis: dict[tuple[int, int], Decimal] = {}
    running_aga_basis: dict[int, Decimal] = {}

    projected_aga: dict[tuple[date, str], Decimal] = defaultdict(lambda: ZERO)
    projected_aga_provisional: dict[tuple[date, str], bool] = defaultdict(bool)
    yr, mo = as_of.year, as_of.month
    while date(yr, mo, 1) <= horizon_end:
        if (yr, mo) not in covered_months:
            payday = lonn_service._default_payday(yr, mo, settings_row.default_payday_day)
            if as_of <= payday <= horizon_end:
                if yr not in ytd_cache:
                    ytd_by_emp, ytd_aga_basis = await lonn_service._ytd_totals_for_year(
                        db, company, yr
                    )
                    ytd_cache[yr] = (ytd_by_emp, ytd_aga_basis)
                    running_aga_basis[yr] = ytd_aga_basis
                    for emp_id, vals in ytd_by_emp.items():
                        running_emp_gross[(yr, emp_id)] = vals.get("gross", ZERO)
                        running_emp_otp_basis[(yr, emp_id)] = vals.get(
                            "otp_basis", vals.get("gross", ZERO)
                        )

                period_start = date(yr, mo, 1)
                period_end = date(yr, mo, calendar.monthrange(yr, mo)[1])

                tax_year, tax_provisional = _resolve_forecast_rates_year(
                    yr, skattetrekk.SUPPORTED_TAX_YEARS
                )
                aga_year, aga_provisional = _resolve_forecast_rates_year(
                    yr, aga.SUPPORTED_AGA_YEARS
                )
                g_year, g_provisional = _resolve_forecast_rates_year(
                    yr, feriepenger.SUPPORTED_GRUNNBELOP_YEARS
                )
                rates_provisional = tax_provisional or aga_provisional or g_provisional

                month_net = ZERO
                month_tax = ZERO
                month_aga = ZERO
                month_had_gross = False

                for emp in employees:
                    active_employments = lonn_service._active_employments_for_period(
                        emp.employments, period_start, period_end
                    )
                    gross, _ = resolve_default_base_salary_for_employments(
                        emp, active_employments, period_start=period_start, period_end=period_end
                    )
                    if gross <= ZERO:
                        continue
                    month_had_gross = True
                    prev_gross = running_emp_gross.get((yr, emp.id), ZERO)
                    card_input = _forecast_tax_card_for_year(emp, year=yr, prev_gross=prev_gross)
                    withholding = skattetrekk.compute_withholding(
                        regular_gross=gross,
                        extra_taxable=ZERO,
                        holiday_pay_payout=ZERO,
                        card=card_input,
                        year=tax_year,
                        halv_skatt=False,
                    )
                    tax_amt = quantize_money(withholding.amount)
                    net_amt = quantize_money(gross - tax_amt)
                    prev_otp_basis = running_emp_otp_basis.get((yr, emp.id), ZERO)
                    remaining_otp = max(
                        ZERO, quantize_money(feriepenger.twelve_g_cap(g_year) - prev_otp_basis)
                    )
                    otp_basis = min(gross, remaining_otp)
                    otp_amt = quantize_money(otp_basis * settings_row.otp_rate)
                    aga_basis = gross + otp_amt
                    aga_calc = aga.compute_aga(
                        aga_basis,
                        zone=settings_row.aga_zone,
                        year=aga_year,
                        beregningsregel=settings_row.aga_beregningsregel,
                        ytd_zone_1a_basis=running_aga_basis.get(yr, ZERO),
                    )
                    running_aga_basis[yr] = running_aga_basis.get(yr, ZERO) + aga_basis
                    running_emp_gross[(yr, emp.id)] = prev_gross + gross
                    running_emp_otp_basis[(yr, emp.id)] = prev_otp_basis + otp_basis

                    month_net += net_amt
                    month_tax += tax_amt
                    month_aga += quantize_money(aga_calc.amount)

                month_provisional = month_had_gross and rates_provisional
                if month_provisional and provisional_years is not None:
                    provisional_years.add(yr)

                month_name = _MONTH_NAMES_NB[mo - 1].lower()
                period_key = f"{yr:04d}-{mo:02d}"
                if month_net > ZERO:
                    upcoming.append(
                        CashForecastEvent(
                            event_date=payday,
                            category=ForecastCategory.LONN,
                            category_label=CATEGORY_LABELS[ForecastCategory.LONN],
                            description=f"Beregnet lønnsutbetaling {month_name} {yr}",
                            counterparty="Ansatte",
                            reference=period_key,
                            amount=-month_net,
                            is_projected=True,
                            is_overdue=False,
                            source_route="/lonn/",
                            is_provisional=month_provisional,
                        )
                    )
                ft_due = aga.forskuddstrekk_due_date(payday)
                if month_tax > ZERO and ft_due <= horizon_end:
                    upcoming.append(
                        CashForecastEvent(
                            event_date=ft_due,
                            category=ForecastCategory.FORSKUDDSTREKK,
                            category_label=CATEGORY_LABELS[ForecastCategory.FORSKUDDSTREKK],
                            description=f"Beregnet forskuddstrekk {month_name} {yr}",
                            counterparty="Skatteetaten",
                            reference=period_key,
                            amount=-month_tax,
                            is_projected=True,
                            is_overdue=False,
                            source_route="/lonn/",
                            is_provisional=month_provisional,
                        )
                    )
                aga_due = aga.bimonthly_aga_due_date(yr, mo)
                if month_aga > ZERO and aga_due <= horizon_end:
                    key = (aga_due, _aga_term_label(yr, mo))
                    projected_aga[key] += month_aga
                    if month_provisional:
                        projected_aga_provisional[key] = True

        yr, mo = _next_month(yr, mo)

    for (aga_due, term_label), amount in sorted(projected_aga.items()):
        if amount > ZERO:
            upcoming.append(
                CashForecastEvent(
                    event_date=aga_due,
                    category=ForecastCategory.AGA,
                    category_label=CATEGORY_LABELS[ForecastCategory.AGA],
                    description=f"Beregnet arbeidsgiveravgift {term_label}",
                    counterparty="Skatteetaten",
                    reference=term_label,
                    amount=-amount,
                    is_projected=True,
                    is_overdue=False,
                    source_route="/lonn/",
                    is_provisional=projected_aga_provisional.get((aga_due, term_label), False),
                )
            )

    return upcoming, overdue
