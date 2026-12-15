"""Business logic for accruals (periodisering).

Everything here follows the same transaction boundary as the rest of the domain
layer: nothing commits, so creating a schedule together with its reclassification
voucher and any due installments happens atomically or not at all.

**Posting date convention:** Every monthly release installment is dated the 1st
of its covered month (``YYYY-MM-01``). Using the 1st avoids month-length and
leap-year edge cases (28/29/30/31) and ensures that an installment covering the
current month is immediately due from day 1, so monthly reports in ``/analyse/``
and ``/regnskap/`` reflect the period's cost or revenue right away.

**VAT rule:** Per merverdiavgiftsloven, VAT is reported in full in the original
voucher's MVA term. Accrual vouchers therefore never carry a ``tax_code`` and
spread only the net amount.
"""

from __future__ import annotations

from myntos.domain.ledger.lookups import MAX_EXPLANATION as MAX_EXPLANATION
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.periodisering.service.lifecycle import cancel_schedule, reverse_schedule
from myntos.domain.periodisering.service.planning import (
    _FORBIDDEN_BALANCE_ACCOUNTS,
    _FORBIDDEN_RESULT_ACCOUNTS,
    _KIND_LABELS,
    _START_MONTH_RE,
    DEFAULT_BALANCE_ACCOUNT,
    MAX_CANCEL_REASON,
    MAX_DESCRIPTION,
    MAX_MONTHS,
    MAX_NOTE,
    MIN_EXPLANATION,
    MIN_MONTHS,
    ORE,
    ZERO,
    AccrualInput,
    AccrualPreview,
    InstallmentView,
    PlannedInstallment,
    PreviewWarning,
    ReclassificationPreview,
    ScheduleView,
    _month_end,
    _ResolvedInput,
    build_installment_plan,
    derive_status,
    parse_start_month,
    split_amount,
)
from myntos.domain.periodisering.service.posting import (
    _accrual_journal,
    _post_pair,
    _post_selected_installments,
    _reclassification_explanation,
    _release_explanation,
    _resolve_schedule_accounts_and_meta,
    create_schedule,
    get_schedule_row,
    post_installments,
)
from myntos.domain.periodisering.service.preview import (
    _check_years_readonly,
    _reclassification_preview,
    _resolve_input,
    preview,
)
from myntos.domain.periodisering.service.queries import (
    _hydrate_schedules,
    get_schedule,
    list_schedules,
)

__all__ = [
    "DEFAULT_BALANCE_ACCOUNT",
    "MAX_CANCEL_REASON",
    "MAX_DESCRIPTION",
    "MAX_EXPLANATION",
    "MAX_MONTHS",
    "MAX_NOTE",
    "MIN_EXPLANATION",
    "MIN_MONTHS",
    "ORE",
    "ZERO",
    "_FORBIDDEN_BALANCE_ACCOUNTS",
    "_FORBIDDEN_RESULT_ACCOUNTS",
    "_KIND_LABELS",
    "_START_MONTH_RE",
    "AccrualInput",
    "AccrualPreview",
    "InstallmentView",
    "PlannedInstallment",
    "PreviewWarning",
    "ReclassificationPreview",
    "ScheduleView",
    "_ResolvedInput",
    "_accrual_journal",
    "_check_years_readonly",
    "_hydrate_schedules",
    "_month_end",
    "_post_pair",
    "_post_selected_installments",
    "_reclassification_explanation",
    "_reclassification_preview",
    "_release_explanation",
    "_resolve_input",
    "_resolve_schedule_accounts_and_meta",
    "_write_explanation",
    "build_installment_plan",
    "cancel_schedule",
    "create_schedule",
    "derive_status",
    "get_schedule",
    "get_schedule_row",
    "list_schedules",
    "parse_start_month",
    "post_installments",
    "preview",
    "reverse_schedule",
    "split_amount",
]
