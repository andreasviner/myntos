"""Multi-month Cash Flow Forecast (likviditetsprognose), derived from live books.

Nothing here is stored in the database and nothing mutates the ledger: every
figure is computed deterministically in exact ``Decimal`` øre directly from
posted GL balances, open customer invoices (1500), open supplier invoices and
credit notes (2400), active recurring invoice templates, VAT balances
(2700/2710/2740), and payroll settings/employees/runs (2930/2600/2770).

Key design invariants:
- **Opening cash balance** equals the exact sum of posted lines up to ``today``
  across ``PAYMENT_ACCOUNTS`` (1920, 1900), any account explicitly marked
  ``is_bank_account``, and any 19xx asset cash account in the company's chart.
- **Overdue open items** (due dates strictly before ``today``) are reported in
  ``overdue_items`` with summary totals (``overdue_receivables_total`` and
  ``overdue_payables_total``) and surfaced in warnings, without distorting the
  opening cash balance or assuming immediate settlement today.
- **Zero double-counting on MVA and payroll:** unsettled VAT terms on 2700/2710
  automatically zero out when settled onto 2740; posted payroll months are
  excluded from forward projection so booked balances on 2930/2600/2770 are
  never counted alongside projected monthly runs.
- **2026 Norwegian statutory deadlines:** forskuddstrekk follows the 2026
  «Fremtidens innkreving» reform (next Norwegian business day after payday),
  AGA is paid bimonthly on the 15th of odd months (holiday-adjusted), and MVA
  uses ``domain/mva/periods.py`` + ``core/holidays.py``.
"""

from __future__ import annotations

from myntos.domain.likviditet.recurring import _recurring_payable_nok as _recurring_payable_nok
from myntos.domain.likviditet.service.balances import _live_psd2_context, _opening_cash_accounts
from myntos.domain.likviditet.service.forecast import build_cash_forecast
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
    _ACTIVE_CONSENT_STATUSES,
    _AGA_TERM_LABELS,
    _FINAL_PSD2_PAYMENT_STATUSES,
    _MAX_RECURRING_STEPS,
    _MONTH_NAMES_NB,
    _MVA_OVERDUE_LOOKBACK_DAYS,
    _OSLO,
    CATEGORY_LABELS,
    DEFAULT_HORIZON_DAYS,
    LIVE_BANK_DIFF_WARNING_THRESHOLD,
    MAX_HORIZON_DAYS,
    MIN_HORIZON_DAYS,
    OVERDUE_RECEIVABLES_WARNING_THRESHOLD,
    CashAccountBalance,
    CashForecast,
    CashForecastEvent,
    CashForecastPoint,
    ForecastCategory,
    LiveBankAccountSnapshot,
    _aga_term_label,
    _kroner,
    _next_month,
    _to_decimal,
    today_in_norway,
)

__all__ = [
    "CATEGORY_LABELS",
    "DEFAULT_HORIZON_DAYS",
    "LIVE_BANK_DIFF_WARNING_THRESHOLD",
    "MAX_HORIZON_DAYS",
    "MIN_HORIZON_DAYS",
    "OVERDUE_RECEIVABLES_WARNING_THRESHOLD",
    "_ACTIVE_CONSENT_STATUSES",
    "_AGA_TERM_LABELS",
    "_FINAL_PSD2_PAYMENT_STATUSES",
    "_MAX_RECURRING_STEPS",
    "_MONTH_NAMES_NB",
    "_MVA_OVERDUE_LOOKBACK_DAYS",
    "_OSLO",
    "CashAccountBalance",
    "CashForecast",
    "CashForecastEvent",
    "CashForecastPoint",
    "ForecastCategory",
    "LiveBankAccountSnapshot",
    "_aga_term_label",
    "_build_monthly_points",
    "_build_warnings",
    "_build_weekly_points",
    "_customer_invoice_events",
    "_kroner",
    "_live_psd2_context",
    "_lowest_daily_balance",
    "_mva_events",
    "_next_month",
    "_opening_cash_accounts",
    "_payroll_events",
    "_recurring_invoice_events",
    "_recurring_payable_nok",
    "_supplier_invoice_events",
    "_to_decimal",
    "build_cash_forecast",
    "today_in_norway",
]
