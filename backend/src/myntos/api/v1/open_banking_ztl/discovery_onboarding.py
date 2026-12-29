"""Overview, fee agreement, bank discovery, FX preflight, and onboarding routes for ZTL."""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Query, Request, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    can_see_psd2,
    key_psd2_read,
    key_send,
    key_write,
)
from myntos.core.error_messages_en import localize_list, localize_text
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.bank.errors import BankStatementError
from myntos.domain.identity.access import Permission, require_permission
from myntos.integrations import ztl, ztl_service

from ._auth_guards import make_post_io_verifier
from .helpers import (
    _bank_response,
    _fee_status_response,
    connected_account_response,
    onboarding_response,
)
from .schemas import (
    BankOnboardingResponse,
    CrossBorderRequirementsResponse,
    DeactivateSubscriptionRequest,
    DeactivateSubscriptionResponse,
    EnableInternationalPaymentsRequest,
    ExpiringConsentSummaryResponse,
    OpenBankingOverviewResponse,
    PaymentFeeStatusResponse,
    StartOnboardingRequest,
    SupportedBankResponse,
    SupportedCompanyTypeResponse,
    SupportedCompanyTypesResponse,
    UpdatePaymentFeeAgreementRequest,
    ValidateFxPaymentRequest,
    ValidateFxPaymentResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["betalinger"])


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/oversikt",
    summary="Single-round-trip live PSD2 bank overview (balances, consent alerts, payment counts)",
    openapi_extra=key_psd2_read("se bankoversikt og saldoer fra Open Banking (PSD2)"),
)
async def get_open_banking_overview(
    context: CurrentCompany,
    db: DbSession,
) -> OpenBankingOverviewResponse:
    """Return a fast, database-only overview of the company's live PSD2 bank connection
    («bankkobling oversikt») suitable for dashboard rendering without making any external
    network calls.

    Includes active connected accounts and exact NOK booked/available totals
    (``total_booked_nok``, ``total_available_nok``), expiring or expired ZTL bank consents
    needing BankID renewal (``expiring_consents``), outgoing payment counts split into
    ``Unsigned`` (``pending_approvals_count``), four-eyes ``PartlySigned`` awaiting a second
    BankID signature (``partly_signed_count``), in-flight bank processing
    (``in_progress_count``), completed payments ready for 1-click ledger booking
    (``completed_unbooked_count``), and unmatched bank lines on linked accounts
    (``unmatched_bank_lines_count``).

    Read-only; open to every role with ``ledger:read`` (including ``revisor`` and ``viewer``)
    and ``read`` agent keys.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    overview = await ztl_service.get_open_banking_overview(db, company=context.company)
    return OpenBankingOverviewResponse(
        company_id=context.company.id,
        configured=overview.configured,
        environment=overview.environment,
        onboarding_status=overview.onboarding_status,
        active_consents_count=overview.active_consents_count,
        expiring_consents=[
            ExpiringConsentSummaryResponse(
                consent_id=c.consent_id,
                bank_name=c.bank_name,
                bic=c.bic,
                effective_status=c.effective_status,
                expires_at=c.expires_at,
                days_until_expiry=c.days_until_expiry,
                renewal_message=localize_text(c.renewal_message) if c.renewal_message else None,
            )
            for c in overview.expiring_consents
        ],
        connected_accounts=[connected_account_response(a) for a in overview.connected_accounts],
        total_booked_nok=overview.total_booked_nok,
        total_available_nok=overview.total_available_nok,
        pending_approvals_count=overview.pending_approvals_count,
        partly_signed_count=overview.partly_signed_count,
        in_progress_count=overview.in_progress_count,
        completed_unbooked_count=overview.completed_unbooked_count,
        unmatched_bank_lines_count=overview.unmatched_bank_lines_count,
        fee_agreement_accepted=overview.fee_agreement_accepted,
        fee_agreement_required=overview.fee_agreement_required,
        unbilled_fee_total_nok=overview.unbilled_fee_total_nok,
        fee_billing_threshold_nok=overview.fee_billing_threshold_nok,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/gebyr",
    summary="Inspect PSD2 pay-per-payment fee schedule, consent status, and accrued unbilled fees",
    openapi_extra=KEY_READ,
)
async def get_payment_fee_status(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    grense: Annotated[int, Query(ge=0, le=200)] = 50,
) -> PaymentFeeStatusResponse:
    """Return the active pay-per-payment PSD2 fee rates (NOK excl. VAT: 2.50 kr domestic,
    5.00 kr domestic payroll transaction, 0 kr international), monthly 100 kr invoicing
    threshold, this company's billing consent state, live accrued unbilled totals, and recent
    completed fee entries.

    Read-only; open to every role with ``ledger:read`` and ``read`` agent keys.
    Agent keys without PSD2 bank-data access receive the fee schedule and aggregate
    agreement state with per-payment ``recent_entries`` and ``billing_email`` redacted.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    allow_psd2 = can_see_psd2(request, context)
    fee_status = await ztl_service.get_payment_fee_status(
        db, company=context.company, limit=grense if allow_psd2 else 0
    )
    response = _fee_status_response(context.company.id, fee_status)
    if not allow_psd2:
        response.billing_email = None
        response.recent_entries = []
    return response


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/gebyravtale",
    summary="Accept or revoke the PSD2 pay-per-payment fee billing agreement (human-only)",
)
async def update_payment_fee_agreement(
    payload: UpdatePaymentFeeAgreementRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PaymentFeeStatusResponse:
    """Record or revoke explicit human billing consent for pay-per-payment PSD2 transaction
    fees before initiating or approving outgoing live PSD2 payments.

    **Strictly human-only (never open to agent or integration keys):** entering into or
    revoking a commercial fee agreement requires an active paid subscription and a signed-in
    owner with ``billing:manage`` permission. Pass ``accepted: true`` together with the current
    ``terms_version`` (from ``GET .../bankkobling/gebyr``) and optional ``billing_email`` to
    accept, or ``accepted: false`` to revoke.
    """
    require_permission(context.membership.role, Permission.BILLING_MANAGE)
    if payload.accepted:
        fee_status = await ztl_service.accept_payment_fee_agreement(
            db,
            company=context.company,
            user_id=user.id,
            terms_version=payload.terms_version or "",
            billing_email=payload.billing_email,
        )
    else:
        fee_status = await ztl_service.revoke_payment_fee_agreement(
            db,
            company=context.company,
        )
    return _fee_status_response(context.company.id, fee_status)


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/banker",
    summary="List supported Nordic banks, branches, products, and constraints from ZTL",
    openapi_extra=KEY_READ,
)
async def list_supported_banks(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    land: Annotated[Literal["NO", "SE", "DK"], Query()] = "NO",
) -> list[SupportedBankResponse]:
    """Fetch runtime bank capabilities and constraints from ZTL Payment V2 for ``NO``, ``SE``,
    or ``DK``.

    Returns each bank's BIC, display name, enabled PSD2 products (``ACCOUNT_SERVICE``,
    ``PAYMENT_DOMESTIC``, ``PAYMENT_INTERNATIONAL``, ``PAYROLL``), optional selectable
    branches (such as Danske Bank Business eBanking vs District), and exact limits
    (``max_basket_size``, ``ais_max_date_range_months``, ``cancel_sca_required``).
    Refusals: 503 ``open_banking_not_configured``; 502 ``open_banking_remote``. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    verify = make_post_io_verifier(
        db, request, context, permission=Permission.LEDGER_READ, require_non_test=False
    )
    await release_db_before_io(db)
    banks = await ztl.ZTL_CLIENT.list_supported_banks(land)
    await verify(False)
    return [_bank_response(b) for b in banks]


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/valuta-krav",
    summary="List supported cross-border countries, currencies, and payment requirements from ZTL",
    openapi_extra=KEY_READ,
)
async def get_cross_border_requirements(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    mottakerland: Annotated[
        str | None, Query(min_length=2, max_length=2, pattern=r"^[A-Za-z]{2}$")
    ] = None,
) -> CrossBorderRequirementsResponse:
    """Return supported cross-border destination countries, supported currencies (including
    forward limits), and when ``mottakerland`` (ISO 3166-1 alpha-2, e.g. ``DE``, ``SE``,
    ``US``) is given, that country's exact account format requirements and Norwegian
    regulatory reporting codes.

    Refusals: 503 ``open_banking_not_configured``; 502 ``open_banking_remote``. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    verify = make_post_io_verifier(
        db, request, context, permission=Permission.LEDGER_READ, require_non_test=False
    )
    await release_db_before_io(db)
    countries = await ztl.ZTL_CLIENT.list_countries()
    currencies = await ztl.ZTL_CLIENT.list_currencies()
    req_data: dict[str, Any] | None = None
    reg_codes: list[dict[str, Any]] = []
    if mottakerland:
        req_data = await ztl.ZTL_CLIENT.get_country_payment_requirements(mottakerland.upper())
        try:
            reg_codes = await ztl.ZTL_CLIENT.list_regulatory_reporting_codes("NO")
        except (BankStatementError, httpx.HTTPError):
            logger.warning("Could not load ZTL regulatory reporting codes for country=%s", "NO")
            reg_codes = []
    await verify(False)
    return CrossBorderRequirementsResponse(
        company_id=context.company.id,
        countries=countries,
        currencies=currencies,
        country_requirements=req_data,
        regulatory_reporting_codes=reg_codes,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/selskapstyper",
    summary="List ZTL-supported company legal forms and check company eligibility",
    openapi_extra=KEY_READ,
)
async def list_supported_company_types(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    land: Annotated[Literal["NO", "SE", "DK"], Query()] = "NO",
) -> SupportedCompanyTypesResponse:
    """Fetch legal entity types supported by ZTL onboarding for ``NO``, ``SE``, or ``DK``,
    together with this company's registered ``organisation_form`` and whether it is supported.

    Refusals: 503 ``open_banking_not_configured``; 502 ``open_banking_remote``.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    verify = make_post_io_verifier(
        db, request, context, permission=Permission.LEDGER_READ, require_non_test=False
    )
    await release_db_before_io(db)
    info = await ztl_service.get_supported_company_types(
        company=context.company,
        country_code=land,
    )
    await verify(False)
    return SupportedCompanyTypesResponse(
        company_id=context.company.id,
        country_code=info.country_code,
        company_types=[
            SupportedCompanyTypeResponse(
                code=item.code,
                description=item.description,
            )
            for item in info.company_types
        ],
        company_organisation_form=info.company_organisation_form,
        company_supported=info.company_supported,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/valuta/valider",
    summary="Validate a cross-border FX payment against cutoff rules and ZTL before initiation",
    openapi_extra=key_send(
        "validere utenlandsbetaling mot bankkobling (ZTL)",
        psd2=True,
    ),
)
async def validate_cross_border_payment(
    payload: ValidateFxPaymentRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ValidateFxPaymentResponse:
    """Run a pre-flight validation of a cross-border/FX payment against Myntos cutoff rules
    and ZTL's ``POST /api/fx/payments/validate`` endpoint before initiating a live payment.

    Sends the company's orgnr and payment fields to ZTL, so agent keys always hold for
    human approval on ``/godkjenning/`` (``key_send``, ``psd2=True``). Returns
    ``valid=true`` with any FX forward/cutoff warnings, or ``valid=false`` with Norwegian
    (or English when requested) field-level error explanations. Returns 404
    ``open_banking_not_found`` if ``connected_account_id`` or ``consent_id`` belongs to
    another company. Refusals: 404 ``open_banking_not_found``; 422
    ``invalid_open_banking_request``; 503 ``open_banking_not_configured``. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    allow_psd2 = can_see_psd2(request, context)
    if not allow_psd2 and (
        payload.connected_account_id is not None or payload.consent_id is not None
    ):
        from myntos.domain.identity.errors import PermissionDeniedError

        raise PermissionDeniedError("Nøkkelen har ikke tilgang til PSD2-kontoer eller samtykker.")
    item = payload.item
    res = await ztl_service.validate_cross_border_payment_preflight(
        db,
        company=context.company,
        item=ztl_service.PaymentLineInput(
            creditor_name=item.creditor_name,
            creditor_account=item.creditor_account,
            amount=item.amount,
            due_date=item.due_date,
            currency=item.currency,
            creditor_country=item.creditor_country,
            creditor_bic=item.creditor_bic,
            kid=item.kid,
            message=item.message,
            purpose_code=item.purpose_code,
            creditor_street=item.creditor_street,
            creditor_building_number=item.creditor_building_number,
            creditor_city=item.creditor_city,
            creditor_post_code=item.creditor_post_code,
            clearing_code=item.clearing_code,
            regulatory_reporting_code=item.regulatory_reporting_code,
            regulatory_reporting_info=item.regulatory_reporting_info,
        ),
        connected_account_id=payload.connected_account_id if allow_psd2 else None,
        consent_id=payload.consent_id if allow_psd2 else None,
        allow_psd2_account_lookup=allow_psd2,
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.LEDGER_WRITE,
            require_psd2_access=allow_psd2,
        ),
    )
    lang = current_language()
    return ValidateFxPaymentResponse(
        company_id=context.company.id,
        valid=res.valid,
        errors=localize_list(res.errors, language=lang),
        warnings=localize_list(res.warnings, language=lang),
        is_forward=res.is_forward,
        ztl_request_id=res.ztl_request_id,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/onboarding",
    summary="Read stored company PSD2 onboarding status and signer progress",
    openapi_extra=key_psd2_read("se status for bankkobling (PSD2-onboarding)"),
)
async def get_open_banking_onboarding(
    context: CurrentCompany,
    db: DbSession,
) -> BankOnboardingResponse | None:
    """Return the company's latest stored ZTL onboarding record (KYC and agreement signing
    status, plus non-sensitive signer progress) directly from the database without calling
    ZTL live. Use ``POST .../onboarding/oppdater`` to refresh status from ZTL.

    Returns ``null`` when onboarding has not been started yet. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await ztl_service.get_latest_onboarding(db, company=context.company)
    return onboarding_response(row) if row is not None else None


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding/oppdater",
    summary="Refresh company PSD2 onboarding status live from ZTL",
    openapi_extra=key_write(
        "oppdatere status for bankkobling (PSD2-onboarding)",
        psd2=True,
    ),
)
async def refresh_open_banking_onboarding(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> BankOnboardingResponse | None:
    """Poll ZTL live for updated onboarding status (``Created``, ``AwaitingCustomerAction``,
    ``Processing``, ``ManualHandling``, ``Accepted``, or ``Rejected``) and persist the
    latest state.

    Returns ``null`` when onboarding has not been started yet. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await ztl_service.refresh_onboarding_status(
        db,
        company=context.company,
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.LEDGER_WRITE,
            require_psd2_access=True,
            require_non_test=False,
        ),
    )
    return onboarding_response(row) if row is not None else None


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding",
    status_code=status.HTTP_201_CREATED,
    summary="Start or resume ZTL company onboarding (human-only)",
)
async def start_open_banking_onboarding(
    payload: StartOnboardingRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> BankOnboardingResponse:
    """Initiate a new ZTL company onboarding or resume an in-progress onboarding with a fresh
    browser-unbound signing URL.

    **Strictly human-only (no agent/integration keys):** onboarding enters a legal agreement
    with the bank aggregator and requires BankID signing by authorized company signatories.
    In production, requires a paid subscription plan (403 ``open_banking_plan_required``).
    Refusals: 403 ``open_banking_plan_required``; 422 ``invalid_open_banking_request``;
    503 ``open_banking_not_configured``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ztl_service.start_or_resume_onboarding(
        db,
        company=context.company,
        redirect_url=payload.redirect_url,
        country_code=payload.country_code,
        organization_number_override=payload.organization_number_override,
        ais_only=payload.ais_only,
        user_id=user.id,
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.ORGANIZATION_MANAGE,
            human_only=True,
        ),
    )
    return onboarding_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding/avbryt",
    summary="Cancel an active ZTL company onboarding so a fresh flow can start (human-only)",
)
async def cancel_open_banking_onboarding(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> BankOnboardingResponse:
    """Irreversibly cancel an in-progress ZTL onboarding (``Created`` or
    ``AwaitingCustomerAction``) and refresh its status to ``Rejected`` so the company can
    start a brand-new onboarding if desired.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_conflict``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ztl_service.cancel_company_onboarding(
        db,
        company=context.company,
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.ORGANIZATION_MANAGE,
            human_only=True,
        ),
    )
    return onboarding_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/onboarding/utland",
    summary="Start international payments enablement for an onboarded company (human-only)",
)
async def enable_open_banking_international_payments(
    payload: EnableInternationalPaymentsRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> BankOnboardingResponse:
    """Initiate ZTL's KYC enablement flow for international / cross-border payments for a
    company whose main onboarding is already ``Accepted``.

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_onboarding_required``.
    Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await ztl_service.start_international_payments_enablement(
        db,
        company=context.company,
        redirect_url=payload.redirect_url,
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.ORGANIZATION_MANAGE,
            human_only=True,
        ),
    )
    return onboarding_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/abonnement/avslutt",
    summary="Cancel the company's ZTL subscription and revoke local consents (human-only)",
)
async def deactivate_open_banking_subscription(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    payload: DeactivateSubscriptionRequest | None = None,
) -> DeactivateSubscriptionResponse:
    """Cancel this company's active ZTL subscription (``PATCH /api/companies/subscription/cancel``)
    to stop per-company billing, mark local ZTL onboardings ``Cancelled``, and revoke all
    active/pending local ZTL consents.

    **Strictly human-only (no agent/integration keys):** cancelling an organization-level
    banking subscription and revoking live bank access is an owner/admin security and billing
    action. Tolerates 404 from ZTL if no remote subscription is currently active. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or DeactivateSubscriptionRequest()
    res = await ztl_service.deactivate_company_subscription(
        db,
        company=context.company,
        country_code=body.country_code,
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.ORGANIZATION_MANAGE,
            human_only=True,
            require_non_test=False,
        ),
    )
    return DeactivateSubscriptionResponse(
        company_id=context.company.id,
        country_code=res.country_code,
        organization_number=res.organization_number,
        remote_cancelled=res.remote_cancelled,
        onboardings_updated=res.onboardings_updated,
        consents_revoked=res.consents_revoked,
        ztl_request_id=res.ztl_request_id,
    )
