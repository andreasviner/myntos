"""E-faktura over Peppol: registering, sending and receiving EHF documents.

From 1 January 2027 a sale to another Norwegian business is documented by an
e-invoice (EHF), delivered over Peppol, the European network for business
documents. Myntos writes outgoing EHF XML at issue and freezes it unchanged;
these routes hand it to Ademico (the certified Peppol access point), follow
whether it arrived, opt companies into receiving supplier EHF invoices in
ELMA/Peppol, and let users or agents review and book received EHFs into the
ledger with a readable PDF archived beside each voucher.

Registration and receiving opt-in are admin-only (``ORGANIZATION_MANAGE``) and
closed to agent keys: deciding which business invoices are sent or received
for is the company's own act, and requires the company to have been confirmed
through Altinn first.

Sending an outgoing invoice is ``key_send`` (always waits for the person's
approval on ``/godkjenning/``); booking an incoming invoice is ``key_post``
(cannot be undone); dismissing or reopening an unbooked incoming invoice is
``key_write``.

The access point (:mod:`myntos.integrations.ademico`) and public Peppol SMP
lookup (:mod:`myntos.integrations.peppol_smp`) are called here, never from
:mod:`myntos.domain.peppol` (docs/ARCHITECTURE.md, «Backend layout»).
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.deps import (
    FAKTURA_INTEGRATION,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_send,
    key_write,
)
from myntos.api.v1.peppol_incoming import router as _incoming_router
from myntos.api.v1.peppol_schemas import (
    BookIncomingRequest,
    EhfMonthlyUsageResponse,
    IncomingAllowanceChargeResponse,
    IncomingAttachmentResponse,
    IncomingInvoiceDetailResponse,
    IncomingInvoiceSummaryResponse,
    IncomingLineResponse,
    IncomingTaxSubtotalResponse,
    PeppolAvailabilityResponse,
    PeppolRegistrationResponse,
    PeppolStandingResponse,
    RecipientResponse,
    SetReceivingRequest,
    SettleTransmissionRequest,
    SyncResponse,
    TransmissionResponse,
)
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.core.security import read_bounded_body
from myntos.domain.faktura.models import DocumentType
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import (
    AccessPointRefusedError,
    AccessPointUnavailableError,
    PeppolNotAvailableError,
    ReceivingConflictError,
    RecipientNotOnPeppolError,
    SendUncertainError,
)
from myntos.domain.peppol.models import (
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import ademico, peppol_smp, peppol_sync

router = APIRouter(tags=["e-faktura"])

_UNAVAILABLE = "fikk ikke kontakt med tilgangspunktet for e-faktura. Prøv igjen om litt"

SyncSessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_import_sessions)]

logger = logging.getLogger(__name__)

__all__ = [
    "BookIncomingRequest",
    "EhfMonthlyUsageResponse",
    "IncomingAllowanceChargeResponse",
    "IncomingAttachmentResponse",
    "IncomingInvoiceDetailResponse",
    "IncomingInvoiceSummaryResponse",
    "IncomingLineResponse",
    "IncomingTaxSubtotalResponse",
    "PeppolAvailabilityResponse",
    "PeppolRegistrationResponse",
    "PeppolStandingResponse",
    "RecipientResponse",
    "SetReceivingRequest",
    "SettleTransmissionRequest",
    "SyncResponse",
    "TransmissionResponse",
    "router",
    "transmission_response",
]


def transmission_response(transmission: PeppolTransmission) -> TransmissionResponse:
    return TransmissionResponse(
        id=transmission.id,
        status=transmission.status,
        recipient=transmission.recipient,
        sent_at=transmission.sent_at,
        status_checked_at=transmission.status_checked_at,
        failure_category=transmission.failure_category,
        failure_message=transmission.failure_message,
    )


def _require_access_point() -> None:
    if not ademico.is_configured():
        raise PeppolNotAvailableError("e-faktura er ikke satt opp i denne installasjonen av Myntos")


def _refused(
    what: str, error: ademico.AdemicoRefusedError | ademico.ParticipantConflictError
) -> AccessPointRefusedError:
    found = "; ".join(error.problems)
    detail = f"tilgangspunktet avviste {what}" + (f": {found}" if found else "")
    return AccessPointRefusedError(detail, error.problems)


def _standing_fields(standing: peppol_service.Standing) -> dict[str, bool]:
    return {
        "available": standing.available,
        "company_confirmed": standing.company_confirmed,
        "registered": standing.registered,
        "verified": standing.verified,
        "can_send": standing.can_send,
        "can_receive": standing.can_receive,
    }


async def _ensure_remote_entity(
    context: CurrentCompany, db: DbSession, *, initial_receiving: bool = False
) -> tuple[ademico.RemoteEntity, PeppolRegistration]:
    """Adopt or create the company's legal entity at Ademico and record it locally."""
    company = context.company
    orgnr = require_company_orgnr(company, feature="E-faktura over Peppol (EHF)")
    address, postal_code, city = peppol_service.registered_address(company)
    registration = await peppol_service.get_registration(db, company=company)
    remote = await ademico.find_legal_entity(orgnr)
    if remote is None:
        remote = await ademico.create_legal_entity(
            orgnr=orgnr,
            name=company.name,
            address=address,
            postal_code=postal_code,
            city=city,
            receiving=initial_receiving,
        )
    # Send registration never silently flips receiving on locally: receiving
    # is always an explicit choice on PUT …/peppol/mottak so two sets of books
    # for the same orgnr never hijack each other's inbox.
    recorded = await peppol_service.record_registration(
        db,
        company=company,
        registration=registration,
        remote_company_id=remote.legal_entity_id,
        remote_registration_id=remote.peppol_registration_id,
        verified=True,
    )
    return remote, recorded


