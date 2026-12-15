"""Norwegian payment files (ISO 20022 pain.001/pain.002 remittering), OCR/camt.054
incoming KID payment imports, multi-bank-account GL balance reconciliation, many-to-one
voucher splitting across bank lines, and Open Banking / PSD2 consent management.

Security policy (docs/agents-and-api.md rule 5):
- Read endpoints (account reconciliation, OCR listing, payment batches, Open Banking
  status, and downloading already-approved ``pain.001`` XML) declare ``KEY_READ``.
- Reversible workflow actions (GL mapping, creating draft payment batches, uploading
  ``pain.002`` status reports, splitting a voucher across bank lines) declare
  ``key_write(...)``.
- Permanent ledger/archive actions (importing OCR/camt.054 files and batch-posting
  customer invoice payments) declare ``key_post(...)``.
- External PSD2 consent initiation declares ``key_send(...)`` so agent keys always
  hold for human approval on ``/godkjenning/``.
- Approving an outgoing payment batch (``POST .../remittering/{batch_id}/godkjenn``)
  is strictly **human-only** (no key scope declared), enforcing four-eyes financial
  control so no API key can ever authorize outgoing payments.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_psd2,
    key_post,
    key_psd2_read,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1 import open_banking_ztl as ztl_api
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language
from myntos.domain.bank import ocr as ocr_service
from myntos.domain.bank import pain001 as pain001_service
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.payment_models import (
    BankConsent,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemKind,
)
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.integrations import open_banking, ztl, ztl_service

router = APIRouter(tags=["betalinger"])


# --- Schemas: Multi-account GL mapping & reconciliation (#73) -------------------


class BankAccountBalanceResponse(BaseModel):
    """Per-bank-account comparison of latest statement closing balance vs mapped GL account."""

    company_id: int
    bank_account_id: int
    account: str
    label: str | None
    currency: str
    ledger_account_number: str
    ledger_account_description: str | None
    as_of: date
    gl_balance: Decimal
    statement_closing_balance: Decimal | None
    statement_date: date | None
    statement_id: int | None
    difference: Decimal | None
    unmatched_line_count: int
    status: Literal["avstemt", "avvik", "mangler_utskrift"]
    connected_account_id: int | None = None
    psd2_booked_balance: Decimal | None = None
    psd2_available_balance: Decimal | None = None
    psd2_balance_currency: str | None = None
    psd2_balance_fetched_at: datetime | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_consent_status: str | None = None
    live_gl_difference: Decimal | None = None


class UpdateBankAccountGlMappingRequest(BaseModel):
    """Map a company bank account to a general ledger account and optional ISO currency."""

    ledger_account_number: str | None = Field(
        default=None,
        max_length=32,
        description="GL account number (e.g. 1920, 1921, 1925, 2390). Pass null to reset to 1920.",
    )
    currency: str | None = Field(
        default=None,
        min_length=3,
        max_length=3,
        description="Optional ISO 4217 currency code (e.g. NOK, EUR, USD, GBP, SEK, DKK).",
    )


class BankAccountMappingResponse(BaseModel):
    """Updated GL account and currency mapping for one company bank account."""

    company_id: int
    bank_account_id: int
    account: str
    label: str | None
    ledger_account_number: str | None
    effective_ledger_account: str
    currency: str


# --- Schemas: Voucher split across multiple bank lines (#73) --------------------


class SplitVoucherRequest(BaseModel):
    """Reconcile one posted bank voucher across two or more bank statement lines."""

    voucher_id: int = Field(ge=1)
    line_ids: list[int] = Field(min_length=2, max_length=bank_service.MAX_MULTI_VOUCHER_MATCHES)


class SplitVoucherLineResponse(BaseModel):
    """One bank statement line included in a many-to-one voucher split."""

    line_id: int
    booking_date: date
    allocated_amount: Decimal
    direction: CashFlowDirection
    counterparty_name: str | None
    remittance: str | None


class SplitVoucherResponse(BaseModel):
    """Reconciliation receipt for one posted voucher split across multiple bank lines."""

    company_id: int
    voucher_id: int
    voucher_no: str
    direction: CashFlowDirection
    total_amount: Decimal
    lines: list[SplitVoucherLineResponse]


# --- Schemas: OCR Giro & camt.054 incoming KID payments (#16) -------------------


class OcrItemResponse(BaseModel):
    """One parsed incoming KID payment line with live open-invoice matching."""

    index: int
    payment_date: date
    amount: Decimal
    currency: str
    direction: CashFlowDirection
    kid: str | None
    payer_name: str | None
    payer_account: str | None
    remittance: str | None
    reference: str | None
    match_status: ocr_service.OcrItemMatchStatus
    document_id: int | None
    document_number: str | None
    buyer_name: str | None
    invoice_outstanding: Decimal | None
    settled_voucher_id: int | None
    settled_voucher_no: str | None


class OcrImportResponse(BaseModel):
    """Archived Nets OCR Giro or ISO 20022 camt.054 import with KID match preview."""

    id: int
    company_id: int
    filename: str
    file_format: str
    sha256: str
    already_imported: bool
    bank_account_number: str | None
    message_id: str | None
    status: str
    total_count: int
    matched_count: int
    settled_count: int
    total_amount: Decimal
    uploaded_at: datetime
    settled_at: datetime | None
    items: list[OcrItemResponse]


class SettleOcrRequest(BaseModel):
    """Optional filter selecting specific OCR line indices or allowing overpayments."""

    item_indices: list[int] | None = Field(default=None, max_length=500)
    allow_overpayment: bool = False


class SettledOcrVoucherResponse(BaseModel):
    """One posted ``innbetaling_faktura`` voucher created during OCR batch settlement."""

    item_index: int
    document_id: int
    document_number: str | None
    voucher_id: int
    voucher_no: str
    amount: Decimal
    paid_on: date


class OcrSettleResponse(BaseModel):
    """Atomic batch settlement result for an OCR / camt.054 import."""

    company_id: int
    ocr_file_id: int
    status: str
    newly_settled_count: int
    settled_total: Decimal
    vouchers: list[SettledOcrVoucherResponse]
    ocr_file: OcrImportResponse


# --- Schemas: ISO 20022 pain.001 / pain.002 Remittering (#11) -------------------


class SupplierPaymentItemRequest(BaseModel):
    """Supplier invoice payment instruction with optional partial amount or overrides."""

    supplier_invoice_id: int = Field(ge=1)
    amount: Decimal | None = Field(default=None, gt=0)
    creditor_account: str | None = Field(default=None, max_length=34)
    creditor_bic: str | None = Field(default=None, max_length=16)
    creditor_country: str | None = Field(default=None, max_length=8)
    use_message: bool = False
    remittance_info: str | None = Field(default=None, max_length=140)


class ManualPaymentItemRequest(BaseModel):
    """Manual tax, MVA, forskuddstrekk, or custom payment instruction."""

    item_kind: Literal["mva", "skatt", "forskuddstrekk", "manuell"] = "manuell"
    creditor_name: str = Field(min_length=1, max_length=140)
    creditor_account: str = Field(min_length=11, max_length=34)
    creditor_bic: str | None = Field(default=None, max_length=16)
    creditor_country: str = Field(default="NO", max_length=8)
    amount: Decimal = Field(gt=0)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    kid: str | None = Field(default=None, max_length=25)
    remittance_info: str | None = Field(default=None, max_length=140)
    due_date: date | None = None


class CreatePaymentBatchRequest(BaseModel):
    """Create a draft ISO 20022 pain.001 payment batch from bills, payroll, or tax lines."""

    source_bank_account_id: int = Field(ge=1)
    execution_date: date
    require_two_person_approval: bool = True
    note: str | None = Field(default=None, max_length=500)
    supplier_invoice_ids: list[int] = Field(default_factory=list, max_length=500)
    supplier_items: list[SupplierPaymentItemRequest] = Field(default_factory=list, max_length=500)
    payroll_run_id: int | None = Field(default=None, ge=1)
    include_forskuddstrekk: bool = True
    forskuddstrekk_kid: str | None = Field(default=None, max_length=25)
    manual_items: list[ManualPaymentItemRequest] = Field(default_factory=list, max_length=500)


class PaymentBatchItemResponse(BaseModel):
    """One credit transfer instruction inside a payment batch."""

    id: int
    end_to_end_id: str
    item_kind: str
    creditor_name: str
    creditor_account: str
    creditor_bic: str | None
    creditor_country: str
    amount: Decimal
    currency: str
    kid: str | None
    remittance_info: str | None
    due_date: date | None
    supplier_invoice_id: int | None
    payroll_run_id: int | None
    employee_id: int | None
    status: str
    bank_status_code: str | None
    bank_status_reason: str | None


class PaymentBatchResponse(BaseModel):
    """One ISO 20022 pain.001 payment batch (remitteringsbunt) with items and bank status."""

    id: int
    company_id: int
    source_bank_account_id: int
    source_account: str
    source_account_label: str | None
    batch_reference: str
    batch_kind: str
    execution_date: date
    currency: str
    status: str
    require_two_person_approval: bool
    total_amount: Decimal
    item_count: int
    note: str | None
    created_by_user_id: int | None
    created_at: datetime
    approved_by_user_id: int | None
    approved_at: datetime | None
    exported_at: datetime | None
    pain001_sha256: str | None
    pain002_status: str | None
    pain002_received_at: datetime | None
    pain002_reason: str | None
    items: list[PaymentBatchItemResponse]


# --- Schemas: Open Banking / PSD2 (#9) ------------------------------------------


class OpenBankingProviderStatusResponse(BaseModel):
    """Availability status and setup requirements for one PSD2 provider."""

    code: str
    display_name: str
    configured: bool
    default_valid_days: int
    required_env_vars: list[str]
    status_message: str


class BankConsentResponse(BaseModel):
    """One PSD2 Open Banking consent record with 90/180-day renewal status."""

    id: int
    company_id: int
    provider: str
    bank_account_id: int | None
    bank_account: str | None
    bic: str | None = None
    bank_name: str | None = None
    bank_branch: str | None = None
    usage: str = "BUSINESS"
    provider_status: str | None = None
    sca_type: str | None = None
    external_consent_id: str | None
    status: str
    effective_status: str
    consent_url: str | None
    sca: ztl_api.ScaChallengeResponse | None = None
    valid_days: int
    granted_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None = None
    last_synced_at: datetime | None
    auto_sync_enabled: bool = True
    days_until_expiry: int | None
    needs_renewal_reminder: bool
    renewal_message: str | None
    created_at: datetime


class OpenBankingStatusResponse(BaseModel):
    """Registered PSD2 providers, plan status, onboarding, consents, accounts, and payments."""

    company_id: int
    any_configured: bool
    ztl_environment: str = "sandbox"
    plan_allowed: bool = True
    paid_plan_required: bool = False
    plan_message: str | None = None
    fee_agreement_accepted: bool = False
    fee_agreement_required: bool = False
    unbilled_fee_total_nok: Decimal = Decimal("0.00")
    fee_billing_threshold_nok: Decimal = Decimal("100.00")
    providers: list[OpenBankingProviderStatusResponse]
    ais_ready: bool = False
    payments_enabled: bool = False
    onboarding: ztl_api.BankOnboardingResponse | None = None
    payments_onboarding: ztl_api.BankOnboardingResponse | None = None
    consents: list[BankConsentResponse]
    connected_accounts: list[ztl_api.ConnectedAccountResponse] = []
    payments: list[ztl_api.PaymentInstructionResponse] = []


class InitiateConsentRequest(BaseModel):
    """Request to start a PSD2 Open Banking consent session."""

    provider: Literal["ztl", "aritma", "neonomics"] = "ztl"
    bank_account_id: int | None = Field(default=None, ge=1)
    redirect_uri: str = Field(min_length=8, max_length=1024)
    valid_days: Literal[90, 180] = 180
    # ZTL V2 fields (required when starting a live ZTL bank consent flow):
    bic: str | None = Field(default=None, min_length=8, max_length=11)
    bank_user_id: str | None = Field(default=None, min_length=1, max_length=64)
    country_code: Literal["NO", "SE", "DK"] = "NO"
    bank_branch: str | None = Field(default=None, max_length=64)
    usage: Literal["BUSINESS", "PRIVATE"] = "BUSINESS"
    preferred_sca_method: Literal["Redirect", "Qr"] = "Redirect"
    organization_number_override: str | None = Field(default=None, max_length=16)


# --- Response builders ----------------------------------------------------------


def _ocr_response(view: ocr_service.OcrImportView) -> OcrImportResponse:
    rec = view.record
    return OcrImportResponse(
        id=rec.id,
        company_id=rec.company_id,
        filename=rec.filename,
        file_format=rec.file_format,
        sha256=rec.sha256,
        already_imported=view.already_imported,
        bank_account_number=rec.bank_account_number,
        message_id=rec.message_id,
        status=rec.status,
        total_count=rec.total_count,
        matched_count=view.matched_count,
        settled_count=view.settled_count,
        total_amount=rec.total_amount,
        uploaded_at=rec.uploaded_at,
        settled_at=rec.settled_at,
        items=[
            OcrItemResponse(
                index=it.index,
                payment_date=it.payment_date,
                amount=it.amount,
                currency=it.currency,
                direction=it.direction,
                kid=it.kid,
                payer_name=it.payer_name,
                payer_account=it.payer_account,
                remittance=it.remittance,
                reference=it.reference,
                match_status=it.match_status,
                document_id=it.document_id,
                document_number=it.document_number,
                buyer_name=it.buyer_name,
                invoice_outstanding=it.invoice_outstanding,
                settled_voucher_id=it.settled_voucher_id,
                settled_voucher_no=it.settled_voucher_no,
            )
            for it in view.items
        ],
    )


def _batch_item_response(item: PaymentBatchItem) -> PaymentBatchItemResponse:
    return PaymentBatchItemResponse(
        id=item.id,
        end_to_end_id=item.end_to_end_id,
        item_kind=item.item_kind,
        creditor_name=item.creditor_name,
        creditor_account=item.creditor_account,
        creditor_bic=item.creditor_bic,
        creditor_country=item.creditor_country,
        amount=item.amount,
        currency=item.currency,
        kid=item.kid,
        remittance_info=item.remittance_info,
        due_date=item.due_date,
        supplier_invoice_id=item.supplier_invoice_id,
        payroll_run_id=item.payroll_run_id,
        employee_id=item.employee_id,
        status=item.status,
        bank_status_code=item.bank_status_code,
        bank_status_reason=item.bank_status_reason,
    )


def _batch_response(batch: PaymentBatch) -> PaymentBatchResponse:
    return PaymentBatchResponse(
        id=batch.id,
        company_id=batch.company_id,
        source_bank_account_id=batch.source_bank_account_id,
        source_account=batch.source_bank_account.account,
        source_account_label=batch.source_bank_account.label,
        batch_reference=batch.batch_reference,
        batch_kind=batch.batch_kind,
        execution_date=batch.execution_date,
        currency=batch.currency,
        status=batch.status,
        require_two_person_approval=batch.require_two_person_approval,
        total_amount=batch.total_amount,
        item_count=batch.item_count,
        note=batch.note,
        created_by_user_id=batch.created_by_user_id,
        created_at=batch.created_at,
        approved_by_user_id=batch.approved_by_user_id,
        approved_at=batch.approved_at,
        exported_at=batch.exported_at,
        pain001_sha256=batch.pain001_sha256,
        pain002_status=batch.pain002_status,
        pain002_received_at=batch.pain002_received_at,
        pain002_reason=batch.pain002_reason,
        items=[_batch_item_response(item) for item in batch.items],
    )


_RENEWAL_EXPIRED_RE = re.compile(r"^PSD2-samtykket \((\d+) dager\) har utløpt\.")
_RENEWAL_SOON_RE = re.compile(r"^PSD2-samtykket utløper om (\d+) dager\.")
_PROVIDER_READY_ENV_RE = re.compile(
    r"^(.+?) \((sandbox|produksjon)\) er konfigurert og klar for PSD2-bankkobling\.$"
)
_PROVIDER_READY_RE = re.compile(r"^(.+?) er konfigurert og klar for PSD2-samtykke\.$")
_PROVIDER_UNCONFIGURED_RE = re.compile(
    r"^(.+?) er ikke aktivert ennå\. Legg inn (.+?) i serverens \.env-fil "
)


def _localize_open_banking_message(message: str | None) -> str | None:
    """Translate Open Banking status, renewal, and plan prose when request language is English."""
    if message is None:
        return None
    lang = current_language()
    if lang != "en":
        return message
    translated = translate_error_detail("", message, language=lang)
    if translated != message:
        return translated
    if match := _RENEWAL_EXPIRED_RE.match(message):
        return (
            f"The PSD2 consent ({match.group(1)} days) has expired. "
            "Renew the consent with BankID to resume automatic bank synchronisation."
        )
    if match := _RENEWAL_SOON_RE.match(message):
        return (
            f"The PSD2 consent expires in {match.group(1)} days. "
            "Renew the consent soon to avoid interruptions in bank transactions."
        )
    if match := _PROVIDER_READY_ENV_RE.match(message):
        env_en = "sandbox" if match.group(2) == "sandbox" else "production"
        return f"{match.group(1)} ({env_en}) is configured and ready for PSD2 bank connection."
    if match := _PROVIDER_READY_RE.match(message):
        return f"{match.group(1)} is configured and ready for PSD2 consent."
    if match := _PROVIDER_UNCONFIGURED_RE.match(message):
        vars_en = match.group(2).replace(" og ", " and ").replace(" eller ", " or ")
        return (
            f"{match.group(1)} is not enabled yet. Add {vars_en} to the server's .env file "
            "to enable automatic bank connection (PSD2). In the meantime, you can import "
            "camt.053 bank statements and OCR/camt.054 files manually."
        )
    if "Automatisk bankkobling (PSD2) krever en betalt plan" in message:
        return (
            "Automatic bank connection (PSD2) requires a paid plan in production. "
            "On the free plan you can still import camt.053 bank statements, "
            "OCR/camt.054 files, and export pain.001 payment files for free."
        )
    if "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement" in message:
        return "Automatic bank connection (PSD2) requires an active paid subscription."
    return translated


def _consent_response(
    consent: BankConsent,
    health: open_banking.ConsentHealth,
    *,
    sca: ztl.ZtlScaChallenge | None = None,
) -> BankConsentResponse:
    acct = consent.__dict__.get("bank_account")
    return BankConsentResponse(
        id=consent.id,
        company_id=consent.company_id,
        provider=consent.provider,
        bank_account_id=consent.bank_account_id,
        bank_account=acct.account if acct is not None else None,
        bic=consent.bic,
        bank_name=consent.bank_name,
        bank_branch=consent.bank_branch,
        usage=consent.usage,
        provider_status=consent.provider_status,
        sca_type=consent.sca_type,
        external_consent_id=consent.external_consent_id,
        status=consent.status,
        effective_status=health.effective_status,
        consent_url=consent.consent_url,
        sca=ztl_api._sca_response(sca),
        valid_days=consent.valid_days,
        granted_at=consent.granted_at,
        expires_at=consent.expires_at,
        revoked_at=consent.revoked_at,
        last_synced_at=consent.last_synced_at,
        auto_sync_enabled=consent.auto_sync_enabled,
        days_until_expiry=health.days_until_expiry,
        needs_renewal_reminder=health.needs_renewal_reminder,
        renewal_message=_localize_open_banking_message(health.renewal_message),
        created_at=consent.created_at,
    )


# --- Routes: Multi-bank-account GL mapping & comparison (#73) -------------------


@router.get(
    "/companies/{company_id}/betalinger/kontoavstemming",
    summary="Compare each bank account's statement closing balance against its mapped GL account",
    openapi_extra=KEY_READ,
)
async def list_bank_account_reconciliation(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    per_dato: Annotated[
        date | None,
        Query(
            description=(
                "Optional cutoff date (YYYY-MM-DD). "
                "Defaults to each account's latest statement date."
            )
        ),
    ] = None,
) -> list[BankAccountBalanceResponse]:
    """Compare each registered bank account's latest imported ``camt.053`` statement balance
    against its mapped general ledger account (default ``1920``, or custom accounts such as
    ``1921``, ``1925``, or ``2390`` driftskreditt).

    Returns exact ``Decimal`` GL closing balances (cumulative posted debit minus credit up to
    ``as_of``), latest statement closing balance on or before ``as_of``, exact difference in NOK,
    count of unmatched bank lines on that account, and reconciliation status (``avstemt``,
    ``avvik``, or ``mangler_utskrift``). Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await bank_service.compare_all_bank_account_balances(
        db,
        company=context.company,
        as_of=per_dato,
        include_psd2=can_see_psd2(request, context),
    )
    return [
        BankAccountBalanceResponse(
            company_id=r.company_id,
            bank_account_id=r.bank_account_id,
            account=r.account,
            label=r.label,
            currency=r.currency,
            ledger_account_number=r.ledger_account_number,
            ledger_account_description=r.ledger_account_description,
            as_of=r.as_of,
            gl_balance=r.gl_balance,
            statement_closing_balance=r.statement_closing_balance,
            statement_date=r.statement_date,
            statement_id=r.statement_id,
            difference=r.difference,
            unmatched_line_count=r.unmatched_line_count,
            status=r.status,
            connected_account_id=r.connected_account_id,
            psd2_booked_balance=r.psd2_booked_balance,
            psd2_available_balance=r.psd2_available_balance,
            psd2_balance_currency=r.psd2_balance_currency,
            psd2_balance_fetched_at=r.psd2_balance_fetched_at,
            psd2_last_synced_at=r.psd2_last_synced_at,
            psd2_consent_status=r.psd2_consent_status,
            live_gl_difference=r.live_gl_difference,
        )
        for r in rows
    ]


