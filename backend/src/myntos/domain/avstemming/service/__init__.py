"""Period and year-end reconciliation center (Tier 3 #43).

Computes 6 deterministic, øre-exact ledger reconciliation checks as of a cutoff
date ``as_of`` (defaulting to ``31.12.<year>`` for past years and today in
Norway for the current year), strictly scoped to one company:

1. **Bank (1920):** GL closing balance on ``1920`` vs. latest imported
   ``camt.053`` bank statement closing balance on or before ``as_of``, plus
   count and list of unmatched bank lines.
2. **Kundereskontro (1500):** GL ``1500`` balance vs. sum of open customer
   receivables via :func:`myntos.domain.ledger.statutory.subledger`.
3. **Leverandørreskontro (2400):** GL ``2400`` balance vs. sum of open supplier
   payables via :func:`myntos.domain.ledger.statutory.subledger`.
4. **Merverdiavgift (2700/2710/2711/2740):** open VAT clearing balances,
   unfiled ended MVA terms, post-filing ledger changes, uncoded direct VAT
   postings, and unexplained ``2740`` balances.
5. **Lønn, skattetrekk, AGA og feriepenger (5000/2600/2770/2940):** A07 or
   accepted A-melding totals vs. ``LONN`` ledger via
   :mod:`myntos.amelding.service`, plus accrued ``2940 Skyldige feriepenger``
   vs. cumulative posted payroll holiday-pay accruals. Marked
   ``ikke_relevant`` for zero-employee companies with zero payroll balances.
6. **Skatt og Skatteetaten (2500/2540):** ``2500`` and ``2540`` ledger balances
   and, when ``include_skatteetaten=True``, live open Skatteetaten claims via
   :func:`myntos.domain.skatt.krav.fetch_for_company`.
"""

from __future__ import annotations

from myntos.domain.avstemming.service.report import build_reconciliation
from myntos.domain.avstemming.service.types import (
    BankCheckDetails,
    CheckStatus,
    DetailMetric,
    MvaCheckDetails,
    MvaTermRow,
    PayrollCheckDetails,
    Psd2AccountReconciliationSnapshot,
    ReconciliationCheck,
    ReconciliationReport,
    ReconciliationSummary,
    TaxCheckDetails,
    UnmatchedBankLineRow,
)

__all__ = [
    "BankCheckDetails",
    "CheckStatus",
    "DetailMetric",
    "MvaCheckDetails",
    "MvaTermRow",
    "PayrollCheckDetails",
    "Psd2AccountReconciliationSnapshot",
    "ReconciliationCheck",
    "ReconciliationReport",
    "ReconciliationSummary",
    "TaxCheckDetails",
    "UnmatchedBankLineRow",
    "build_reconciliation",
]