def _monthly_usage_response(quota: peppol_service.EhfMonthlyQuota) -> EhfMonthlyUsageResponse:
    return EhfMonthlyUsageResponse(
        used=quota.used,
        sent=quota.sent,
        received=quota.received,
        limit=quota.limit,
        remaining=quota.remaining,
        resets_at=quota.resets_at,
    )


@router.get("/peppol/status", openapi_extra=KEY_READ)
async def peppol_availability(
    _user: CurrentUser,
    orgnr: Annotated[str | None, Query(pattern=r"^\d{9}$")] = None,
) -> PeppolAvailabilityResponse:
    """Whether Peppol is available, and optionally whether an orgnr already receives EHF.

    Used during new-company setup before a company row exists, so the form can
    default to activating both sending and receiving of EHF and detect up front
    when an organisasjonsnummer is already registered for receiving in another
    accounting program. Requires authentication so Myntos is never an anonymous
    proxy for public Peppol SML/SMP lookups. Transient DNS/SMP failures return
    ``already_receiving_on_peppol: null`` instead of blocking company setup.
    """
    available = ademico.is_configured()
    if not available or orgnr is None:
        return PeppolAvailabilityResponse(
            available=available,
            orgnr=orgnr,
            already_receiving_on_peppol=None,
        )
    try:
        receives = await peppol_smp.can_receive(orgnr, credit_note=False)
    except peppol_smp.SmpLookupError:
        receives = None
    return PeppolAvailabilityResponse(
        available=True,
        orgnr=orgnr,
        already_receiving_on_peppol=receives,
    )


