"""Response builders and localization helpers for ``bank_payments`` routes."""

from __future__ import annotations

import re

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import CompanyContext
from myntos.api.v1._open_banking_sca import sca_response as _sca_response
from myntos.api.v1.bank_payments_schemas import (
    BankAccountBalanceResponse,
    BankConsentResponse,
    CreatePaymentBatchRequest,
    OcrImportResponse,
    OcrItemResponse,
    PaymentBatchItemResponse,
    PaymentBatchResponse,
)
from myntos.auth.company_2fa import assert_company_2fa_satisfied
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import as_utc, utc_now
from myntos.core.error_messages_en import _translate_known_en, translate_error_detail
from myntos.core.i18n import current_language
from myntos.domain.bank import ocr as ocr_service
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.payment_models import (
    BankConsent,
    PaymentBatch,
    PaymentBatchItem,
)
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentAccessDisabledError,
    AgentKeyStoppedError,
    NotForAgentKeysError,
)
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    User,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.integrations import open_banking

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
    # Look up canonical translations without logging an audit miss yet so the
    # helper's own pattern fallbacks run before ``translate_error_detail`` emits
    # a zero-PII ``i18n_audit`` error for genuinely untranslated Norwegian prose.
    translated = _translate_known_en(message.strip())
    if translated is not None:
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
    if "Automatisk bankkobling (PSD2) er ikke tilgjengelig i et testforetak" in message:
        return (
            "Automatic bank connection (PSD2) is not available in a test company. "
            "You can still import bank statements manually (CSV or camt.053) "
            "to test bank reconciliation."
        )
    if "Automatisk bankkobling (PSD2) krever en betalt plan" in message:
        return (
            "Automatic bank connection (PSD2) requires a paid plan in production. "
            "On the free plan you can still import camt.053 bank statements, "
            "OCR/camt.054 files, and export pain.001 payment files for free."
        )
    if "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement" in message:
        return "Automatic bank connection (PSD2) requires an active paid subscription."
    return translate_error_detail("", message, language=lang)


def _consent_response(
    consent: BankConsent,
    health: open_banking.ConsentHealth,
    *,
    sca: open_banking.OpenBankingScaChallenge | None = None,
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
        sca=_sca_response(sca),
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


async def lock_and_verify_payment_actor(
    db: AsyncSession,
    *,
    context: CompanyContext,
    user: User,
    permission: Permission,
) -> tuple[Company, CompanyMembership, User]:
    """Acquire canonical ``User -> Company FOR NO KEY UPDATE`` and re-verify live auth.

    Prevents concurrent user deactivation/erasure, session logout, company
    closure, membership demotion/removal, mandatory 2FA activation, or agent-key
    revocation from racing past money-movement payment batch mutations.
    """
    fresh_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
        if context.agent_key is not None:
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        raise AccountDisabledError("kontoen er deaktivert")

    fresh_session: UserSession | None = None
    if context.agent_key is None and context.session is not None:
        live_session = await db.scalar(
            select(UserSession)
            .where(UserSession.id == context.session.id, UserSession.user_id == fresh_user.id)
            .execution_options(populate_existing=True)
        )
        if live_session is None or not session_is_live(live_session, now=utc_now()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not signed in." if current_language() == "en" else "ikke innlogget",
                headers={"WWW-Authenticate": "Bearer"},
            )
        fresh_session = live_session

    fresh_company = await db.scalar(
        select(Company)
        .where(Company.id == context.company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")

    fresh_membership = await db.scalar(
        select(CompanyMembership)
        .where(
            CompanyMembership.id == context.membership.id,
            CompanyMembership.company_id == fresh_company.id,
            CompanyMembership.user_id == fresh_user.id,
        )
        .execution_options(populate_existing=True)
    )
    if fresh_membership is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_permission(fresh_membership.role, permission)

    await db.scalar(
        select(CompanySecurityPolicy)
        .where(CompanySecurityPolicy.company_id == fresh_company.id)
        .execution_options(populate_existing=True)
    )
    await assert_company_2fa_satisfied(db, fresh_company, fresh_user, session=fresh_session)

    if context.agent_key is not None:
        if not fresh_company.agent_access_enabled:
            raise AgentAccessDisabledError(
                "nøkler for KI-agenter og API er ikke slått på for dette selskapet. "
                "Slå på API-tilgang under Innstillinger for selskapet → Tilgang først."
            )
        if not has_permission(fresh_membership.role, Permission.AGENT_KEY_CREATE):
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        fresh_key = await db.scalar(
            select(AgentKey)
            .where(
                AgentKey.id == context.agent_key.id,
                AgentKey.company_id == fresh_company.id,
                AgentKey.user_id == fresh_user.id,
                AgentKey.revoked_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        if fresh_key is None or (
            fresh_key.expires_at is not None and as_utc(fresh_key.expires_at) <= utc_now()
        ):
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")

    return fresh_company, fresh_membership, fresh_user


def resolve_payment_batch_create_permission(
    context: CompanyContext,
    payload: CreatePaymentBatchRequest,
) -> Permission:
    """Enforce Rule 5 agent-key walls and return the required role permission for batch creation."""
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
        return Permission.LEDGER_WRITE
    if has_creditor_override or payload.manual_items or not payload.require_two_person_approval:
        # SEC-13: Only Admin/Owner may override payee bank accounts, add manual
        # arbitrary payment lines, or waive four-eyes payment batch approval.
        return Permission.ORGANIZATION_MANAGE
    return Permission.LEDGER_WRITE
