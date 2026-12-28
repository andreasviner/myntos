"""Cash Flow Forecast API (likviditetsprognose, Tier 3 #45).

``GET /companies/{company_id}/likviditet``
    Deterministic, øre-exact multi-month cash flow forecast derived live from
    the ledger, open customer/supplier invoices, recurring invoice templates,
    MVA balances, and payroll obligations.
``GET /companies/{company_id}/likviditet/csv``
    Norwegian Excel CSV export (UTF-8 BOM, semicolon delimiter, comma decimals)
    of the same forecast.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel

from myntos.api.deps import KEY_READ, CurrentCompany, DbSession, can_see_psd2
from myntos.api.files import file_response
from myntos.core.formatting import filename_orgnr
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.likviditet import export as likviditet_export
from myntos.domain.likviditet import service as likviditet_service

router = APIRouter(tags=["likviditet"])

HorizonDaysQuery = Annotated[
    int,
    Query(
        ge=likviditet_service.MIN_HORIZON_DAYS,
        le=likviditet_service.MAX_HORIZON_DAYS,
        description="Forecast horizon in days (7-365, typical values 30, 60, 90, 180).",
    ),
]
IncludeRecurringQuery = Annotated[
    bool,
    Query(
        description=(
            "Include projected cash inflows from active recurring invoice templates "
            "(«faste fakturaer»)."
        ),
    ),
]
IncludePayrollQuery = Annotated[
    bool,
    Query(
        description=(
            "Include unpaid payroll liabilities (2930, 2600, 2770) and projected monthly "
            "net pay, forskuddstrekk (2026 next-business-day rule), and bimonthly AGA."
        ),
    ),
]
IncludeMvaQuery = Annotated[
    bool,
    Query(
        description=(
            "Include net VAT settlements from unfiled open VAT periods (2700/2710) and "
            "unpaid settled VAT on 2740 Oppgjørskonto mva, placed on statutory MVA deadlines."
        ),
    ),
]
UseLiveBankBalanceQuery = Annotated[
    bool,
    Query(
        description=(
            "Start the forecast from the last balance of connected bank accounts (PSD2 or a "
            "direct bank connection; available NOK balance, or booked NOK balance when that is "
            "all the bank gives) instead of the GL bank balance. Falls back cleanly to GL with "
            "a warning when no connected account has a NOK balance."
        ),
    ),
]


# --- Schemas ------------------------------------------------------------------------


class CashAccountBalanceResponse(BaseModel):
    account_number: str
    description: str
    balance: Decimal


class LiveBankAccountSnapshotResponse(BaseModel):
    connected_account_id: int | None
    name: str | None
    account: str | None
    currency: str
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_fetched_at: datetime | None
    last_synced_at: datetime | None
    consent_status: str | None
    balance_date: date | None


class CashForecastEventResponse(BaseModel):
    event_date: date
    category: str
    category_label: str
    description: str
    counterparty: str | None
    reference: str | None
    amount: Decimal
    is_projected: bool
    is_overdue: bool
    source_route: str
    source_id: int | None
    currency_note: str | None
    is_provisional: bool = False


class CashForecastPointResponse(BaseModel):
    period: str
    label: str
    start_date: date
    end_date: date
    opening_balance: Decimal
    inflows: Decimal
    outflows: Decimal
    net_change: Decimal
    closing_balance: Decimal
    event_count: int


class CashForecastResponse(BaseModel):
    company_id: int
    as_of: date
    horizon_days: int
    horizon_end: date
    include_recurring: bool
    include_payroll: bool
    include_mva: bool
    opening_balance: Decimal
    ending_balance: Decimal
    lowest_balance: Decimal
    lowest_balance_date: date
    goes_negative: bool
    total_inflows: Decimal
    total_outflows: Decimal
    net_change: Decimal
    overdue_receivables_total: Decimal
    overdue_payables_total: Decimal
    cash_accounts: list[CashAccountBalanceResponse]
    weekly_points: list[CashForecastPointResponse]
    monthly_points: list[CashForecastPointResponse]
    events: list[CashForecastEventResponse]
    overdue_items: list[CashForecastEventResponse]
    warnings: list[str]
    opening_balance_source: Literal["gl", "live_bank"] = "gl"
    gl_opening_balance: Decimal
    live_bank_accounts: list[LiveBankAccountSnapshotResponse] = []
    live_booked_total: Decimal | None = None
    live_available_total: Decimal | None = None
    gl_vs_live_bank_diff: Decimal | None = None
    pending_psd2_payments_count: int = 0
    pending_psd2_payments_total: Decimal = Decimal("0.00")
    provisional: bool = False
    provisional_years: list[int] = []


def _event_resp(ev: likviditet_service.CashForecastEvent) -> CashForecastEventResponse:
    return CashForecastEventResponse(
        event_date=ev.event_date,
        category=ev.category.value,
        category_label=ev.category_label,
        description=ev.description,
        counterparty=ev.counterparty,
        reference=ev.reference,
        amount=ev.amount,
        is_projected=ev.is_projected,
        is_overdue=ev.is_overdue,
        source_route=ev.source_route,
        source_id=ev.source_id,
        currency_note=ev.currency_note,
        is_provisional=ev.is_provisional,
    )


def _point_resp(pt: likviditet_service.CashForecastPoint) -> CashForecastPointResponse:
    return CashForecastPointResponse(
        period=pt.period,
        label=pt.label,
        start_date=pt.start_date,
        end_date=pt.end_date,
        opening_balance=pt.opening_balance,
        inflows=pt.inflows,
        outflows=pt.outflows,
        net_change=pt.net_change,
        closing_balance=pt.closing_balance,
        event_count=pt.event_count,
    )


def _forecast_resp(forecast: likviditet_service.CashForecast) -> CashForecastResponse:
    return CashForecastResponse(
        company_id=forecast.company_id,
        as_of=forecast.as_of,
        horizon_days=forecast.horizon_days,
        horizon_end=forecast.horizon_end,
        include_recurring=forecast.include_recurring,
        include_payroll=forecast.include_payroll,
        include_mva=forecast.include_mva,
        opening_balance=forecast.opening_balance,
        ending_balance=forecast.ending_balance,
        lowest_balance=forecast.lowest_balance,
        lowest_balance_date=forecast.lowest_balance_date,
        goes_negative=forecast.goes_negative,
        total_inflows=forecast.total_inflows,
        total_outflows=forecast.total_outflows,
        net_change=forecast.net_change,
        overdue_receivables_total=forecast.overdue_receivables_total,
        overdue_payables_total=forecast.overdue_payables_total,
        cash_accounts=[
            CashAccountBalanceResponse(
                account_number=acc.account_number,
                description=acc.description,
                balance=acc.balance,
            )
            for acc in forecast.cash_accounts
        ],
        weekly_points=[_point_resp(pt) for pt in forecast.weekly_points],
        monthly_points=[_point_resp(pt) for pt in forecast.monthly_points],
        events=[_event_resp(ev) for ev in forecast.events],
        overdue_items=[_event_resp(ev) for ev in forecast.overdue_items],
        warnings=list(forecast.warnings),
        opening_balance_source=forecast.opening_balance_source,
        gl_opening_balance=forecast.gl_opening_balance,
        live_bank_accounts=[
            LiveBankAccountSnapshotResponse(
                connected_account_id=acc.connected_account_id,
                name=acc.name,
                account=acc.account,
                currency=acc.currency,
                booked_balance=acc.booked_balance,
                available_balance=acc.available_balance,
                balance_fetched_at=acc.balance_fetched_at,
                last_synced_at=acc.last_synced_at,
                consent_status=acc.consent_status,
                balance_date=acc.balance_date,
            )
            for acc in forecast.live_bank_accounts
        ],
        live_booked_total=forecast.live_booked_total,
        live_available_total=forecast.live_available_total,
        gl_vs_live_bank_diff=forecast.gl_vs_live_bank_diff,
        pending_psd2_payments_count=forecast.pending_psd2_payments_count,
        pending_psd2_payments_total=forecast.pending_psd2_payments_total,
        provisional=forecast.provisional,
        provisional_years=list(forecast.provisional_years),
    )


# --- Routes -------------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/likviditet",
    summary="Cash flow forecast (likviditetsprognose)",
    openapi_extra=KEY_READ,
)
async def get_cash_forecast(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    dager: HorizonDaysQuery = likviditet_service.DEFAULT_HORIZON_DAYS,
    inkluder_faste: IncludeRecurringQuery = True,
    inkluder_lonn: IncludePayrollQuery = True,
    inkluder_mva: IncludeMvaQuery = True,
    bruk_banksaldo: UseLiveBankBalanceQuery = False,
) -> CashForecastResponse:
    """Compute a live, deterministic Cash Flow Forecast («likviditetsprognose»).

    Derives the company's expected bank balance over ``[as_of, as_of + dager]``
    directly from live ledger data in exact NOK decimal strings (nothing is
    stored separately, so the forecast can never drift from the books):

    - **Opening cash balance** (``opening_balance``): sum of posted ledger lines
      up to ``as_of`` across 1920 Bankinnskudd, 1900 Kontanter, any other 19xx
      asset cash accounts, and any account marked ``is_bank_account``
      (always preserved in ``gl_opening_balance``). When ``bruk_banksaldo=true``
      and a connected bank account has a stored NOK balance, starts from
      ``live_available_total`` (or ``live_booked_total``) and sets
      ``opening_balance_source="live_bank"``.
    - **Bank context** (when the bank is connected, over PSD2 or directly): returns
      stored per-account balances (``live_bank_accounts``; ``connected_account_id``
      and ``consent_status`` are null for a direct bank connection), NOK totals
      (``live_booked_total``, ``live_available_total``), GL-vs-bank difference
      (``gl_vs_live_bank_diff``), and non-final outgoing PSD2 payments
      (``pending_psd2_payments_count``, ``pending_psd2_payments_total``).
    - **Open customer invoices** (``kundefordring``, 1500): remaining unpaid NOK
      receivable (including foreign-currency invoices restated at their locked
      NOK value) placed on ``due_date``.
    - **Open supplier invoices and credit notes** (``leverandorgjeld``, 2400):
      remaining unpaid amounts placed on ``due_date`` (negative for invoices,
      positive for supplier credit notes).
    - **Recurring invoice templates** (``fast_faktura``, when
      ``inkluder_faste=true``): active recurring schedules projected across the
      horizon on ``next_issue_date + payment_terms_days``.
    - **MVA settlements** (``mva``, when ``inkluder_mva=true`` and the company
      is VAT-registered): unsettled VAT periods (2700/2710) plus any unpaid
      settled VAT on 2740 Oppgjørskonto mva, placed on statutory Norwegian MVA
      deadlines (shifted off weekends and Norwegian public holidays).
    - **Payroll obligations** (``lonn``, ``forskuddstrekk``, ``aga``, when
      ``inkluder_lonn=true``): unpaid posted balances on 2930/2600/2770 plus
      projected monthly net pay on ``default_payday_day``, forskuddstrekk on the
      next Norwegian business day after payday (2026 reform), and bimonthly AGA
      on the 15th of odd months (holiday-adjusted), without double-counting
      already-posted payroll runs.

    Overdue open items (due dates before ``as_of``) are returned separately in
    ``overdue_items`` with ``overdue_receivables_total`` and
    ``overdue_payables_total`` so they never distort ``opening_balance``.

    Sign convention: in ``events`` and ``overdue_items``, positive ``amount``
    is a cash inflow and negative ``amount`` is a cash outflow. Summary totals
    ``total_inflows``, ``total_outflows``, ``overdue_receivables_total`` and
    ``overdue_payables_total`` are non-negative magnitudes.

    Needs ``ledger:read`` (readable by ``revisor`` and ``viewer``); a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    show_psd2 = can_see_psd2(request, context)
    forecast = await likviditet_service.build_cash_forecast(
        db,
        context.company,
        horizon_days=dager,
        include_recurring=inkluder_faste,
        include_payroll=inkluder_lonn,
        include_mva=inkluder_mva,
        use_live_bank_balance=bruk_banksaldo,
        include_psd2=show_psd2,
    )
    return _forecast_resp(forecast)