@router.patch(
    "/companies/{company_id}/betalinger/bankkonto/{bank_account_id}/hovedbokskonto",
    summary="Map a company bank account to a general ledger account and currency",
    openapi_extra=key_write("endre hovedbokskonto for bankkonto"),
)
async def update_bank_account_gl_mapping(
    bank_account_id: int,
    payload: UpdateBankAccountGlMappingRequest,
    context: CurrentCompany,
    db: DbSession,
) -> BankAccountMappingResponse:
    """Map an existing registered bank account to a specific balance-sheet GL account
    (e.g. ``1921`` sparekonto, ``1925`` valutakonto, ``2390`` driftskreditt, or ``null``
    for the default ``1920``) and optionally set its ISO 4217 currency code.

    Does not modify the 11-digit Norwegian bank account number itself (which remains human-only
    under rule 5). Validates that the GL account exists on this company, is active, and is a
    balance-sheet asset or liability account, and marks non-default accounts as
    ``is_bank_account = True``. Refusals: 404 ``bank_account_not_found`` or
    ``account_not_found``; 409 ``inactive_account``; 422 ``invalid_bank_statement`` or
    ``unsupported_statement_currency``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    updated = await bank_service.update_bank_account_gl_mapping(
        db,
        company=context.company,
        bank_account_pk=bank_account_id,
        ledger_account_number=payload.ledger_account_number,
        currency=payload.currency,
    )
    return BankAccountMappingResponse(
        company_id=updated.company_id,
        bank_account_id=updated.id,
        account=updated.account,
        label=updated.label,
        ledger_account_number=updated.ledger_account_number,
        effective_ledger_account=updated.effective_ledger_account,
        currency=updated.currency,
    )


# --- Routes: Many-to-one voucher splitting across bank lines (#73) --------------


@router.post(
    "/companies/{company_id}/betalinger/splitt-bilag",
    summary="Reconcile one posted bank voucher across two or more bank statement lines",
    openapi_extra=key_write("fordele et bokført bilag på flere banklinjer"),
)
async def split_voucher_across_bank_lines(
    payload: SplitVoucherRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> SplitVoucherResponse:
    """Reconcile a single already-posted bank voucher across two or more unmatched bank
    statement lines whose amounts sum to the voucher's net bank movement to the exact øre.

    Used when one accounting voucher (for example a combined salary payout, bulk settlement,
    or split transfer) hit the bank statement as multiple separate movements. Links the lines
    in ``bank_voucher_split_line`` with ``match_kind="splittet_bilag"`` without altering the
    posted voucher. Enforces company isolation (404 on foreign voucher or line ids), open
    accounting periods (409 ``period_locked`` / ``closed_financial_year``), direction match,
    and exact øre equality (422 ``bank_match_mismatch``). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await bank_service.split_voucher_across_lines(
        db,
        company=context.company,
        voucher_pk=payload.voucher_id,
        line_pks=payload.line_ids,
        user_id=user.id,
    )
    return SplitVoucherResponse(
        company_id=context.company.id,
        voucher_id=result.voucher.id,
        voucher_no=result.voucher.transaction_id,
        direction=result.direction,
        total_amount=result.total_amount,
        lines=[
            SplitVoucherLineResponse(
                line_id=line.id,
                booking_date=line.booking_date,
                allocated_amount=line.amount,
                direction=line.direction,
                counterparty_name=line.counterparty_name,
                remittance=line.remittance,
            )
            for line in result.lines
        ],
    )


