"""Company-level recurring invoice prerequisite setup routes (``/faste-fakturaer/oppsett``).

Mounted before ``recurring.router`` so the literal ``oppsett`` segment never
collides with the integer ``{recurring_id}`` path parameter. Narrower than
``PATCH /companies/{company_id}`` so connected AI agents and in-app KI chat can
check and complete recurring invoice prerequisites (reply-to email, default
delivery channel, optional BCC) after human confirmation without ever touching
company-wide security, VAT, orgnr, bank-account, or AI privacy switches.
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.deps import KEY_READ, CurrentCompany, DbSession, key_write
from myntos.core.clock import as_utc
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.models import RecurringDeliveryChannel
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company

from .recurring_schemas import RecurringSetupResponse, UpdateRecurringSetupRequest

router = APIRouter(tags=["faktura"])


def _recurring_setup_response(company: Company, *, can_complete: bool) -> RecurringSetupResponse:
    try:
        default_channel = RecurringDeliveryChannel(company.recurring_default_channel)
    except ValueError:
        default_channel = RecurringDeliveryChannel.AUTO
    return RecurringSetupResponse(
        ready=company.is_recurring_setup_complete,
        has_bank_account=any(acct.is_invoice_eligible for acct in company.bank_accounts),
        email=company.email,
        invoice_bcc_email=company.invoice_bcc_email,
        recurring_default_channel=default_channel,
        recurring_setup_completed=company.is_recurring_setup_complete,
        recurring_setup_completed_at=(
            None
            if company.recurring_setup_completed_at is None
            else as_utc(company.recurring_setup_completed_at)
        ),
        can_complete=can_complete,
        missing_requirements=recurring_service.recurring_setup_missing_requirements(company),
    )


@router.get("/companies/{company_id}/faste-fakturaer/oppsett", openapi_extra=KEY_READ)
async def get_faste_fakturaer_oppsett(context: CurrentCompany) -> RecurringSetupResponse:
    """Read whether company prerequisites for recurring invoices (faste fakturaer) are complete.

    Before a company can create its first recurring invoice template
    (``POST …/faste-fakturaer``), three prerequisites must be in place:
    1. At least one registered company bank account (``has_bank_account``;
       bank accounts are human-only and added under ``/organisasjon/#selskap``).
    2. A company reply-to email address (``email``, Norwegian «Svaradresse / Svar til»).
    3. Explicit confirmation of default delivery channel (``recurring_default_channel``)
       and optional default blind copy (``invoice_bcc_email``) via
       ``PUT …/faste-fakturaer/oppsett`` (or ``Faktura -> Innstillinger``).

    Returns ``ready``, current values, ``can_complete`` (true for owners and
    administrators), and ``missing_requirements``. Registered before
    ``/faste-fakturaer/{recurring_id}``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    return _recurring_setup_response(
        context.company,
        can_complete=has_permission(context.membership.role, Permission.ORGANIZATION_MANAGE),
    )


@router.put(
    "/companies/{company_id}/faste-fakturaer/oppsett",
    openapi_extra=key_write("fullføre oppsett for faste fakturaer", always_approve=True),
)
async def update_faste_fakturaer_oppsett(
    payload: UpdateRecurringSetupRequest,
    context: CurrentCompany,
    db: DbSession,
) -> RecurringSetupResponse:
    """Save recurring invoice defaults and mark company recurring setup complete.

    Narrower alternative to ``PATCH /companies/{company_id}`` limited strictly
    to the company's reply-to email (``email``), optional default blind copy
    (``invoice_bcc_email``), default delivery channel
    (``recurring_default_channel``: ``auto``, ``ehf``, ``epost``,
    ``ehf_og_epost``, or ``ingen``), and ``complete_recurring_setup`` (defaults
    to ``true``). Never modifies bank accounts, organisation number, VAT status,
    or AI settings.

    Call this after confirming the user's reply-to email, default delivery
    preference, and optional blind copy whenever ``GET …/faste-fakturaer/oppsett``
    reports ``ready: false``, before calling ``POST …/faste-fakturaer``.

    Refusals: 403 ``permission_denied`` when the caller is not an owner or
    administrator (``organization:manage``); 422 ``invalid_email`` for a
    malformed email address; 422 ``invalid_recurring_setup`` when the company
    still lacks a bank account or reply-to email.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    email_sent = "email" in payload.model_fields_set
    raw_email = (payload.email or "").strip() if email_sent else ""
    validated_email = identity_service.validate_email_address(raw_email) if raw_email else None

    bcc_sent = "invoice_bcc_email" in payload.model_fields_set
    raw_bcc = (payload.invoice_bcc_email or "").strip() if bcc_sent else ""
    validated_bcc = identity_service.validate_email_address(raw_bcc) if raw_bcc else None

    company = await ledger_service.update_company_profile(
        db,
        company=context.company,
        email=validated_email,
        clear_email=email_sent and validated_email is None,
        invoice_bcc_email=validated_bcc,
        clear_invoice_bcc_email=bcc_sent and validated_bcc is None,
        recurring_default_channel=(
            payload.recurring_default_channel.value
            if payload.recurring_default_channel is not None
            else None
        ),
        complete_recurring_setup=payload.complete_recurring_setup,
    )
    return _recurring_setup_response(company, can_complete=True)