@router.get(
    "/companies/{company_id}/likviditet/csv",
    summary="Download cash flow forecast as Norwegian Excel CSV",
    openapi_extra=KEY_READ,
)
async def get_cash_forecast_csv(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    dager: HorizonDaysQuery = likviditet_service.DEFAULT_HORIZON_DAYS,
    inkluder_faste: IncludeRecurringQuery = True,
    inkluder_lonn: IncludePayrollQuery = True,
    inkluder_mva: IncludeMvaQuery = True,
    bruk_banksaldo: UseLiveBankBalanceQuery = False,
) -> Response:
    """Download the Cash Flow Forecast («likviditetsprognose») as Norwegian Excel CSV.

    UTF-8 with BOM, semicolon delimiter, Norwegian comma decimals, CRLF endings,
    and spreadsheet formula-injection protection on untrusted free-text columns.
    Contains summary KPIs, bank account breakdown, balances of connected bank
    accounts, weekly and monthly timelines, chronological cash events with
    running balance, and any overdue open items.

    Needs ``ledger:read`` (readable by ``revisor`` and ``viewer``); a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    show_psd2 = can_see_psd2(request, context)
    forecast = await likviditet_service.build_cash_forecast(
        db,
        context.company,
        horizon_days=dager,
        include_recurring=inkluder_faste,
        include_payroll=inkluder_lonn,
        include_mva=inkluder_mva,
        use_live_bank_balance=bruk_banksaldo,
        include_psd2=show_psd2,
    )
    content = likviditet_export.render_cash_forecast_csv(context.company, forecast)
    slug = filename_orgnr(context.company.orgnr, company_id=context.company.id)
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename=f"likviditetsprognose-{slug}-{forecast.as_of.isoformat()}.csv",
        disposition="attachment",
        fallback="likviditetsprognose.csv",
    )