# --- Routes: Nets OCR Giro & ISO 20022 camt.054 incoming KID payments (#16) -----


@router.post(
    "/companies/{company_id}/betalinger/ocr/importer",
    status_code=status.HTTP_201_CREATED,
    summary="Import a Nets OCR Giro or ISO 20022 camt.054 incoming KID payment file",
    openapi_extra=key_post("importere en OCR- eller camt.054-fil"),
)
async def import_ocr_file(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
) -> OcrImportResponse:
    """Import and archive a Norwegian **Nets OCR Giro** fixed-width file (``NY000010``/
    ``NY090020``/``NY09xx30``) or an **ISO 20022 ``camt.054``** XML notification
    (``BkToCstmrDbtCdtNtfctn``), matching every KID against this company's open customer
    invoices (account ``1500``).

    Idempotent per company via SHA-256: uploading the exact same bytes twice returns the
    existing import with ``already_imported: true`` without archiving a duplicate. Does not
    post ledger vouchers until ``POST .../betalinger/ocr/{ocr_file_id}/bokfor`` is called.
    Refusals: 413 ``document_too_large``; 422 ``invalid_ocr_file``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read()
    view = await ocr_service.import_ocr_file(
        db,
        storage,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        uploaded_by_user_id=user.id,
    )
    return _ocr_response(view)


@router.get(
    "/companies/{company_id}/betalinger/ocr",
    summary="List imported OCR Giro and camt.054 files with live KID invoice matches",
    openapi_extra=KEY_READ,
)
async def list_ocr_imports(
    context: CurrentCompany,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[OcrImportResponse]:
    """List previously imported Nets OCR Giro and ISO 20022 ``camt.054`` payment files for
    this company, newest first, with live KID matching against open customer invoices on
    account ``1500``.

    Supports pagination via ``limit`` (1-200, default 50) and ``offset`` (default 0).
    Unsettled items dynamically reflect each matched invoice's current outstanding balance
    (``treff``, ``overbetaling``, ``allerede_betalt``, ``ukjent_kid``), while already-settled
    items show their posted ``innbetaling_faktura`` voucher id and number. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    views = await ocr_service.list_ocr_imports(
        db, company=context.company, limit=limit, offset=offset
    )
    return [_ocr_response(view) for view in views]