@router.get("/companies/{company_id}/peppol", openapi_extra=KEY_READ)
async def peppol_standing(context: CurrentCompany, db: DbSession) -> PeppolStandingResponse:
    """Whether this company can send and receive invoices as EHF over Peppol.

    The steps in order: ``available`` (this Myntos has a Peppol access point),
    ``company_confirmed`` (someone proved through Altinn that they may act for
    the company), ``registered`` (an admin registered the company with the
    access point) and ``verified`` (ready to send). ``can_send`` is all of
    them. ``can_receive`` is true when an admin has also switched on receiving
    supplier EHF invoices in ELMA/Peppol for this company.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    registration = await peppol_service.get_registration(db, company=context.company)
    available = (
        not getattr(context.company, "is_test", False)
        and context.company.has_orgnr
        and ademico.is_configured()
    )
    standing = peppol_service.Standing(
        available=available,
        company_confirmed=context.company.is_verified,
        registration=registration,
    )
    usage = (
        _monthly_usage_response(
            await peppol_service.monthly_ehf_quota(db, company_id=context.company.id)
        )
        if available
        else None
    )
    return PeppolStandingResponse(**_standing_fields(standing), monthly_usage=usage)


@router.post("/companies/{company_id}/peppol")
async def register_peppol(context: CurrentCompany, db: DbSession) -> PeppolRegistrationResponse:
    """Register the company with Ademico for sending EHF over Peppol.

    Admins only (``ORGANIZATION_MANAGE``), closed to agent keys, and only for a
    company confirmed through Altinn (409 ``company_not_confirmed`` otherwise).
    Registers the company for **sending only** (``peppolRegistration: false``),
    so it never disturbs an existing Peppol/ELMA inbox in another program. Use
    ``PUT …/peppol/mottak`` to opt into receiving incoming EHF invoices.

    409 ``company_address_missing`` when the company has no business address;
    502 when Ademico refused or could not be reached; 503
    ``peppol_not_available`` when this Myntos has no access point.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Registrering for e-faktura (EHF)")
    require_company_orgnr(context.company, feature="Registrering for e-faktura (EHF)")
    _require_access_point()
    peppol_service.require_registrable(context.company)
    try:
        _, registration = await _ensure_remote_entity(context, db, initial_receiving=False)
    except (ademico.AdemicoRefusedError, ademico.ParticipantConflictError) as error:
        raise _refused("registreringen", error) from error
    except ademico.AdemicoError as error:
        raise AccessPointUnavailableError(_UNAVAILABLE) from error
    standing = peppol_service.Standing(
        available=True, company_confirmed=True, registration=registration
    )
    usage = _monthly_usage_response(
        await peppol_service.monthly_ehf_quota(db, company_id=context.company.id)
    )
    return PeppolRegistrationResponse(
        **_standing_fields(standing), monthly_usage=usage, verification_url=None
    )


