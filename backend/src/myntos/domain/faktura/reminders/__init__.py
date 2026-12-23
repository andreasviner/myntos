"""Norwegian statutory invoice reminders (purring, inkassovarsel), default interest,
and bad-debt write-offs (tap på fordring, konto 7830).

Legal basis encoded here:

1. **Inkassoforskriften § 1-2 (purregebyr / inkassovarsel fee):**
   A reminder fee may only be charged when the notice is sent at least 14 days
   after the original due date and grants at least a 14-day new payment deadline.
   Since 1 October 2020 (forskrift 12. juni 2020 nr. 1221), the fee is capped at
   **1/20 of the current inkassosats** (reduced from the pre-2020 1/10 cap),
   rounded half-up to the nearest whole krone:
   - 2020-10-01 to 2025-12-31: inkassosats 700 kr -> max 35.00 kr (700 / 20)
   - From 2026-01-01: inkassosats 750 kr -> max 38.00 kr (750 / 20 = 37.50 -> 38)

2. **Inkassoforskriften § 1-3 (maximum fee-bearing notices):**
   At most two fee-bearing pre-collection notices may be charged per claim
   (either two ``purring``, or one ``purring`` plus one ``inkassovarsel``; at
   most one fee-bearing ``inkassovarsel``), and each subsequent fee-bearing
   notice requires at least 14 days after the previous one. Further reminders
   remain allowed with ``fee_amount = 0.00``.

3. **Inkassoloven § 9 (inkassovarsel):**
   May be sent earliest 14 days after original due date, must grant at least a
   14-day payment deadline, and must state in writing that failure to pay may
   lead to debt collection with additional costs (:data:`INKASSOVARSEL_STATUTORY_TEXT`).

4. **Forsinkelsesrenteloven § 3 (forsinkelsesrente):**
   Finansdepartementet sets the statutory annual interest rate every 1 January
   and 1 July (Norges Bank policy rate + 8 percentage points). Interest accrues
   strictly on remaining unpaid invoice principal (never compounding prior
   interest or fees), computed day-by-day as ``(principal * rate * days) / 365``
   and rounded half-up to øre. Each interest-bearing reminder bills only the
   increment since the previous interest-bearing reminder so interest is never
   double-booked.

5. **Merverdiavgiftsloven § 4-7 (tap på fordring):**
   When an unpaid receivable is written off as finally lost, account 1500 is
   credited for the open balance (with ``party`` and ``settles_document_pk``),
   7830 is debited for the net loss, and output VAT originally charged on the
   unpaid portion is reclaimed on 2710 via ``vat_specification = 'tapPåKrav'``
   (codes 1/11/12/13) when the company is VAT-registered. Because the MVA
   aggregator reads every posted line carrying ``vat_specification``, this
   integrates cleanly with the MVA-melding with zero double-deduction.
"""

from __future__ import annotations

from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.faktura.reminders_pdf import (
    INKASSOVARSEL_STATUTORY_TEXT,
    INKASSOVARSEL_STATUTORY_TEXT_EN,
)

from .eligibility import (
    _check_money_precision,
    _compute_eligibility,
    _evaluate_reminder,
    _fee_eligibility,
    _load_reminders,
    _load_reminders_batch,
    _notice_history_stats,
    _remaining_principal,
    _require_active_accounts,
)
from .rates import (
    _DAYS_IN_YEAR,
    _DESCRIPTION_LENGTH,
    _KIND_VOUCHER_LABELS,
    _KRONE,
    _MAX_NOTE_LENGTH,
    _MAX_REASON_LENGTH,
    _OUTPUT_TO_INPUT_VAT_CODE,
    DEFAULT_INFORMAL_PAYMENT_DEADLINE_DAYS,
    DEFAULT_INTEREST_RATES,
    INKASSOSATS_ENACTED_THROUGH,
    INKASSOSATS_SCHEDULE,
    MAX_FEE_BEARING_NOTICES,
    MIN_DAYS_BEFORE_FEE,
    MIN_DAYS_BEFORE_INKASSOVARSEL,
    MIN_STATUTORY_PAYMENT_DEADLINE_DAYS,
    ReminderEligibility,
    ReminderPreview,
    ReminderRecord,
    WriteOffResult,
    WriteOffVatLine,
    calculate_default_interest,
    inkassosats_on,
    inkassosats_status_on,
    max_purregebyr_on,
    statutory_interest_rate_on,
)
from .service import (
    create_reminder,
    get_reminder_pdf,
    list_reminders_and_eligibility,
    preview_reminder,
)
from .write_off import (
    _group_invoice_gross,
    _subtract_credit_note_groups,
    write_off_invoice,
)

__all__ = [
    "DEFAULT_INFORMAL_PAYMENT_DEADLINE_DAYS",
    "DEFAULT_INTEREST_RATES",
    "INKASSOSATS_ENACTED_THROUGH",
    "INKASSOSATS_SCHEDULE",
    "INKASSOVARSEL_STATUTORY_TEXT",
    "INKASSOVARSEL_STATUTORY_TEXT_EN",
    "MAX_FEE_BEARING_NOTICES",
    "MIN_DAYS_BEFORE_FEE",
    "MIN_DAYS_BEFORE_INKASSOVARSEL",
    "MIN_STATUTORY_PAYMENT_DEADLINE_DAYS",
    "_DAYS_IN_YEAR",
    "_DESCRIPTION_LENGTH",
    "_KIND_VOUCHER_LABELS",
    "_KRONE",
    "_MAX_NOTE_LENGTH",
    "_MAX_REASON_LENGTH",
    "_OUTPUT_TO_INPUT_VAT_CODE",
    "ReminderEligibility",
    "ReminderPreview",
    "ReminderRecord",
    "WriteOffResult",
    "WriteOffVatLine",
    "_check_money_precision",
    "_compute_eligibility",
    "_evaluate_reminder",
    "_fee_eligibility",
    "_group_invoice_gross",
    "_load_reminders",
    "_load_reminders_batch",
    "_notice_history_stats",
    "_remaining_principal",
    "_require_active_accounts",
    "_subtract_credit_note_groups",
    "calculate_default_interest",
    "create_reminder",
    "get_reminder_pdf",
    "inkassosats_on",
    "inkassosats_status_on",
    "list_reminders_and_eligibility",
    "max_purregebyr_on",
    "preview_reminder",
    "statutory_interest_rate_on",
    "today_in_norway",
    "write_off_invoice",
]
