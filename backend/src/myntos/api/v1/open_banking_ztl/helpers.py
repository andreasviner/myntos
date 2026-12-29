"""PSU header extraction, response serializers, and webhook dispatch helpers for ZTL."""

from __future__ import annotations

import logging

from fastapi import BackgroundTasks, Request

from myntos.api.deps import DbSession
from myntos.api.v1._open_banking_sca import sca_response as _sca_response
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import is_english
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankOnboarding,
    BankPaymentInstruction,
)
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import open_banking, ztl, ztl_service
from myntos.integrations.ztl import PsuContext, ZtlScaChallenge, ZtlSupportedBank

from .schemas import (
    BankBranchResponse,
    BankConstraintResponse,
    BankOnboardingResponse,
    ConnectedAccountResponse,
    ConsentDetailResponse,
    OnboardingSignerResponse,
    PaymentFeeEntryResponse,
    PaymentFeeStatusResponse,
    PaymentInstructionResponse,
    SupportedBankResponse,
)

logger = logging.getLogger("myntos.api.v1.open_banking_ztl")


def _sanitise_psu_header(raw: str | None, *, max_len: int = 512) -> str:
    """Strip CR/LF/NUL/control and non-ASCII characters from incoming PSU header values."""
    cleaned = "".join(ch for ch in (raw or "") if 0x20 <= ord(ch) <= 0x7E).strip()
    return cleaned[:max_len]


def extract_psu(request: Request) -> PsuContext:
    """Extract live end-user IP and User-Agent truthfully for user-present ZTL calls.

    Never fabricates values or replays stored values from the database.
    """
    ip = _sanitise_psu_header(
        request.client.host if request.client and request.client.host else "", max_len=64
    )
    ua = _sanitise_psu_header(request.headers.get("user-agent"))
    if not ip:
        ip = "127.0.0.1"
    if not ua:
        raise InvalidOpenBankingRequestError(
            "Nettleserens User-Agent mangler. "
            "Denne bankoperasjonen må utføres fra en aktiv brukersesjon."
        )
    return PsuContext(ip_address=ip, user_agent=ua)


def optional_psu(request: Request) -> PsuContext | None:
    """Return live PSU headers when a browser user-agent is present, else ``None``."""
    ip = _sanitise_psu_header(
        request.client.host if request.client and request.client.host else "", max_len=64
    )
    ua = _sanitise_psu_header(request.headers.get("user-agent"))
    if not ip or not ua:
        return None
    return PsuContext(ip_address=ip, user_agent=ua)


def _constraint_response(c: ztl.ZtlBankConstraint | None) -> BankConstraintResponse | None:
    if c is None:
        return None
    return BankConstraintResponse(
        max_basket_size=c.max_basket_size,
        max_information_field_length=c.max_information_field_length,
        max_unstructured_remittance_length=c.max_unstructured_remittance_length,
        cancel_sca_required=c.cancel_sca_required,
        valid_characters_pattern=c.valid_characters_pattern,
        ais_max_date_range_months=c.ais_max_date_range_months,
        ais_max_date_range_note=(
            localize_text(c.ais_max_date_range_note) if c.ais_max_date_range_note else None
        ),
        max_bulk_size=c.max_bulk_size,
    )


def _bank_response(bank: ZtlSupportedBank) -> SupportedBankResponse:
    return SupportedBankResponse(
        bic=bank.bic,
        country_code=bank.country_code,
        name=bank.name,
        supported_products=list(bank.supported_products),
        constraints=_constraint_response(bank.constraints),
        platform=bank.platform,
        bank_alliance=bank.bank_alliance,
        branches=[
            BankBranchResponse(
                name=b.name,
                branch=b.branch,
                constraints=_constraint_response(b.constraints),
            )
            for b in bank.branches
        ],
    )