@router.put("/companies/{company_id}/peppol/mottak")
async def set_peppol_receiving(
    payload: SetReceivingRequest, context: CurrentCompany, db: DbSession
) -> PeppolStandingResponse:
    """Enable or disable receiving incoming EHF invoices over Peppol (ELMA/SMP).

    Admins only (``ORGANIZATION_MANAGE``) and closed to agent keys. Publishing
    a Norwegian organisasjonsnummer to receive in Peppol/ELMA is exclusive: a
    business can only receive through one access point at a time.

    - ``enabled: true`` checks that no other active Myntos company receives for
      this orgnr (409 ``receiving_already_claimed``), registers the legal entity
      at Ademico if needed, and publishes it to SML/SMP. If the orgnr is already
      registered to receive at another provider (e.g. Fiken or Tripletex),
      returns 409 ``receiving_conflict`` telling the admin to switch off
      receiving there first.
    - ``enabled: false`` unpublishes the participant from SML/SMP while keeping
      sending active, freeing the orgnr for another program.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Mottak av e-faktura (EHF)")
    orgnr = require_company_orgnr(context.company, feature="Mottak av e-faktura (EHF)")
    _require_access_point()
    company = context.company
    peppol_service.require_registrable(company)
    address, postal_code, city = peppol_service.registered_address(company)

    if payload.enabled:
        await peppol_service.require_receiving_claimable(db, company=company)

    try:
        remote, registration = await _ensure_remote_entity(context, db, initial_receiving=False)
        if remote.peppol_registration_id is None:
            logger.error(
                "Ademico legal entity %s has no peppolRegistrationId",
                remote.legal_entity_id,
            )
            raise AccessPointUnavailableError(_UNAVAILABLE)
        if (
            remote.receiving_enabled != payload.enabled
            or remote.publish_in_directory != payload.enabled
        ):
            await ademico.set_receiving(
                remote.legal_entity_id,
                remote.peppol_registration_id,
                orgnr=orgnr,
                name=company.name,
                address=address,
                postal_code=postal_code,
                city=city,
                enabled=payload.enabled,
                registration_date=remote.registration_date,
                update_registration=remote.receiving_enabled != payload.enabled,
            )
    except ademico.ParticipantConflictError as error:
        if payload.enabled:
            raise ReceivingConflictError(
                "organisasjonsnummeret er allerede registrert for mottak av e-faktura hos et "
                "annet tilgangspunkt (for eksempel i et annet regnskapsprogram). Slå av mottak "
                "av EHF der først, og prøv igjen"
            ) from error
        raise _refused("oppdateringen av mottak", error) from error
    except ademico.AdemicoRefusedError as error:
        raise _refused("oppdateringen av mottak", error) from error
    except ademico.AdemicoError as error:
        raise AccessPointUnavailableError(_UNAVAILABLE) from error

    peppol_service.set_receiving_state(registration, enabled=payload.enabled)
    await db.flush()
    standing = peppol_service.Standing(
        available=True, company_confirmed=True, registration=registration
    )
    usage = _monthly_usage_response(
        await peppol_service.monthly_ehf_quota(db, company_id=company.id)
    )
    return PeppolStandingResponse(**_standing_fields(standing), monthly_usage=usage)


@router.get(
    "/companies/{company_id}/peppol/mottaker",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def peppol_recipient(
    context: CurrentCompany,
    orgnr: Annotated[str, Query(pattern=r"^\d{9}$")],
    kreditnota: bool = False,
) -> RecipientResponse:
    """Whether a customer can receive an invoice (or credit note) as EHF over Peppol.

    ``orgnr`` is the customer's organisasjonsnummer, nine digits, which is
    their address on Peppol. Ask before issuing an invoice to a business: when
    ``can_receive`` is true, sending it as EHF right after issuing is the
    normal way it goes, and from 1 January 2027 the required one for a sale to
    another business that keeps accounts. When false, the customer is not
    registered to receive this kind of document and gets the PDF.

    Queries the public Peppol SML/SMP (including ELMA in Norway) directly;
    sends and stores no accounting data. 503 ``peppol_not_available`` when this
    Myntos has no access point, 502 ``access_point_unavailable`` when the
    public lookup could not be reached.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    _require_access_point()
    try:
        receives = await peppol_smp.can_receive(orgnr, credit_note=kreditnota)
    except peppol_smp.SmpLookupError as error:
        raise AccessPointUnavailableError(_UNAVAILABLE) from error
    return RecipientResponse(orgnr=orgnr, can_receive=receives)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/send",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_send("sende fakturaen som EHF til kunden") | FAKTURA_INTEGRATION,
)
async def send_faktura(
    document_id: int,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    db: DbSession,
) -> TransmissionResponse:
    """Send an issued invoice or credit note to the customer as EHF over Peppol.

    What is sent is the EHF (the Norwegian e-invoice, an XML file) that was
    made when the document was issued, unchanged. It goes to the customer's
    organisasjonsnummer (orgnr, the Norwegian business register number), which
    is their address on Peppol. Nothing is e-mailed.

    An AI agent's key always waits for its person's approval, whatever the key
    may do on its own, because an invoice that has gone cannot be called back.
    A server's integration key (``myntos_ik_``), which an owner made for
    invoicing and bound to the server's IP addresses, sends at once: the
    owner's decision of 2026-11-26. It sends invoices only; a credit note is
    403 ``not_for_integration_keys``.

    ``status`` in the answer is ``pending`` (queued for AS4 delivery),
    ``delivered`` or ``failed``. Follow it with ``GET …/forsendelse``.
    Refusals: 409 ``not_registered``, 409 ``not_sendable``, 409
    ``already_sent``, 409 ``recipient_not_on_peppol``, 502 ``send_uncertain``,
    502 ``access_point_refused`` or ``access_point_unavailable``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    require_company_orgnr(context.company, feature="Sending av e-faktura over Peppol (EHF)")
    _require_access_point()
    company_id = context.company.id
    # The owner's line for integrations was invoices, not credit notes: a
    # server that may make and send invoices has no business sending a credit
    # note somebody else made, which cannot be called back either.
    forbid_credit_note = bool(context.agent_key is not None and context.agent_key.is_integration)
    reserved = await peppol_service.reserve_send(
        db,
        company=context.company,
        document_pk=document_id,
        forbid_credit_note=forbid_credit_note,
    )
    # Commit the reservation before uploading to Ademico (up to 90s) so the
    # database connection and SalesDocument row lock are released back to the
    # pool while uq_peppol_transmission_live blocks concurrent duplicate sends.
    await db.commit()

    kind = "kreditnota" if reserved.document_type is DocumentType.KREDITNOTA else "faktura"
    filename = f"{kind}-{reserved.document_number or reserved.document_id}.xml"

    try:
        sent = await ademico.send(xml=reserved.xml, filename=filename)
    except ademico.RecipientUnreachableError as error:
        await peppol_service.discard_reserved_send(
            db, company_id=company_id, transmission_id=reserved.transmission_id
        )
        await db.commit()
        raise RecipientNotOnPeppolError(
            "kunden kan ikke motta e-faktura (EHF), så ingenting ble sendt. "
            "Send PDF-en til kunden selv"
        ) from error
    except (ademico.AdemicoRefusedError, ademico.ParticipantConflictError) as error:
        refused_err = _refused("fakturaen", error)
        await peppol_service.fail_reserved_send(
            db,
            company_id=company_id,
            transmission_id=reserved.transmission_id,
            failure_category="access_point_refused",
            failure_message=str(refused_err),
        )
        await db.commit()
        raise refused_err from error
    except ademico.SendTimedOutError as error:
        uncertain_msg = (
            "Sendingen fikk et usikkert svar fra tilgangspunktet, så vi vet ikke om fakturaen "
            "kom frem. Spør kunden om fakturaen har kommet frem før du sender på nytt."
        )
        await peppol_service.mark_reserved_send_uncertain(
            db,
            company_id=company_id,
            transmission_id=reserved.transmission_id,
            document_id=reserved.document_id,
            failure_category="send_uncertain",
            failure_message=uncertain_msg,
        )
        await ext.record_peppol_ehf_usage(db, company_id=company_id)
        await db.commit()
        raise SendUncertainError(uncertain_msg) from error
    except ademico.AdemicoError as error:
        await peppol_service.fail_reserved_send(
            db,
            company_id=company_id,
            transmission_id=reserved.transmission_id,
            failure_category="transport",
            failure_message=_UNAVAILABLE,
        )
        await db.commit()
        raise AccessPointUnavailableError(_UNAVAILABLE) from error
    except Exception:
        uncertain_msg = (
            "Sendingen fikk et usikkert svar på grunn av en uventet feil under overføring. "
            "Spør kunden om fakturaen har kommet frem før du sender på nytt."
        )
        await peppol_service.mark_reserved_send_uncertain(
            db,
            company_id=company_id,
            transmission_id=reserved.transmission_id,
            document_id=reserved.document_id,
            failure_category="send_uncertain",
            failure_message=uncertain_msg,
        )
        await db.commit()
        raise

    transmission = await peppol_service.complete_reserved_send(
        db,
        company_id=company_id,
        transmission_id=reserved.transmission_id,
        remote_document_id=sent.id,
        status=TransmissionStatus(sent.delivery.status),
        failure_category=sent.delivery.failure_category,
        failure_message=sent.delivery.failure_message,
    )
    if transmission.status != TransmissionStatus.FAILED:
        await ext.record_peppol_ehf_usage(db, company_id=company_id)
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=company_id,
        event_type="faktura.sendt",
        resource_type="sales_document",
        resource_id=reserved.document_id,
    )
    return transmission_response(transmission)


@router.get(
    "/companies/{company_id}/faktura/{document_id}/forsendelse",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def faktura_transmission(
    document_id: int, context: CurrentCompany, db: DbSession
) -> TransmissionResponse:
    """Stored EHF delivery status for an invoice sent over Peppol (read-only).

    Reads the latest transmission strictly from the database without calling
    Ademico live. Use ``POST .../forsendelse/oppdater`` to poll the access
    point while status is ``pending``. ``delivered`` means the customer's
    access point acknowledged it; ``failed`` comes with ``failure_category``
    and ``failure_message``, and a failed send may be retried with
    ``POST …/send``.

    404 ``transmission_not_found`` when never sent; 404 ``invoice_not_found``
    when the id is not one of this company's documents. Needs ``invoices:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    latest = await peppol_service.latest_transmission(
        db, company=context.company, document_pk=document_id
    )
    return transmission_response(latest)