@router.post(
    "/companies/{company_id}/betalinger/ocr/{ocr_file_id}/bokfor",
    summary="Atomically post customer invoice payments from an imported OCR or camt.054 file",
    openapi_extra=key_post("bokføre innbetalinger fra OCR- eller camt.054-fil"),
)
async def settle_ocr_import(
    ocr_file_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: SettleOcrRequest | None = None,
) -> OcrSettleResponse:
    """Atomically settle matched KID payments from an imported Nets OCR Giro or ``camt.054``
    file by posting immutable ``innbetaling_faktura`` vouchers (Dr ``1920`` / Cr ``1500``).

    Omit the body (or ``item_indices``) to settle every currently open exact/partial KID match
    in one click. Runs inside a single database transaction: if any payment falls in a locked
    accounting period (409 ``period_locked``), closed financial year (409
    ``closed_financial_year``), or exceeds the invoice balance without
    ``allow_overpayment: true`` (422 ``payment_exceeds_outstanding``), the entire batch rolls
    back cleanly. Refusals: 404 ``ocr_import_not_found``; 409 ``ocr_already_settled``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    req = payload or SettleOcrRequest()
    result = await ocr_service.settle_ocr_import(
        db,
        company=context.company,
        ocr_file_id=ocr_file_id,
        user_id=user.id,
        item_indices=req.item_indices,
        allow_overpayment=req.allow_overpayment,
    )
    return OcrSettleResponse(
        company_id=context.company.id,
        ocr_file_id=result.ocr_view.record.id,
        status=result.ocr_view.record.status,
        newly_settled_count=len(result.vouchers),
        settled_total=result.settled_total,
        vouchers=[
            SettledOcrVoucherResponse(
                item_index=v.item_index,
                document_id=v.document_id,
                document_number=v.document_number,
                voucher_id=v.voucher_id,
                voucher_no=v.voucher_no,
                amount=v.amount,
                paid_on=v.paid_on,
            )
            for v in result.vouchers
        ],
        ocr_file=_ocr_response(result.ocr_view),
    )


# --- Routes: ISO 20022 pain.001 / pain.002 Remittering (#11) --------------------


@router.get(
    "/companies/{company_id}/betalinger/remittering",
    summary="List ISO 20022 pain.001 payment batches (remitteringsbunter)",
    openapi_extra=KEY_READ,
)
async def list_payment_batches(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[PaymentBatchStatus | None, Query(alias="status")] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[PaymentBatchResponse]:
    """List ISO 20022 ``pain.001`` payment batches (remitteringsbunter) for this company,
    newest first.

    Filter optionally by lifecycle ``status`` (``utkast``, ``godkjent``, ``eksportert``,
    ``sendt``, ``betalt``, ``delvis_betalt``, ``avvist``) and paginate with ``limit``
    (1-200, default 50) and ``offset`` (default 0). Each batch includes all credit
    transfer items, approval timestamps, ``pain.001`` SHA-256 digest, and ``pain.002`` bank
    feedback status. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    batches = await pain001_service.list_payment_batches(
        db, company=context.company, status_filter=status_filter, limit=limit, offset=offset
    )
    return [_batch_response(batch) for batch in batches]