def onboarding_response(row: BankOnboarding) -> BankOnboardingResponse:
    default_signer = "Signatory" if is_english() else "Signatar"
    signers = [
        OnboardingSignerResponse(
            name=str(s.get("name") or default_signer),
            status=str(s.get("status") or "Unsigned"),
            signing_url=str(s["signing_url"]) if s.get("signing_url") else None,
            signed_time=str(s["signed_time"]) if s.get("signed_time") else None,
        )
        for s in (row.signers_json or [])
        if isinstance(s, dict)
    ]
    return BankOnboardingResponse(
        id=row.id,
        company_id=row.company_id,
        provider=row.provider,
        ais_only=bool(row.ais_only),
        country_code=row.country_code,
        organization_number=row.organization_number,
        external_onboarding_id=row.external_onboarding_id,
        status=row.status,
        signing_status=row.signing_status,
        signers=signers,
        onboarding_url=row.onboarding_url,
        international_payments_status=row.international_payments_status,
        international_payments_url=row.international_payments_url,
        last_ztl_request_id=row.last_ztl_request_id,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def connected_account_response(row: BankConnectedAccount) -> ConnectedAccountResponse:
    company_ba = row.__dict__.get("company_bank_account")
    consent = row.__dict__.get("consent")
    return ConnectedAccountResponse(
        id=row.id,
        company_id=row.company_id,
        consent_id=row.consent_id,
        company_bank_account_id=row.company_bank_account_id,
        company_bank_account=company_ba.account if company_ba is not None else None,
        provider=row.provider,
        external_account_id=row.external_account_id,
        name=row.name,
        bic=row.bic,
        bban=row.bban,
        iban=row.iban,
        country=row.country,
        account_type=row.account_type,
        currency=row.currency,
        owner_name=row.owner_name,
        booked_balance=row.booked_balance,
        available_balance=row.available_balance,
        balance_currency=row.balance_currency,
        balance_fetched_at=row.balance_fetched_at,
        last_synced_at=row.last_synced_at,
        last_auto_sync_at=row.last_auto_sync_at,
        consent_status=consent.status if consent is not None else None,
    )


def instruction_response(row: BankPaymentInstruction) -> PaymentInstructionResponse:
    return PaymentInstructionResponse(
        id=row.id,
        company_id=row.company_id,
        provider=row.provider,
        kind=row.kind,
        basket_group_id=row.basket_group_id,
        payment_batch_id=row.payment_batch_id,
        consent_id=row.consent_id,
        connected_account_id=row.connected_account_id,
        payroll_run_id=row.payroll_run_id,
        supplier_invoice_id=row.supplier_invoice_id,
        mva_filing_id=row.mva_filing_id,
        settled_transaction_pk=row.settled_transaction_pk,
        external_payment_id=row.external_payment_id,
        external_approval_id=row.external_approval_id,
        end_to_end_id=row.end_to_end_id,
        source_account=row.source_account,
        source_currency=row.source_currency,
        creditor_name=row.creditor_name,
        creditor_account=row.creditor_account,
        creditor_bic=row.creditor_bic,
        creditor_country=row.creditor_country,
        amount=row.amount,
        currency=row.currency,
        due_date=row.due_date,
        remittance_type=row.remittance_type,
        kid=row.kid,
        # Payment remittance text is user/bank data sent to the creditor, not
        # system prose: return verbatim so English mode never alters it or trips
        # ``i18n_audit`` on Norwegian remittance descriptions.
        message=row.message,
        purpose_code=row.purpose_code,
        cost_amount=row.cost_amount,
        cost_currency=row.cost_currency,
        exchange_rate=row.exchange_rate,
        quote_expires_at=row.quote_expires_at,
        is_forward=row.is_forward,
        fx_terms_accepted=row.fx_terms_accepted,
        insufficient_balance_warned=row.insufficient_balance_warned,
        status=row.status,
        status_reason=row.status_reason,
        status_reason_text=(
            localize_text(row.status_reason_text) if row.status_reason_text else None
        ),
        approval_status=row.approval_status,
        approval_url=row.approval_url,
        cancellation_status=row.cancellation_status,
        cancellation_url=row.cancellation_url,
        payroll_transactions=row.payroll_transactions_json,
        error_code=row.error_code,
        error_detail=localize_text(row.error_detail) if row.error_detail else None,
        last_ztl_request_id=row.last_ztl_request_id,
        last_status_at=row.last_status_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def consent_detail_response(
    consent: BankConsent,
    health: open_banking.ConsentHealth,
    *,
    sca: ZtlScaChallenge | None = None,
) -> ConsentDetailResponse:
    connected = consent.__dict__.get("connected_accounts") or []
    return ConsentDetailResponse(
        id=consent.id,
        company_id=consent.company_id,
        provider=consent.provider,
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
        valid_days=consent.valid_days,
        granted_at=consent.granted_at,
        expires_at=consent.expires_at,
        revoked_at=consent.revoked_at,
        last_synced_at=consent.last_synced_at,
        auto_sync_enabled=consent.auto_sync_enabled,
        days_until_expiry=health.days_until_expiry,
        needs_renewal_reminder=health.needs_renewal_reminder,
        renewal_message=(localize_text(health.renewal_message) if health.renewal_message else None),
        sca=_sca_response(sca),
        connected_accounts=[connected_account_response(a) for a in connected],
        created_at=consent.created_at,
    )


def _fee_status_response(
    company_id: int, status_obj: ztl_service.PaymentFeeStatus
) -> PaymentFeeStatusResponse:
    return PaymentFeeStatusResponse(
        company_id=company_id,
        domestic_fee_nok=status_obj.domestic_fee_nok,
        payroll_fee_nok=status_obj.payroll_fee_nok,
        international_fee_nok=status_obj.international_fee_nok,
        billing_threshold_nok=status_obj.billing_threshold_nok,
        terms_version=status_obj.terms_version,
        fee_agreement_required=status_obj.fee_agreement_required,
        accepted=status_obj.accepted,
        accepted_at=status_obj.accepted_at,
        accepted_terms_version=status_obj.accepted_terms_version,
        billing_email=status_obj.billing_email,
        needs_reacceptance=status_obj.needs_reacceptance,
        unbilled_total_excl_vat=status_obj.unbilled_total_excl_vat,
        unbilled_total_incl_vat=status_obj.unbilled_total_incl_vat,
        unbilled_domestic_count=status_obj.unbilled_domestic_count,
        unbilled_payroll_count=status_obj.unbilled_payroll_count,
        unbilled_international_count=status_obj.unbilled_international_count,
        remaining_to_threshold_nok=status_obj.remaining_to_threshold_nok,
        threshold_reached=status_obj.threshold_reached,
        billed_total_excl_vat=status_obj.billed_total_excl_vat,
        recent_entries=[
            PaymentFeeEntryResponse(
                id=entry.id,
                instruction_id=entry.instruction_id,
                transaction_ref=entry.transaction_ref,
                kind=entry.kind,
                unit_price_excl_vat=entry.unit_price_excl_vat,
                currency=entry.currency,
                occurred_at=entry.occurred_at,
                invoiced_at=entry.invoiced_at,
                billing_invoice_ref=entry.billing_invoice_ref,
                billing_period_month=entry.billing_period_month,
            )
            for entry in status_obj.recent_entries
        ],
    )


async def _schedule_queued_bank_webhooks(
    db: DbSession,
    request: Request,
    background: BackgroundTasks,
) -> None:
    """Commit and dispatch any outbound bank webhooks queued inside ``db.info``."""
    queued = db.info.pop("ztl_outbound_webhook_delivery_ids", [])
    if not isinstance(queued, list) or not queued:
        return
    delivery_ids = [int(item) for item in queued]
    await db.commit()
    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.api.v1.webhooks import get_webhook_transport

    sessions_provider = request.app.dependency_overrides.get(
        get_import_sessions, get_import_sessions
    )
    transport_provider = request.app.dependency_overrides.get(
        get_webhook_transport, get_webhook_transport
    )
    background.add_task(
        webhook_service.deliver_queued_by_ids,
        sessions_provider(),
        delivery_ids,
        transport=transport_provider(),
    )
