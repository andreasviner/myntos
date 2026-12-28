"""High-level ZTL V2 PSD2 orchestration services for Myntos.

Coordinates company onboarding, BankID bank consent, AIS account discovery,
real-time balances, live transaction sync into ``BankStatement`` /
``BankStatementLine``, domestic & cross-border/FX payment initiation, payroll
initiation, separate SCA approval, status polling, cancellation, paid-plan
gating, and idempotent inbound webhook handling.

Every company-scoped query filters strictly on ``company.id``
(``docs/company-isolation.md``), money is ``Decimal`` end-to-end, and logs
never include secrets, tokens, account numbers, or national IDs.
"""

from __future__ import annotations

from myntos.core.clock import utc_now

from ._common import (
    _OSLO_TZ,
    ACTIVE_CONSENT_STATUSES,
    FINAL_ONBOARDING_STATUSES,
    FINAL_PAYMENT_STATUSES,
    ApproveInstructionsResult,
    BookPsd2PaymentResult,
    CancelInstructionResult,
    DeactivateSubscriptionResult,
    ExpiringConsentSummary,
    FxValidationResult,
    InitiatePaymentsResult,
    InitiatePayrollResult,
    InitiatePayrollRunResult,
    OpenBankingOverview,
    PaymentFeeStatus,
    PaymentLineInput,
    PaymentProgressPdfResult,
    PayrollRecipientInput,
    PlanAccessInfo,
    SupportedCompanyTypesInfo,
    SyncAllAccountItem,
    SyncAllAccountsResult,
    SyncTransactionsResult,
    WebhookHandlingResult,
    _dispatch_bank_webhook_best_effort,
    logger,
    oslo_now,
)
from .approvals import (
    approve_payment_instructions,
    archive_payment_progress_pdf,
    cancel_payment_instruction,
    download_payment_progress_pdf,
    get_payment_instruction,
    list_payment_instructions,
    refresh_fx_quote,
    refresh_payment_instruction_status,
    validate_cross_border_payment_preflight,
)
from .booking import book_completed_payment_instruction
from .consents import (
    _normalise_bban,
    create_ztl_consent,
    fetch_connected_account_entry_details,
    get_company_consent,
    get_connected_account,
    get_stored_connected_account_entry_details,
    list_connected_accounts,
    refresh_consent_accounts,
    refresh_consent_status,
    register_connected_account_as_company_bank_account,
    revoke_company_consent,
    set_consent_auto_sync,
)
from .gating import (
    PSD2_FEE_TERMS_VERSION,
    accept_payment_fee_agreement,
    evaluate_plan_access,
    get_payment_fee_status,
    record_completed_payment_fees,
    require_payment_fee_agreement,
    require_plan_access,
    revoke_payment_fee_agreement,
)
from .onboarding import (
    OnboardingCapabilities,
    cancel_company_onboarding,
    deactivate_company_subscription,
    get_latest_onboarding,
    get_onboarding_capabilities,
    get_supported_company_types,
    refresh_onboarding_status,
    start_international_payments_enablement,
    start_or_resume_onboarding,
)
from .overview import get_open_banking_overview
from .payments import (
    _build_domestic_payload,
    initiate_payments,
    initiate_payments_from_batch,
)
from .payroll import (
    initiate_payroll,
    initiate_payroll_from_run,
)
from .sync import (
    fetch_connected_account_balance,
    sync_all_company_accounts,
    sync_connected_account_transactions,
)
from .timing import (
    evaluate_cross_border_timing,
    evaluate_salary_timing,
)
from .webhooks import process_ztl_webhook_event
from .workflow_payments import (
    initiate_mva_filing_payment,
    initiate_supplier_invoice_payments,
    initiate_tax_claim_payment,
)

__all__ = [
    "ACTIVE_CONSENT_STATUSES",
    "FINAL_ONBOARDING_STATUSES",
    "FINAL_PAYMENT_STATUSES",
    "PSD2_FEE_TERMS_VERSION",
    "_OSLO_TZ",
    "ApproveInstructionsResult",
    "BookPsd2PaymentResult",
    "CancelInstructionResult",
    "DeactivateSubscriptionResult",
    "ExpiringConsentSummary",
    "FxValidationResult",
    "InitiatePaymentsResult",
    "InitiatePayrollResult",
    "InitiatePayrollRunResult",
    "OnboardingCapabilities",
    "OpenBankingOverview",
    "PaymentFeeStatus",
    "PaymentLineInput",
    "PaymentProgressPdfResult",
    "PayrollRecipientInput",
    "PlanAccessInfo",
    "SupportedCompanyTypesInfo",
    "SyncAllAccountItem",
    "SyncAllAccountsResult",
    "SyncTransactionsResult",
    "WebhookHandlingResult",
    "_build_domestic_payload",
    "_dispatch_bank_webhook_best_effort",
    "_normalise_bban",
    "accept_payment_fee_agreement",
    "approve_payment_instructions",
    "archive_payment_progress_pdf",
    "book_completed_payment_instruction",
    "cancel_company_onboarding",
    "cancel_payment_instruction",
    "create_ztl_consent",
    "deactivate_company_subscription",
    "download_payment_progress_pdf",
    "evaluate_cross_border_timing",
    "evaluate_plan_access",
    "evaluate_salary_timing",
    "fetch_connected_account_balance",
    "fetch_connected_account_entry_details",
    "get_company_consent",
    "get_connected_account",
    "get_latest_onboarding",
    "get_onboarding_capabilities",
    "get_open_banking_overview",
    "get_payment_fee_status",
    "get_payment_instruction",
    "get_stored_connected_account_entry_details",
    "get_supported_company_types",
    "initiate_mva_filing_payment",
    "initiate_payments",
    "initiate_payments_from_batch",
    "initiate_payroll",
    "initiate_payroll_from_run",
    "initiate_supplier_invoice_payments",
    "initiate_tax_claim_payment",
    "list_connected_accounts",
    "list_payment_instructions",
    "logger",
    "oslo_now",
    "process_ztl_webhook_event",
    "record_completed_payment_fees",
    "refresh_consent_accounts",
    "refresh_consent_status",
    "refresh_fx_quote",
    "refresh_onboarding_status",
    "refresh_payment_instruction_status",
    "register_connected_account_as_company_bank_account",
    "require_payment_fee_agreement",
    "require_plan_access",
    "revoke_company_consent",
    "revoke_payment_fee_agreement",
    "set_consent_auto_sync",
    "start_international_payments_enablement",
    "start_or_resume_onboarding",
    "sync_all_company_accounts",
    "sync_connected_account_transactions",
    "utc_now",
    "validate_cross_border_payment_preflight",
]