@router.post(
    "/companies/{company_id}/faktura/{document_id}/forsendelse/oppdater",
    openapi_extra=key_write("oppdatere leveringsstatus for sendt EHF-faktura")
    | FAKTURA_INTEGRATION,
)
async def refresh_faktura_transmission(
    document_id: int, context: CurrentCompany, db: DbSession
) -> TransmissionResponse:
    """Poll Ademico live for the latest EHF delivery status of a pending send.

    When the latest send is ``pending`` (and not uncertain) and Ademico is
    configured, asks the access point for updated delivery state and stores
    the answer. If the access point cannot be reached, returns the stored row.
    Needs ``invoices:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    latest = await peppol_service.latest_transmission(
        db, company=context.company, document_pk=document_id
    )
    if (
        latest.status == TransmissionStatus.PENDING
        and not peppol_service.is_uncertain_transmission(latest)
        and ademico.is_configured()
    ):
        try:
            delivery = await ademico.delivery(latest.remote_document_id)
        except ademico.AdemicoError as error:
            log = logger.warning if getattr(error, "logged", False) else logger.error
            log(
                "Could not refresh Peppol delivery status for transmission %s (%s)",
                latest.id,
                type(error).__name__,
                exc_info=None if getattr(error, "logged", False) else error,
            )
            return transmission_response(latest)
        await peppol_service.record_delivery(
            db,
            latest,
            status=TransmissionStatus(delivery.status),
            failure_category=delivery.failure_category,
            failure_message=delivery.failure_message,
        )
    return transmission_response(latest)


@router.post(
    "/companies/{company_id}/peppol/sendinger/{transmission_id}/avklar",
    openapi_extra=key_post("avklare usikker EHF-sending"),
)
async def settle_peppol_transmission(
    transmission_id: int,
    payload: SettleTransmissionRequest,
    context: CurrentCompany,
    db: DbSession,
) -> TransmissionResponse:
    """Resolve an uncertain outgoing EHF transmission once confirmed with the customer.

    When an EHF upload to the Peppol access point times out, drops mid-response,
    or receives HTTP 502/503/504, Myntos keeps the transmission in ``pending``
    with ``failure_category`` set to ``send_uncertain``, ``send_timeout``, or
    ``send_in_progress`` and blocks blind retries so the customer is never
    billed twice. Automatic background Peppol sweeps skip uncertain rows so
    their warning is never overwritten.

    After asking the customer whether the e-invoice arrived, call this route
    with ``outcome`` set to:
    - ``"delivered"`` if the customer received it (marks the send delivered and
      clears the warning), or
    - ``"failed"`` if the customer did not receive it (marks the send failed
      with an optional ``note`` and unlocks ``POST …/faktura/{id}/send`` for a
      clean retry).

    Requires ``ledger:write`` (agent keys need ``post``). Refusals: 404
    ``transmission_not_found`` when the id does not belong to this company;
    409 ``transmission_not_uncertain`` when the transmission is already settled
    or is not an uncertain pending send.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    settled = await peppol_service.settle_uncertain_transmission(
        db,
        company=context.company,
        transmission_id=transmission_id,
        outcome=payload.outcome,
        note=payload.note,
    )
    return transmission_response(settled)