@router.post(
    "/companies/{company_id}/betalinger/remittering",
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft ISO 20022 pain.001 payment batch from bills, payroll, or tax lines",
    openapi_extra=key_write("opprette en betalingsbunt for remittering"),
)
async def create_payment_batch(
    payload: CreatePaymentBatchRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PaymentBatchResponse:
    """Create a draft ISO 20022 ``pain.001.001.03`` payment batch (remitteringsbunt) from:

    - open supplier invoices on account ``2400`` (``supplier_invoice_ids`` / ``supplier_items``),
    - a posted payroll run (``payroll_run_id``: employee net salaries plus Skatteetaten
      ``forskuddstrekk`` to account ``76940524802`` when ``include_forskuddstrekk`` is true),
    - and/or manual tax, MVA, or custom payment lines (``manual_items``).

    Every Norwegian 11-digit account is mod-11 verified, foreign IBANs are mod-97 verified, and
    KID references are MOD10/MOD11 verified. The batch starts in status ``utkast`` and must be
    approved by a logged-in human before ``pain.001.xml`` can be exported. Refusals: 404
    ``bank_account_not_found``, ``supplier_invoice_not_found``, or ``payroll_run_not_found``;
    409 ``payment_batch_state``; 422 ``invalid_payment_batch``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    has_creditor_override = any(
        (item.creditor_account or "").strip()
        or (item.creditor_bic or "").strip()
        or (item.creditor_country or "").strip()
        for item in payload.supplier_items
    )
    if context.agent_key is not None:
        # Rule 5: API keys may stage a draft batch only from verified open
        # supplier invoices or posted payroll runs, never override payee bank
        # accounts/BIC/country, inject arbitrary manual payouts, change tax KID,
        # or turn off four-eyes human approval.
        if has_creditor_override:
            raise NotForAgentKeysError(
                "en API-nøkkel kan ikke overstyre mottakers kontonummer, BIC/SWIFT eller land "
                "i en betalingsbunt. Personen må gjøre dette selv i Myntos."
            )
        if payload.manual_items:
            raise NotForAgentKeysError(
                "en API-nøkkel kan ikke legge til manuelle betalingslinjer i en betalingsbunt. "
                "Personen må legge inn slike utbetalinger selv i Myntos."
            )
        if not payload.require_two_person_approval:
            raise NotForAgentKeysError(
                "en API-nøkkel kan ikke slå av to-personers godkjenning på en betalingsbunt."
            )
        if (payload.forskuddstrekk_kid or "").strip():
            raise NotForAgentKeysError(
                "en API-nøkkel kan ikke sette KID for forskuddstrekk i en betalingsbunt."
            )
    elif has_creditor_override or payload.manual_items or not payload.require_two_person_approval:
        # SEC-13: Only Admin/Owner may override payee bank accounts, add manual
        # arbitrary payment lines, or waive four-eyes payment batch approval.
        require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    batch = await pain001_service.create_payment_batch(
        db,
        company=context.company,
        source_bank_account_id=payload.source_bank_account_id,
        execution_date=payload.execution_date,
        created_by_user_id=user.id,
        require_two_person_approval=payload.require_two_person_approval,
        note=payload.note,
        supplier_invoice_ids=payload.supplier_invoice_ids,
        supplier_items=[
            pain001_service.SupplierItemInput(
                supplier_invoice_id=item.supplier_invoice_id,
                amount=item.amount,
                creditor_account=item.creditor_account,
                creditor_bic=item.creditor_bic,
                creditor_country=item.creditor_country,
                use_message=item.use_message,
                remittance_info=item.remittance_info,
            )
            for item in payload.supplier_items
        ],
        payroll_run_id=payload.payroll_run_id,
        include_forskuddstrekk=payload.include_forskuddstrekk,
        forskuddstrekk_kid=payload.forskuddstrekk_kid,
        manual_items=[
            pain001_service.ManualPaymentInput(
                item_kind=PaymentItemKind(item.item_kind),
                creditor_name=item.creditor_name,
                creditor_account=item.creditor_account,
                creditor_bic=item.creditor_bic,
                creditor_country=item.creditor_country,
                amount=item.amount,
                currency=item.currency,
                kid=item.kid,
                remittance_info=item.remittance_info,
                due_date=item.due_date,
            )
            for item in payload.manual_items
        ],
    )
    return _batch_response(batch)


@router.get(
    "/companies/{company_id}/betalinger/remittering/{batch_id}",
    summary="Get one ISO 20022 payment batch with all credit transfer lines",
    openapi_extra=KEY_READ,
)
async def get_payment_batch(
    batch_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> PaymentBatchResponse:
    """Fetch one ISO 20022 payment batch scoped to this company, including all payment lines,
    approval metadata, and ``pain.002`` bank status feedback.

    Returns 404 ``payment_batch_not_found`` if the batch does not exist or belongs to another
    company. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    batch = await pain001_service.get_payment_batch(db, company=context.company, batch_id=batch_id)
    return _batch_response(batch)


@router.post(
    "/companies/{company_id}/betalinger/remittering/{batch_id}/godkjenn",
    summary="Approve a draft payment batch for pain.001 bank export (human-only)",
)
async def approve_payment_batch(
    batch_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PaymentBatchResponse:
    """Approve a draft ISO 20022 payment batch (``utkast`` -> ``godkjent``) so its
    ``pain.001.001.03`` XML file can be downloaded and uploaded to the bank.

    **Strictly human-only (no agent/integration keys):** authorizing outgoing payments is a
    human financial control under rule 5. When ``require_two_person_approval`` is enabled on
    the batch, the approving user must be a different person than the user who created the
    batch (409 ``self_approval_forbidden``). Refusals: 404 ``payment_batch_not_found``; 409
    ``payment_batch_state`` or ``self_approval_forbidden``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    batch = await pain001_service.approve_payment_batch(
        db, company=context.company, batch_id=batch_id, approver_user_id=user.id
    )
    return _batch_response(batch)


@router.get(
    "/companies/{company_id}/betalinger/remittering/{batch_id}/pain001.xml",
    summary="Download the ISO 20022 pain.001.001.03 XML payment file for an approved batch",
    openapi_extra=KEY_READ,
)
async def export_payment_batch_pain001(
    batch_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> Response:
    """Generate and download the ISO 20022 ``pain.001.001.03`` (``CstmrCdtTrfInitn``) XML
    file for an approved payment batch as an attachment.

    Refuses draft (``utkast``) and rejected (``avvist``) batches with 409
    ``payment_batch_state``. The first download of a ``godkjent`` batch requires
    ``ledger:write`` and records ``status="eksportert"``, ``exported_at``, and
    ``pain001_sha256``; subsequent downloads for audit work with ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    can_write = has_permission(context.membership.role, Permission.LEDGER_WRITE)
    # Never mutate payment-batch state on a read-only GET/KEY_READ agent call,
    # and never let an agent key download an unexported approved payment XML
    # without recording the export audit trail (status="eksportert", exported_at).
    can_mark_exported = context.agent_key is None and can_write
    existing = await pain001_service.get_payment_batch(
        db, company=context.company, batch_id=batch_id
    )
    if existing.status == PaymentBatchStatus.GODKJENT.value:
        if context.agent_key is not None:
            from myntos.domain.identity.errors import NotForAgentKeysError

            raise NotForAgentKeysError(
                "første nedlasting av en godkjent pain.001-betalingsfil "
                "må gjøres av en person i Myntos"
            )
        if not can_write:
            require_permission(context.membership.role, Permission.LEDGER_WRITE)
    batch, xml_bytes = await pain001_service.export_payment_batch_pain001(
        db,
        company=context.company,
        batch_id=batch_id,
        user_id=user.id,
        mark_exported=can_mark_exported,
    )
    return file_response(
        xml_bytes,
        media_type="application/xml",
        filename=f"pain001-{batch.batch_reference}.xml",
        disposition="attachment",
        fallback="pain001.xml",
    )


@router.post(
    "/companies/{company_id}/betalinger/remittering/{batch_id}/pain002",
    summary="Upload an ISO 20022 pain.002 payment status report from the bank",
    openapi_extra=key_write("registrere pain.002-statusrapport fra banken"),
)
async def import_payment_batch_pain002(
    batch_id: int,
    context: CurrentCompany,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> PaymentBatchResponse:
    """Upload an ISO 20022 ``pain.002`` (``CstmrPmtStsRpt``) bank status feedback file and
    update batch and item execution statuses (``sendt``, ``betalt``, ``delvis_betalt``, or
    ``avvist``) along with bank status codes (``ACCP``, ``ACSC``, ``RJCT``, ``PART``) and
    rejection reasons.

    Parsed with a strict DTD-refusing XML parser. Verifies ``OrgnlMsgId`` matches this
    batch's ``batch_reference`` when present (422 ``invalid_pain002``). Refusals: 404
    ``payment_batch_not_found``; 409 ``payment_batch_state``; 422 ``invalid_pain002``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read()
    batch = await pain001_service.apply_pain002_status_report(
        db, company=context.company, batch_id=batch_id, content=content
    )
    return _batch_response(batch)


# --- Routes: Open Banking / PSD2 (#9) -------------------------------------------


@router.get(
    "/companies/{company_id}/betalinger/bankkobling",
    summary="Check Open Banking / PSD2 provider availability and company bank consents",
    openapi_extra=key_psd2_read("se status, samtykker og kontoer for Open Banking (PSD2)"),
)
async def get_open_banking_status(
    context: CurrentCompany,
    db: DbSession,
) -> OpenBankingStatusResponse:
    """Return all registered Norwegian PSD2 Open Banking providers (``ztl``, ``aritma``,
    ``neonomics``) with whether deployment credentials are configured in ``.env``, together
    with this company's bank consents and 90/180-day renewal reminder state.

    Gracefully explains which environment variables activate live sync when no provider is
    configured yet. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    providers = open_banking.list_provider_statuses()
    connected_accounts = await ztl_service.list_connected_accounts(db, company=context.company)
    consents = await open_banking.list_company_consents(
        db, company=context.company, connected_accounts=connected_accounts
    )
    plan_access = await ztl_service.evaluate_plan_access(db, company=context.company)
    fee_status = await ztl_service.get_payment_fee_status(db, company=context.company, limit=0)
    caps = await ztl_service.get_onboarding_capabilities(db, company=context.company)
    onboarding = caps.latest
    payments_onboarding = caps.active_payments_onboarding or caps.accepted_full_onboarding
    payments = await ztl_service.list_payment_instructions(db, company=context.company, limit=50)
    return OpenBankingStatusResponse(
        company_id=context.company.id,
        any_configured=any(p.configured for p in providers),
        ztl_environment=ztl.resolve_environment(),
        plan_allowed=plan_access.allowed,
        paid_plan_required=plan_access.paid_plan_required,
        plan_message=_localize_open_banking_message(plan_access.message),
        fee_agreement_accepted=fee_status.accepted,
        fee_agreement_required=fee_status.fee_agreement_required,
        unbilled_fee_total_nok=fee_status.unbilled_total_excl_vat,
        fee_billing_threshold_nok=fee_status.billing_threshold_nok,
        providers=[
            OpenBankingProviderStatusResponse(
                code=p.code,
                display_name=p.display_name,
                configured=p.configured,
                default_valid_days=p.default_valid_days,
                required_env_vars=list(p.required_env_vars),
                status_message=_localize_open_banking_message(p.status_message) or p.status_message,
            )
            for p in providers
        ],
        ais_ready=caps.ais_ready,
        payments_enabled=caps.payments_enabled,
        onboarding=ztl_api.onboarding_response(onboarding) if onboarding is not None else None,
        payments_onboarding=(
            ztl_api.onboarding_response(payments_onboarding)
            if payments_onboarding is not None
            else None
        ),
        consents=[_consent_response(c, health) for c, health in consents],
        connected_accounts=[ztl_api.connected_account_response(a) for a in connected_accounts],
        payments=[ztl_api.instruction_response(p) for p in payments],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/samtykke",
    status_code=status.HTTP_201_CREATED,
    response_model=BankConsentResponse,
    summary="Initiate a PSD2 Open Banking bank consent flow (ZTL, Aritma, Neonomics)",
    openapi_extra=key_send("starte Open Banking-samtykke mot banken", psd2=True),
)
async def initiate_open_banking_consent(
    payload: InitiateConsentRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> BankConsentResponse:
    """Start a PSD2 account-information and payment consent session (90 or 180 days) with a
    configured Open Banking provider (``ztl``, ``aritma``, or ``neonomics``) and persist a
    :class:`~myntos.domain.bank.payment_models.BankConsent` record.

    For ZTL Payment V2, pass ``bic`` (from ``GET .../bankkobling/banker``), ``bank_user_id``
    (the user's bank login ID or sandbox test ID), optional ``bank_branch`` (required for
    Danske Bank), and ``usage`` (``BUSINESS`` or ``PRIVATE`` for ENK sole proprietorships).
    When credentials are not configured yet, answers 503 ``open_banking_not_configured``.
    In production, requires a paid subscription plan (403 ``open_banking_plan_required``).
    Always waits for human approval when called by an agent key (``key_send``).
    Refusals: 403 ``open_banking_plan_required``; 404 ``bank_account_not_found``; 422
    ``invalid_open_banking_request``; 503 ``open_banking_not_configured``.
    Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    if payload.provider == "ztl" and payload.bic:
        consent, health, sca = await ztl_service.create_ztl_consent(
            db,
            company=context.company,
            bic=payload.bic,
            bank_user_id=payload.bank_user_id or "",
            redirect_uri=payload.redirect_uri,
            psu=ztl_api.extract_psu(request),
            country_code=payload.country_code,
            bank_branch=payload.bank_branch,
            usage=payload.usage,
            bank_account_id=payload.bank_account_id,
            valid_days=payload.valid_days,
            preferred_sca_method=payload.preferred_sca_method,
            organization_number_override=payload.organization_number_override,
            user_id=user.id,
        )
        return _consent_response(consent, health, sca=sca)

    consent, health = await open_banking.initiate_company_consent(
        db,
        company=context.company,
        provider_code=payload.provider,
        redirect_uri=payload.redirect_uri,
        bank_account_id=payload.bank_account_id,
        valid_days=payload.valid_days,
        user_id=user.id,
    )
    return _consent_response(consent, health)
