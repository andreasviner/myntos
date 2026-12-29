"""Shared constants, clock indirection, webhook helper, and result dataclasses for ZTL V2."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import (
    date,
    datetime,
)
from decimal import Decimal, InvalidOperation
from typing import (
    Any,
    Literal,
)
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsentStatus,
    BankPaymentFeeEntry,
    BankPaymentInstruction,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import ztl
from myntos.integrations.ztl import ZtlScaChallenge

logger = logging.getLogger("myntos.integrations.ztl_service")

PostIoVerify = Callable[[bool], Awaitable[None]]


def _safe_quantize_amount(raw: Decimal) -> Decimal:
    """Quantize a monetary Decimal to øre, rejecting NaN, Infinity, and overflow exponents."""
    if not raw.is_finite() or abs(raw.adjusted()) > 12:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.")
    try:
        return raw.quantize(ORE)
    except InvalidOperation as error:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.") from error


def _strip_nul(value: str | None) -> str | None:
    """Remove PostgreSQL-illegal NUL bytes from external/webhook strings."""
    if value is None:
        return None
    return value.replace("\x00", "")


def pkg_utc_now() -> datetime:
    """Resolve ``utc_now`` via the package namespace so test monkeypatches take effect."""
    import myntos.integrations.ztl_service as _pkg

    return _pkg.utc_now()


def pkg_oslo_now(now: datetime | None = None) -> datetime:
    """Resolve ``oslo_now`` via the package namespace so test monkeypatches take effect."""
    import myntos.integrations.ztl_service as _pkg

    return _pkg.oslo_now(now)


def oslo_now(now: datetime | None = None) -> datetime:
    """Return current wall-clock time in ``Europe/Oslo``."""
    return as_utc(now or pkg_utc_now()).astimezone(_OSLO_TZ)


_OSLO_TZ = ZoneInfo("Europe/Oslo")
_SANDBOX_MOCK_BIC = "ZTLXDKXX"
_SANDBOX_MOCK_ACCOUNT_RE = re.compile(r"^\d{10,16}$")

# Final ZTL V2 states plus local PartiallyFailed aggregate for mixed payrolls.
FINAL_PAYMENT_STATUSES = frozenset(
    {"Completed", "PartiallyFailed", "Rejected", "Cancelled", "Failed"}
)
# Payment statuses that do not represent an active or completed bank payment.
INACTIVE_PAYMENT_STATUSES = frozenset({"Failed", "Rejected", "Cancelled"})
FINAL_ONBOARDING_STATUSES = frozenset({"Accepted", "Rejected", "Cancelled"})
# Local BankConsent statuses that remain usable for live AIS/PIS calls.
ACTIVE_CONSENT_STATUSES = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)


def _normalise_bban(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if cleaned.startswith("NO") and len(cleaned) == 15 and cleaned[4:].isdigit():
        return cleaned[4:]
    if re.fullmatch(r"\d{11}", cleaned):
        return cleaned
    return None


async def _dispatch_bank_webhook_best_effort(
    db: AsyncSession,
    *,
    company_id: int,
    event_type: str,
    resource_type: str,
    resource_id: int | str,
    data: dict[str, Any],
) -> list[int]:
    """Queue a strictly non-sensitive outbound bank webhook inside a nested savepoint.

    Never fails or rolls back the enclosing accounting/PSD2 transaction if
    webhook queueing raises an unexpected error. Recorded delivery IDs are
    attached to ``db.info`` so API handlers and background sweeps can dispatch
    them post-commit without altering domain function signatures.
    """
    try:
        async with db.begin_nested():
            deliveries = await webhook_service.dispatch_event(
                db,
                company_id=company_id,
                event_type=event_type,
                resource_type=resource_type,
                resource_id=resource_id,
                data=data,
                deliver_now=False,
            )
            delivery_ids = [item.id for item in deliveries]
    except Exception as exc:
        logger.warning(
            "Best-effort outbound webhook dispatch failed for event=%s company=%s (%s)",
            event_type,
            company_id,
            type(exc).__name__,
        )
        return []

    if delivery_ids:
        queued = db.info.setdefault("ztl_outbound_webhook_delivery_ids", [])
        if isinstance(queued, list):
            queued.extend(delivery_ids)
    return delivery_ids


@dataclass(frozen=True)
class PlanAccessInfo:
    """Computed PSD2 subscription availability for one company."""

    allowed: bool
    paid_plan_required: bool
    plan_code: str | None = None
    plan_label: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class SyncTransactionsResult:
    """Summary of one live AIS transaction sync into Myntos bank reconciliation."""

    connected_account: BankConnectedAccount
    statement_id: int | None
    from_date: date
    to_date: date
    lines_new: int
    lines_known: int
    skipped_unbooked: int
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_currency: str | None
    ais_max_date_range_months: int | None = None
    ais_max_date_range_note: str | None = None
    auto_settled_invoices_count: int = 0
    auto_settled_supplier_invoices_count: int = 0


@dataclass(frozen=True)
class SyncAllAccountItem:
    """Outcome for one connected account inside :func:`sync_all_company_accounts`."""

    connected_account_id: int
    company_bank_account_id: int | None
    account_name: str | None
    account_number: str | None
    status: Literal["synced", "skipped", "error"]
    statement_id: int | None = None
    from_date: date | None = None
    to_date: date | None = None
    lines_new: int = 0
    lines_known: int = 0
    skipped_unbooked: int = 0
    booked_balance: Decimal | None = None
    available_balance: Decimal | None = None
    balance_currency: str | None = None
    auto_settled_invoices_count: int = 0
    auto_settled_supplier_invoices_count: int = 0
    error_code: str | None = None
    error_detail: str | None = None


@dataclass(frozen=True)
class SyncAllAccountsResult:
    """Combined summary of syncing every active linked PSD2 account on a company."""

    accounts_synced: int
    accounts_skipped: int
    accounts_failed: int
    total_lines_new: int
    total_lines_known: int
    kid_invoice_matches_count: int
    results: tuple[SyncAllAccountItem, ...]
    auto_settled_invoices_count: int = 0
    auto_settled_supplier_invoices_count: int = 0


@dataclass(frozen=True)
class PaymentLineInput:
    """One domestic or cross-border payment instruction requested by a human."""

    creditor_name: str
    creditor_account: str
    amount: Decimal
    due_date: date
    currency: str = "NOK"
    creditor_country: str = "NO"
    creditor_bic: str | None = None
    kid: str | None = None
    message: str | None = None
    purpose_code: str = "SUPP"
    creditor_street: str | None = None
    creditor_building_number: str | None = None
    creditor_city: str | None = None
    creditor_post_code: str | None = None
    clearing_code: str | None = None
    regulatory_reporting_code: str | None = None
    regulatory_reporting_info: str | None = None
    end_to_end_id: str | None = None
    payment_batch_item_id: int | None = None
    supplier_invoice_id: int | None = None
    mva_filing_id: int | None = None
    payroll_run_id: int | None = None
    employee_id: int | None = None
    # Internal fallback message used ONLY for supplier invoices when ZTL/bank
    # explicitly confirms the recipient account has no Nets OCR agreement.
    ocr_fallback_message: str | None = None


@dataclass(frozen=True)
class BookPsd2PaymentResult:
    """Outcome of 1-click booking a completed PSD2 payment instruction into the ledger."""

    instruction: BankPaymentInstruction
    voucher_id: int
    voucher_no: str
    booked_on: date
    linked_bank_line_id: int | None = None


@dataclass(frozen=True)
class PayrollRecipientInput:
    """One employee salary payout line inside a live PSD2 payroll initiation."""

    name: str
    account: str
    amount: Decimal
    currency: str = "NOK"
    country: str = "NO"
    bic: str | None = None
    message: str | None = None
    kid: str | None = None
    street: str | None = None
    building_number: str | None = None
    city: str | None = None
    post_code: str | None = None
    end_to_end_id: str | None = None
    employee_id: int | None = None


@dataclass(frozen=True)
class InitiatePaymentsResult:
    """Result of creating one or more PSD2 payments (single, basket, or mixed)."""

    basket_group_id: str | None
    instructions: tuple[BankPaymentInstruction, ...]
    warnings: tuple[str, ...] = ()
    succeeded_count: int = 0
    failed_count: int = 0


@dataclass(frozen=True)
class InitiatePayrollResult:
    """Result of initiating live PSD2 payroll (splitting domestic vs international)."""

    payroll_instruction: BankPaymentInstruction | None
    international_instructions: tuple[BankPaymentInstruction, ...]
    requires_separate_sca: bool
    timing_note: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class InitiatePayrollRunResult:
    """Result of initiating live PSD2 salary and forskuddstrekk payouts for a payroll run."""

    payroll_instruction: BankPaymentInstruction | None
    international_instructions: tuple[BankPaymentInstruction, ...]
    forskuddstrekk_instruction: BankPaymentInstruction | None
    requires_separate_sca: bool
    timing_note: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ApproveInstructionsResult:
    """SCA approval outcome for one or more persisted payment/payroll instructions."""

    approval_id: str
    status: str
    sca: ZtlScaChallenge | None
    instruction_ids: tuple[int, ...]
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class CancelInstructionResult:
    """Cancellation outcome for one persisted payment or payroll instruction."""

    instruction: BankPaymentInstruction
    cancellation_request_status: str
    sca: ZtlScaChallenge | None
    reason: str | None = None


@dataclass(frozen=True)
class WebhookHandlingResult:
    """Outcome of processing one verified inbound ZTL webhook event."""

    duplicate: bool
    event_type: str
    updated: bool
    resource_id: str | None = None


@dataclass(frozen=True)
class SupportedCompanyTypesInfo:
    """Supported ZTL company legal forms for a country and eligibility of this company."""

    country_code: str
    company_types: tuple[ztl.ZtlSupportedCompanyType, ...]
    company_organisation_form: str | None
    company_supported: bool | None


@dataclass(frozen=True)
class PaymentProgressPdfResult:
    """Downloaded ZTL cross-border payment proof PDF bytes and suggested filename."""

    instruction: BankPaymentInstruction
    pdf_bytes: bytes
    filename: str
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class FxValidationResult:
    """Pre-flight validation outcome for a cross-border FX payment."""

    valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    is_forward: bool
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class DeactivateSubscriptionResult:
    """Summary of deactivating a company's ZTL subscription and revoking local consents."""

    country_code: str
    organization_number: str
    remote_cancelled: bool
    onboardings_updated: int
    consents_revoked: int
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class ExpiringConsentSummary:
    """Summary of an expiring-soon or expired ZTL PSD2 consent needing BankID renewal."""

    consent_id: int
    bank_name: str | None
    bic: str | None
    effective_status: str
    expires_at: datetime | None
    days_until_expiry: int | None
    renewal_message: str | None