# --- Ademico's webhook --------------------------------------------------------------


def _is_ademico(authorization: str | None, secret: str) -> bool:
    """Whether a request carries the Basic Auth credentials Myntos gave Ademico."""
    if not authorization:
        return False
    scheme, _, encoded = authorization.strip().partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return False
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return False
    user, sep, password = decoded.partition(":")
    if not sep:
        return False
    # Both halves compared in full whatever the first says, so the time taken
    # tells a caller nothing about which half was wrong.
    user_ok = hmac.compare_digest(user.encode(), ademico.WEBHOOK_USER.encode())
    password_ok = hmac.compare_digest(password.encode(), secret.encode())
    return user_ok and password_ok


@router.post("/webhooks/ademico", include_in_schema=False)
async def ademico_webhook(request: Request, sessions: SyncSessions) -> Response:
    """Ademico saying a Peppol event happened. Read back; never believed.

    Server to server: a delivery, a buyer's answer, or a received EHF for any
    company under this deployment, pushed with the Basic Auth credentials Myntos
    gave Ademico (user ``ademico``, password ``ADEMICO_WEBHOOK_SECRET``). Accepts
    both V2 and V1 notification shapes during migration, plus Ademico V2's
    ``WEBHOOK_VERIFICATION`` probe before saving active V2 webhook settings. The
    body only names documents; each is read back from Ademico before anything
    is stored (myntos.integrations.peppol_sync).

    503 when no secret or no access point is configured, and when Ademico could
    not confirm an event yet, so it pushes again. 401 on wrong credentials. 200
    otherwise (which Ademico treats as acknowledgement of a pushed event),
    including for ``WEBHOOK_VERIFICATION``, an event that is not ours, and a
    body with nothing readable in it: no retry changes the latter, and the sweep
    behind the webhook finds whatever was in it.
    """
    settings = get_settings()
    if (
        not settings.ademico_webhook_configured
        or settings.ademico_webhook_secret is None
        or not ademico.is_configured()
    ):
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    secret = settings.ademico_webhook_secret.get_secret_value().strip()
    if not _is_ademico(request.headers.get("authorization"), secret):
        # WARNING, not ERROR: anyone on the internet can knock. A wrong secret
        # at Ademico shows up as the sweep's ERROR instead.
        logger.warning("Refused a call to the Ademico webhook without its credentials")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    raw_body = await read_bounded_body(request, max_bytes=1024 * 1024)
    if raw_body is None:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    try:
        body: object = json.loads(raw_body)
    except (ValueError, RecursionError):
        body = None
    if ademico.is_webhook_verification(body):
        # V2 settings updates with active=true and payloadVersion=V2 send a
        # synchronous WEBHOOK_VERIFICATION probe (no eventType/notificationId)
        # before saving; answer 200 without creating records or logging errors.
        logger.info("Acknowledged Ademico webhook verification request")
        return Response(status_code=status.HTTP_200_OK)

    notifications = ademico.notifications_from_push(body)
    if not notifications:
        # Log key names only: values may name companies or documents (docs/operator.md).
        keys = sorted(body)[:20] if isinstance(body, dict) else []
        logger.error(
            "Ademico webhook body had no notification Myntos could read (type=%s keys=%s)",
            type(body).__name__,
            ",".join(str(key) for key in keys),
        )
        return Response(status_code=status.HTTP_200_OK)

    result = await peppol_sync.handle_push(sessions, notifications)
    if result.retry:
        logger.warning(
            "Answering 503 to Ademico webhook so %d event(s) are retried (handled=%d)",
            len(notifications),
            result.handled,
        )
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(status_code=status.HTTP_200_OK)


