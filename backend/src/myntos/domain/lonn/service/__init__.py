"""Payroll (lønn) domain service: settings, employees, runs, posting, reversals, payslips.

All database queries are strictly scoped to ``company.id`` (docs/company-isolation.md).
Nothing here commits; the request owns the transaction boundary.

Key legal & accounting invariants enforced here:
- **2026 Forskuddstrekk Reform («Fremtidens innkreving»):** mandatory 1950
  Skattetrekkskonto is abolished. Forskuddstrekk sits on 2600 until paid directly
  to Skatteetaten (7694 05 24802) at latest the next Norwegian business day after
  payday. Account 1950 is never created or posted to.
- **Immutability & Period Locks:** posting a payroll run creates one balanced,
  VAT-free voucher in journal ``LONN`` dated on ``payday``, checked through
  ``ledger_service.ensure_financial_year(db, company, payday.year, on=payday)``
  so closed years and locked months refuse both posting and reversal. Posted runs
  are never edited or deleted; corrections go through :func:`reverse_payroll_run`
  with a written reason stored in ``VoucherExplanation``.
- **GDPR:** Employee ``fnr`` is encrypted at rest with Fernet, deduplicated per
  company via keyed HMAC-SHA256, masked in all responses, never logged, and never
  printed on payslip PDFs.
"""

from __future__ import annotations

from myntos.auth.maskinporten.client import get_token_provider

from ._common import (
    _VALID_EMPLOYMENT_TYPES,
    ComputedBenefitLine,
    ComputedDeductionLine,
    ComputedRunLine,
    ComputedVariableLine,
    DraftLineOverridePatch,
    LineOverrideInput,
    LinkedTravelClaimInfo,
    PayrollPreview,
    PlannedVoucherLine,
    ReadyTravelClaim,
    VariableLineInput,
    _active_employments_for_period,
    _default_payday,
    _ensure_payroll_journal,
    ensure_payroll_journal,
    logger,
)
from ._holiday_pay import (
    HolidayPayBalanceState,
    HolidayPaySplitResolution,
    UnderaccruedAge59Notice,
    age_59_feriepenger_catchup_warnings,
    compute_accrued_aga_released,
    compute_holiday_pay_state,
    employee_started_in_year,
    find_underaccrued_age_59_employees,
    is_employee_leaving_in_year,
    negative_net_pay_warnings,
    parse_holiday_pay_earning_year,
    resolve_holiday_pay_split,
)
from .benefits import (
    create_employee_benefit,
    create_employee_deduction,
    create_pay_code,
    delete_employee_benefit,
    delete_employee_deduction,
    delete_pay_code,
    effective_benefit_monthly_value,
    get_employee_benefit,
    get_employee_deduction,
    get_pay_code,
    list_employee_benefits,
    list_employee_deductions,
    list_pay_codes,
    update_employee_benefit,
    update_employee_deduction,
    update_pay_code,
)
from .drafts import (
    PayrollRunPaymentItemStatus,
    PayrollRunPaymentStatus,
    create_payroll_run_draft,
    delete_payroll_run_draft,
    get_payroll_run,
    list_payroll_runs,
    payment_status_by_run,
    update_payroll_run_draft,
)
from .employees import (
    create_employee,
    create_employment,
    get_employee,
    get_employment,
    link_employee_user,
    list_employees,
    update_employee,
    update_employment,
)
from .feriepenger import (
    FeriepengerAdjustmentEmployeeLine,
    FeriepengerAdjustmentHistoryItem,
    FeriepengerAdjustmentPreview,
    FeriepengerAdjustmentResult,
    FeriepengerAdjustmentReversalResult,
    post_feriepenger_adjustment,
    preview_feriepenger_adjustment,
    reverse_feriepenger_adjustment,
    standing_feriepenger_adjustment_total,
    standing_feriepenger_adjustments_by_employee,
)
from .posting import (
    get_payslip_pdf,
    post_payroll_run,
    reverse_payroll_run,
)
from .preview import (
    _ytd_totals_for_year,
    preview_payroll_run,
)
from .settings import (
    get_settings_for_company,
    upsert_settings,
)
from .tax_cards import (
    fetch_skattekort_from_skatteetaten,
    is_skattekort_available,
    set_manual_skattekort,
)
from .voucher_plan import (
    list_ready_travel_claims,
    travel_claims_by_run,
)

__all__ = [
    "_VALID_EMPLOYMENT_TYPES",
    "ComputedBenefitLine",
    "ComputedDeductionLine",
    "ComputedRunLine",
    "ComputedVariableLine",
    "DraftLineOverridePatch",
    "FeriepengerAdjustmentEmployeeLine",
    "FeriepengerAdjustmentHistoryItem",
    "FeriepengerAdjustmentPreview",
    "FeriepengerAdjustmentResult",
    "FeriepengerAdjustmentReversalResult",
    "HolidayPayBalanceState",
    "HolidayPaySplitResolution",
    "LineOverrideInput",
    "LinkedTravelClaimInfo",
    "PayrollPreview",
    "PayrollRunPaymentItemStatus",
    "PayrollRunPaymentStatus",
    "PlannedVoucherLine",
    "ReadyTravelClaim",
    "UnderaccruedAge59Notice",
    "VariableLineInput",
    "_active_employments_for_period",
    "_default_payday",
    "_ensure_payroll_journal",
    "_ytd_totals_for_year",
    "age_59_feriepenger_catchup_warnings",
    "compute_accrued_aga_released",
    "compute_holiday_pay_state",
    "create_employee",
    "create_employee_benefit",
    "create_employee_deduction",
    "create_employment",
    "create_pay_code",
    "create_payroll_run_draft",
    "delete_employee_benefit",
    "delete_employee_deduction",
    "delete_pay_code",
    "delete_payroll_run_draft",
    "effective_benefit_monthly_value",
    "employee_started_in_year",
    "ensure_payroll_journal",
    "fetch_skattekort_from_skatteetaten",
    "find_underaccrued_age_59_employees",
    "get_employee",
    "get_employee_benefit",
    "get_employee_deduction",
    "get_employment",
    "get_pay_code",
    "get_payroll_run",
    "get_payslip_pdf",
    "get_settings_for_company",
    "get_token_provider",
    "is_employee_leaving_in_year",
    "is_skattekort_available",
    "link_employee_user",
    "list_employee_benefits",
    "list_employee_deductions",
    "list_employees",
    "list_pay_codes",
    "list_payroll_runs",
    "list_ready_travel_claims",
    "logger",
    "negative_net_pay_warnings",
    "parse_holiday_pay_earning_year",
    "payment_status_by_run",
    "post_feriepenger_adjustment",
    "post_payroll_run",
    "preview_feriepenger_adjustment",
    "preview_payroll_run",
    "resolve_holiday_pay_split",
    "reverse_feriepenger_adjustment",
    "reverse_payroll_run",
    "set_manual_skattekort",
    "standing_feriepenger_adjustment_total",
    "standing_feriepenger_adjustments_by_employee",
    "travel_claims_by_run",
    "update_employee",
    "update_employee_benefit",
    "update_employee_deduction",
    "update_employment",
    "update_pay_code",
    "update_payroll_run_draft",
    "upsert_settings",
]
