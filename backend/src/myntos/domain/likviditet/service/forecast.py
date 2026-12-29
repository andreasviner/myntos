"""Top-level orchestration for building a company's deterministic cash flow forecast."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money
from myntos.domain.likviditet.service.balances import (
    _direct_bank_accounts,
    _live_psd2_context,
    _live_totals,
    _normalize_bank_account_no,
    _opening_cash_accounts,
)
from myntos.domain.likviditet.service.invoicing import (
    _customer_invoice_events,
    _recurring_invoice_events,
    _supplier_invoice_events,
)
from myntos.domain.likviditet.service.tax_payroll import _mva_events, _payroll_events
from myntos.domain.likviditet.service.timeline import (
    _build_monthly_points,
    _build_warnings,
    _build_weekly_points,
    _lowest_daily_balance,
)
from myntos.domain.likviditet.service.types import (
    DEFAULT_HORIZON_DAYS,
    MAX_HORIZON_DAYS,
    MIN_HORIZON_DAYS,
    CashForecast,
    CashForecastEvent,
    ForecastCategory,
    today_in_norway,
)
from myntos.domain.lonn import aga, feriepenger, skattetrekk


def _today_in_norway() -> date:
    pkg = sys.modules.get("myntos.domain.likviditet.service")
    fn = getattr(pkg, "today_in_norway", today_in_norway)
    return fn()


async def build_cash_forecast(
    db: AsyncSession,
    company: Company,
    *,
    today: date | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    include_recurring: bool = True,
    include_payroll: bool = True,
    include_mva: bool = True,
    use_live_bank_balance: bool = False,
    include_psd2: bool = True,
) -> CashForecast:
    """Build a complete, deterministic, øre-exact Cash Flow Forecast for ``company``."""
    as_of = today or _today_in_norway()
    clamped_days = max(MIN_HORIZON_DAYS, min(MAX_HORIZON_DAYS, horizon_days))
    horizon_end = as_of + timedelta(days=clamped_days)

    gl_opening_balance, cash_accounts = await _opening_cash_accounts(db, company, as_of)
    if include_psd2:
        live_bank_accounts, pending_psd2_count, pending_psd2_total = await _live_psd2_context(
            db, company
        )
    else:
        live_bank_accounts = ()
        pending_psd2_count = 0
        pending_psd2_total = ZERO
    live_bank_accounts += await _direct_bank_accounts(
        db,
        company,
        already_counted={
            account.bank_account_id
            for account in live_bank_accounts
            if account.bank_account_id is not None
            and (account.booked_balance is not None or account.available_balance is not None)
        },
        already_counted_accounts={
            norm
            for account in live_bank_accounts
            if (account.booked_balance is not None or account.available_balance is not None)
            and (norm := _normalize_bank_account_no(account.account)) is not None
        },
    )
    live_booked_total, live_available_total = _live_totals(live_bank_accounts)
    gl_vs_live_bank_diff = (
        (live_booked_total - gl_opening_balance).quantize(ORE)
        if live_booked_total is not None
        else None
    )

    opening_balance_source: Literal["gl", "live_bank"] = "gl"
    opening_balance = gl_opening_balance
    missing_live_balance_warning = False
    if use_live_bank_balance:
        live_start = live_available_total if live_available_total is not None else live_booked_total
        if live_start is not None:
            opening_balance = live_start
            opening_balance_source = "live_bank"
        else:
            missing_live_balance_warning = True

    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    cust_up, cust_over = await _customer_invoice_events(
        db, company, as_of=as_of, horizon_end=horizon_end
    )
    upcoming.extend(cust_up)
    overdue.extend(cust_over)

    sup_up, sup_over = await _supplier_invoice_events(
        db, company, as_of=as_of, horizon_end=horizon_end
    )
    upcoming.extend(sup_up)
    overdue.extend(sup_over)

    missing_fx_currencies: set[str] = set()
    if include_recurring:
        upcoming.extend(
            await _recurring_invoice_events(
                db,
                company,
                as_of=as_of,
                horizon_end=horizon_end,
                missing_fx_currencies=missing_fx_currencies,
            )
        )

    if include_mva:
        mva_up, mva_over = await _mva_events(db, company, as_of=as_of, horizon_end=horizon_end)
        upcoming.extend(mva_up)
        overdue.extend(mva_over)

    provisional_payroll_years: set[int] = set()
    if include_payroll:
        pay_up, pay_over = await _payroll_events(
            db,
            company,
            as_of=as_of,
            horizon_end=horizon_end,
            provisional_years=provisional_payroll_years,
        )
        upcoming.extend(pay_up)
        overdue.extend(pay_over)

    upcoming.sort(
        key=lambda ev: (
            ev.event_date,
            0 if ev.amount >= ZERO else 1,
            ev.category.value,
            ev.reference or "",
            ev.description,
        )
    )
    overdue.sort(
        key=lambda ev: (
            ev.event_date,
            0 if ev.amount < ZERO else 1,
            ev.category.value,
            ev.reference or "",
            ev.description,
        )
    )

    total_inflows = quantize_money(sum((ev.amount for ev in upcoming if ev.amount > ZERO), ZERO))
    total_outflows = quantize_money(sum((-ev.amount for ev in upcoming if ev.amount < ZERO), ZERO))
    net_change = quantize_money(total_inflows - total_outflows)
    ending_balance = quantize_money(opening_balance + net_change)

    lowest_balance, lowest_balance_date = _lowest_daily_balance(opening_balance, as_of, upcoming)
    goes_negative = lowest_balance < ZERO

    # Only overdue customer invoices count as overdue customer receivables;
    # positive overdue supplier credit notes (LEVERANDORGJELD) and MVA refunds
    # (MVA) stay in overdue_items without inflating "Forfalte kundefakturaer".
    overdue_receivables_total = quantize_money(
        sum(
            (
                ev.amount
                for ev in overdue
                if ev.category is ForecastCategory.KUNDEFORDRING and ev.amount > ZERO
            ),
            ZERO,
        )
    )
    overdue_payables_total = quantize_money(
        sum((-ev.amount for ev in overdue if ev.amount < ZERO), ZERO)
    )

    weekly_points = _build_weekly_points(opening_balance, as_of, horizon_end, upcoming)
    monthly_points = _build_monthly_points(opening_balance, as_of, horizon_end, upcoming)
    provisional_years = tuple(sorted(provisional_payroll_years))
    latest_rates_year = min(
        skattetrekk.SUPPORTED_TAX_YEARS[-1],
        aga.SUPPORTED_AGA_YEARS[-1],
        feriepenger.SUPPORTED_GRUNNBELOP_YEARS[-1],
    )
    warnings = _build_warnings(
        opening_balance=opening_balance,
        gl_opening_balance=gl_opening_balance,
        lowest_balance=lowest_balance,
        lowest_balance_date=lowest_balance_date,
        goes_negative=goes_negative,
        overdue_receivables_total=overdue_receivables_total,
        overdue_payables_total=overdue_payables_total,
        live_booked_total=live_booked_total,
        gl_vs_live_bank_diff=gl_vs_live_bank_diff,
        pending_psd2_payments_count=pending_psd2_count,
        pending_psd2_payments_total=pending_psd2_total,
        missing_live_balance_warning=missing_live_balance_warning,
        provisional_years=provisional_years,
        latest_rates_year=latest_rates_year,
        missing_fx_currencies=tuple(sorted(missing_fx_currencies)),
    )

    return CashForecast(
        company_id=company.id,
        as_of=as_of,
        horizon_days=clamped_days,
        horizon_end=horizon_end,
        include_recurring=include_recurring,
        include_payroll=include_payroll,
        include_mva=include_mva,
        opening_balance=opening_balance,
        ending_balance=ending_balance,
        lowest_balance=lowest_balance,
        lowest_balance_date=lowest_balance_date,
        goes_negative=goes_negative,
        total_inflows=total_inflows,
        total_outflows=total_outflows,
        net_change=net_change,
        overdue_receivables_total=overdue_receivables_total,
        overdue_payables_total=overdue_payables_total,
        cash_accounts=cash_accounts,
        weekly_points=weekly_points,
        monthly_points=monthly_points,
        events=tuple(upcoming),
        overdue_items=tuple(overdue),
        warnings=warnings,
        opening_balance_source=opening_balance_source,
        gl_opening_balance=gl_opening_balance,
        live_bank_accounts=live_bank_accounts,
        live_booked_total=live_booked_total,
        live_available_total=live_available_total,
        gl_vs_live_bank_diff=gl_vs_live_bank_diff,
        pending_psd2_payments_count=pending_psd2_count,
        pending_psd2_payments_total=pending_psd2_total,
        provisional=bool(provisional_years),
        provisional_years=provisional_years,
    )