# --- Incoming EHF invoices & credit notes -----------------------------------------


@router.post(
    "/companies/{company_id}/peppol/synkroniser",
    openapi_extra=key_write("synkronisere e-fakturaer fra Peppol"),
)
async def sync_peppol(context: CurrentCompany, sessions: SyncSessions) -> SyncResponse:
    """Check the access point now for delivery updates and incoming EHF invoices.

    Ademico tells Myntos about each received invoice and each delivery as it
    happens, and Myntos also checks by itself every 30 minutes, so this is
    rarely needed. Call it when a user or agent expects a supplier invoice that
    has not appeared, or wants to be sure the inbox is complete before booking.
    Stores nothing that was not already delivered to Ademico, and never posts
    to the ledger. Serialized with a short cooldown between runs so repeated
    calls do not hammer Ademico. Answers with counts for this company only.
    Needs ``ledger:write`` (agent keys need ``write``). 503
    ``peppol_not_available`` when no access point is configured; 502
    ``access_point_unavailable`` when Ademico cannot be reached.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Synkronisering av e-faktura (Peppol)")
    require_company_orgnr(context.company, feature="Sending av e-faktura over Peppol (EHF)")
    _require_access_point()
    try:
        summary = await peppol_sync.sync_once(sessions, respect_cooldown=True)
    except ademico.AdemicoError as error:
        raise AccessPointUnavailableError(_UNAVAILABLE) from error
    return SyncResponse(
        received=summary.received_for(context.company.id),
        deliveries_updated=summary.deliveries_updated_for(context.company.id),
    )


router.include_router(_incoming_router)