@dataclass(frozen=True)
class PaymentFeeStatus:
    """Per-company PSD2 pay-per-payment fee schedule, consent state, and live accrual."""

    domestic_fee_nok: Decimal
    payroll_fee_nok: Decimal
    international_fee_nok: Decimal
    billing_threshold_nok: Decimal
    terms_version: str
    fee_agreement_required: bool
    accepted: bool
    accepted_at: datetime | None
    accepted_terms_version: str | None
    billing_email: str | None
    needs_reacceptance: bool
    unbilled_total_excl_vat: Decimal
    unbilled_total_incl_vat: Decimal
    unbilled_domestic_count: int
    unbilled_payroll_count: int
    unbilled_international_count: int
    remaining_to_threshold_nok: Decimal
    threshold_reached: bool
    billed_total_excl_vat: Decimal
    recent_entries: tuple[BankPaymentFeeEntry, ...]


@dataclass(frozen=True)
class OpenBankingOverview:
    """Single-round-trip DB snapshot of a company's live PSD2 state (zero external HTTP)."""

    configured: bool
    environment: str
    onboarding_status: str | None
    active_consents_count: int
    expiring_consents: tuple[ExpiringConsentSummary, ...]
    connected_accounts: tuple[BankConnectedAccount, ...]
    total_booked_nok: Decimal | None
    total_available_nok: Decimal | None
    pending_approvals_count: int
    partly_signed_count: int
    in_progress_count: int
    completed_unbooked_count: int
    unmatched_bank_lines_count: int
    fee_agreement_accepted: bool = False
    fee_agreement_required: bool = False
    unbilled_fee_total_nok: Decimal = ZERO
    fee_billing_threshold_nok: Decimal = Decimal("100.00")


_IBAN_PREFIX_RE = re.compile(r"^([A-Z]{2})\d{2}[A-Z0-9]{11,30}$")


def _aggregate_payroll_status(txs: Sequence[dict[str, object]]) -> str:
    statuses = {str(t.get("status") or "Unknown") for t in txs}
    if not statuses:
        return "Unsigned"
    if len(statuses) == 1:
        return next(iter(statuses))
    if "CustomerActionRequired" in statuses:
        return "CustomerActionRequired"
    if "PartlySigned" in statuses:
        return "PartlySigned"
    if "Unsigned" in statuses:
        return "Unsigned"
    if statuses & {"InProgress", "Pending", "Scheduled"}:
        return "InProgress"
    has_completed = "Completed" in statuses
    has_failure = bool(statuses & {"Rejected", "Failed", "Cancelled"})
    if has_completed and has_failure:
        return "PartiallyFailed"
    if has_completed:
        return "Completed"
    if "Rejected" in statuses:
        return "Rejected"
    if "Failed" in statuses:
        return "Failed"
    if "Cancelled" in statuses:
        return "Cancelled"
    return "InProgress"
