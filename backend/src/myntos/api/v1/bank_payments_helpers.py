"""Response builders and localization helpers for ``bank_payments`` routes."""

from __future__ import annotations

import re

from myntos.api.v1 import open_banking_ztl as ztl_api
from myntos.api.v1.bank_payments_schemas import (
    BankAccountBalanceResponse,
    BankConsentResponse,
    OcrImportResponse,
    OcrItemResponse,
    PaymentBatchItemResponse,
    PaymentBatchResponse,
)
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language
from myntos.domain.bank import ocr as ocr_service
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.payment_models import (
    BankConsent,
    PaymentBatch,
    PaymentBatchItem,
)
from myntos.integrations import open_banking, ztl

_RENEWAL_EXPIRED_RE = re.compile(r"^PSD2-samtykket \((\d+) dager\) har utløpt\.")
_RENEWAL_SOON_RE = re.compile(r"^PSD2-samtykket utløper om (\d+) dager\.")
_PROVIDER_READY_ENV_RE = re.compile(
    r"^(.+?) \((sandbox|produksjon)\) er konfigurert og klar for PSD2-bankkobling\.$"
)
_PROVIDER_READY_RE = re.compile(r"^(.+?) er konfigurert og klar for PSD2-samtykke\.$")
_PROVIDER_UNCONFIGURED_RE = re.compile(
    r"^(.+?) er ikke aktivert ennå\. Legg inn (.+?) i serverens \.env-fil "
)


def _balance_comparison_response(
    r: bank_service.BankAccountBalanceComparison,
) -> BankAccountBalanceResponse:
    return BankAccountBalanceResponse(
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
        shared_ledger_account=r.shared_ledger_account,
        shared_bank_account_count=r.shared_bank_account_count,
        combined_bank_balance=r.combined_bank_balance,
        combined_difference=r.combined_difference,
    )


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
