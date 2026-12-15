"""Statutory bookkeeping specifications (bokføringsloven § 5).

Read-only, deterministic, Decimal-exact reports derived directly from posted
ledger lines, strictly scoped to one company:

- **Saldobalanse** (trial balance) for any date range ``[fra, til]``
- **Hovedbok** (general ledger / kontospesifikasjon) for any date range,
  optionally narrowed to one account
- **Kunde- og leverandørspesifikasjon** (sub-ledger open items & aging) as of
  any cutoff date ``per``, reconciling to the control account (1500/2400) to
  the exact øre
- **MVA-spesifikasjon** (VAT report) for any date range, grouped by SAF-T VAT
  code with underlying posted voucher lines

Every monetary calculation uses :class:`~decimal.Decimal` in øre. No floats
touch any amount.

Journal semantics match :mod:`myntos.domain.ledger.report` and
:mod:`myntos.saft.service`:

- The ``IB`` (opening balance) journal dated on or before ``fra`` is treated as
  opening balance rather than period movement, so a full-year trial balance or
  general ledger shows carried-in balances in IB and the year's operational
  activity in period debit/credit.
- The ``AVS`` (year-end closing) journal is part of the ledger on its closing
  date: closing moves a finished year's result from P&L/disposition accounts to
  equity so the following year opens with zero undisposed prior-year result.
- Profit-and-loss accounts reset to zero at the start of every financial year
  (``date(fra.year, 1, 1)``). If an earlier year has not yet been closed, its
  undisposed net result is surfaced as a clearly marked derived equity row in
  the trial balance so opening and closing totals prove ``debit == credit``
  without altering any real account's ledger balance.
"""

from __future__ import annotations

from myntos.domain.ledger.statutory.common import (
    _OSLO,
    ZERO,
    _record_sort_key,
    _to_decimal,
    default_period,
    resolve_period,
    today_in_norway,
)
from myntos.domain.ledger.statutory.general_ledger import (
    GeneralLedger,
    GeneralLedgerAccount,
    GeneralLedgerLine,
    general_ledger,
)
from myntos.domain.ledger.statutory.subledger import (
    AgingBreakdown,
    OpenItem,
    SubledgerPartyRow,
    SubledgerReport,
    SubledgerTotals,
    _bucket_for_days,
    _compute_party_open_items,
    _MutableOpenItem,
    _RawSubledgerLine,
    subledger,
)
from myntos.domain.ledger.statutory.trial_balance import (
    TrialBalance,
    TrialBalanceRow,
    TrialBalanceTotals,
    trial_balance,
)
from myntos.domain.ledger.statutory.vat_report import (
    VatLineDetail,
    VatReport,
    VatSummaryRow,
    _VatBucket,
    vat_report,
)

__all__ = [
    "ZERO",
    "_OSLO",
    "AgingBreakdown",
    "GeneralLedger",
    "GeneralLedgerAccount",
    "GeneralLedgerLine",
    "OpenItem",
    "SubledgerPartyRow",
    "SubledgerReport",
    "SubledgerTotals",
    "TrialBalance",
    "TrialBalanceRow",
    "TrialBalanceTotals",
    "VatLineDetail",
    "VatReport",
    "VatSummaryRow",
    "_MutableOpenItem",
    "_RawSubledgerLine",
    "_VatBucket",
    "_bucket_for_days",
    "_compute_party_open_items",
    "_record_sort_key",
    "_to_decimal",
    "default_period",
    "general_ledger",
    "resolve_period",
    "subledger",
    "today_in_norway",
    "trial_balance",
    "vat_report",
]
