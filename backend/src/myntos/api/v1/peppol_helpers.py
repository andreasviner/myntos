"""Shared response serialization and Ademico registration helpers for Peppol / EHF routes."""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from fastapi import HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from myntos import ext
from myntos.api.deps import CurrentCompany, DbSession
from myntos.api.v1._altinn_inflight import run_uninterruptible
from myntos.api.v1.peppol_schemas import (
    EhfMonthlyUsageResponse,
    IncomingAllowanceChargeResponse,
    IncomingAttachmentResponse,
    IncomingInvoiceDetailResponse,
    IncomingInvoiceSummaryResponse,
    IncomingLineResponse,
    IncomingTaxSubtotalResponse,
    TransmissionResponse,
)
from myntos.auth.company_2fa import assert_company_2fa_satisfied
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import as_utc, utc_now
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.faktura.models import DocumentType
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentAccessDisabledError,
    AgentKeyStoppedError,
    IntegrationKeyStoppedError,
    NotForAgentKeysError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyKind,
    CompanyMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyNotFoundError, CompanyOrgnrLockedError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.errors import (
    AccessPointRefusedError,
    AccessPointUnavailableError,
    PeppolNotAvailableError,
    ReceivingAlreadyClaimedError,
    RecipientNotOnPeppolError,
    SendUncertainError,
)
from myntos.domain.peppol.models import (
    PeppolIncomingDocument,
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.integrations import ademico

logger = logging.getLogger(__name__)

_MAX_PG_INT32 = 2_147_483_647
PgIdPath = Annotated[int, Path(ge=1, le=_MAX_PG_INT32)]
_MAX_BASIC_AUTH_ENCODED_LEN = 4096

UNAVAILABLE_DETAIL = "fikk ikke kontakt med tilgangspunktet for e-faktura. Prøv igjen om litt"
_ORGNR_CHANGED_DETAIL = (
    "organisasjonsnummeret ble endret mens kallet mot tilgangspunktet pågikk. Prøv igjen."
)


@dataclass(frozen=True)
class PostIoActor:
    """Immutable caller identity captured before releasing the DB connection for I/O."""

    company_id: int
    membership_id: int
    user_id: int
    session_id: int | None
    agent_key_id: int | None
    is_integration_key: bool


def capture_post_io_actor(context: CurrentCompany) -> PostIoActor:
    """Snapshot caller and company IDs before external I/O so post-I/O checks never lazy-load."""
    return PostIoActor(
        company_id=context.company.id,
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        is_integration_key=bool(context.agent_key is not None and context.agent_key.is_integration),
    )


async def lock_company_for_peppol_write(
    db: DbSession,
    *,
    actor: PostIoActor,
    required_permission: Permission,
    feature: str,
    require_non_test: bool = True,
    require_verified: bool = False,
    expected_orgnr: str | None = None,
    require_mottak_mail_read: bool = False,
) -> tuple[Company, CompanyMembership, User]:
    """Acquire canonical ``User -> Company FOR NO KEY UPDATE`` locks and re-verify live auth.

    Called after ``release_db_before_io`` / pre-I/O commits on Peppol routes
    that talk to Ademico, Norges Bank, or object storage so a caller who was
    deactivated, logged out, removed or demoted, blocked by mandatory 2FA, had
    their agent/integration key revoked, or whose company was closed or changed
    orgnr mid-I/O cannot mutate Peppol registrations, transmissions, or ledger
    vouchers.
    """
    fresh_user = await db.scalar(
        select(User)
        .where(User.id == actor.user_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
        if actor.is_integration_key:
            raise IntegrationKeyStoppedError(
                "eieren som laget integrasjonsnøkkelen er ikke lenger eier av selskapet, så "
                "nøkkelen virker ikke. En eier må lage en ny under Innstillinger for selskapet → "
                "Integrasjoner."
            )
        if actor.agent_key_id is not None:
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        raise AccountDisabledError("kontoen er deaktivert")

    fresh_session: UserSession | None = None
    if actor.agent_key_id is None and actor.session_id is not None:
        live_session = await db.scalar(
            select(UserSession)
            .where(UserSession.id == actor.session_id, UserSession.user_id == fresh_user.id)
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
        .where(Company.id == actor.company_id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")

    fresh_membership = await db.scalar(
        select(CompanyMembership)
        .where(
            CompanyMembership.id == actor.membership_id,
            CompanyMembership.company_id == fresh_company.id,
            CompanyMembership.user_id == fresh_user.id,
        )
        .execution_options(populate_existing=True)
    )
    if fresh_membership is None:
        if actor.is_integration_key:
            raise IntegrationKeyStoppedError(
                "eieren som laget integrasjonsnøkkelen er ikke lenger eier av selskapet, så "
                "nøkkelen virker ikke. En eier må lage en ny under Innstillinger for selskapet → "
                "Integrasjoner."
            )
        raise CompanyNotFoundError("finner ikke selskapet")
    if actor.is_integration_key and fresh_membership.role is not OrganizationRole.OWNER:
        raise IntegrationKeyStoppedError(
            "eieren som laget integrasjonsnøkkelen er ikke lenger eier av selskapet, så "
            "nøkkelen virker ikke. En eier må lage en ny under Innstillinger for selskapet → "
            "Integrasjoner."
        )
    require_permission(fresh_membership.role, required_permission)

    # Refresh any cached CompanySecurityPolicy before evaluating mandatory 2FA
    # so enabling 2FA mid-I/O cannot be masked by the pre-I/O identity map.
    await db.scalar(
        select(CompanySecurityPolicy)
        .where(CompanySecurityPolicy.company_id == fresh_company.id)
        .execution_options(populate_existing=True)
    )
    await assert_company_2fa_satisfied(db, fresh_company, fresh_user, session=fresh_session)

    if actor.agent_key_id is not None:
        if actor.is_integration_key:
            fresh_key = await db.scalar(
                select(AgentKey)
                .where(
                    AgentKey.id == actor.agent_key_id,
                    AgentKey.company_id == fresh_company.id,
                    AgentKey.user_id == fresh_user.id,
                    AgentKey.kind == AgentKeyKind.INTEGRATION,
                    AgentKey.revoked_at.is_(None),
                )
                .execution_options(populate_existing=True)
            )
            if fresh_key is None or (
                fresh_key.expires_at is not None and as_utc(fresh_key.expires_at) <= utc_now()
            ):
                raise IntegrationKeyStoppedError(
                    "integrasjonsnøkkelen er stoppet. En eier av selskapet må lage en ny i "
                    "Myntos under Innstillinger for selskapet → Integrasjoner og legge den inn "
                    "i serverens innstillinger."
                )
        else:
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
                    AgentKey.id == actor.agent_key_id,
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
            if require_mottak_mail_read and not fresh_key.mottak_mail_read_allowed:
                raise NotForAgentKeysError(
                    "nøkkelen har ikke tilgang til å koble e-post fra Innboks til innkommende EHF"
                )

    if require_non_test:
        require_non_test_company(fresh_company, feature=feature)
    if require_verified:
        peppol_service.require_registrable(fresh_company)
    if expected_orgnr is not None and fresh_company.orgnr != expected_orgnr:
        raise CompanyOrgnrLockedError(_ORGNR_CHANGED_DETAIL)
    return fresh_company, fresh_membership, fresh_user


def is_ademico(authorization: str | None, secret: str) -> bool:
    """Whether a request carries the Basic Auth credentials Myntos gave Ademico."""
    if not authorization or not secret:
        return False
    scheme, _, encoded = authorization.strip().partition(" ")
    encoded_clean = encoded.strip()
    if (
        scheme.lower() != "basic"
        or not encoded_clean
        or len(encoded_clean) > _MAX_BASIC_AUTH_ENCODED_LEN
    ):
        return False
    try:
        decoded = base64.b64decode(encoded_clean, validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False
    user, sep, password = decoded.partition(":")
    if not sep:
        return False
    # Both halves compared in full whatever the first says, so the time taken
    # tells a caller nothing about which half was wrong.
    user_ok = hmac.compare_digest(user.encode(), ademico.WEBHOOK_USER.encode())
    password_ok = hmac.compare_digest(password.encode(), secret.encode())
    return user_ok and password_ok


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


def require_access_point() -> None:
    if not ademico.is_configured():
        raise PeppolNotAvailableError("e-faktura er ikke satt opp i denne installasjonen av Myntos")


def refused_error(
    what: str, error: ademico.AdemicoRefusedError | ademico.ParticipantConflictError
) -> AccessPointRefusedError:
    found = "; ".join(error.problems)
    detail = f"tilgangspunktet avviste {what}" + (f": {found}" if found else "")
    return AccessPointRefusedError(detail, error.problems)


def standing_fields(standing: peppol_service.Standing) -> dict[str, bool]:
    return {
        "available": standing.available,
        "company_confirmed": standing.company_confirmed,
        "registered": standing.registered,
        "verified": standing.verified,
        "can_send": standing.can_send,
        "can_receive": standing.can_receive,
    }


def monthly_usage_response(quota: peppol_service.EhfMonthlyQuota) -> EhfMonthlyUsageResponse:
    return EhfMonthlyUsageResponse(
        used=quota.used,
        sent=quota.sent,
        received=quota.received,
        limit=quota.limit,
        remaining=quota.remaining,
        resets_at=quota.resets_at,
    )


async def ensure_remote_entity(
    context: CurrentCompany, db: DbSession, *, initial_receiving: bool = False
) -> tuple[ademico.RemoteEntity, PeppolRegistration, Company]:
    """Adopt or create the company's legal entity at Ademico without holding DB tx across HTTP."""
    company = context.company
    orgnr = require_company_orgnr(company, feature="E-faktura over Peppol (EHF)")
    address, postal_code, city = peppol_service.registered_address(company)
    company_name = company.name
    actor = capture_post_io_actor(context)

    await release_db_before_io(db)
    remote = await ademico.find_legal_entity(orgnr)
    if remote is None:
        remote = await ademico.create_legal_entity(
            orgnr=orgnr,
            name=company_name,
            address=address,
            postal_code=postal_code,
            city=city,
            receiving=initial_receiving,
        )

    # Re-verify live auth, membership, mandatory 2FA, open verified company,
    # and unchanged orgnr under canonical User -> Company lock order after I/O
    # before writing PeppolRegistration. Send registration never silently flips
    # receiving on locally: receiving is always explicit on PUT …/peppol/mottak.
    fresh_company, _, _ = await lock_company_for_peppol_write(
        db,
        actor=actor,
        required_permission=Permission.ORGANIZATION_MANAGE,
        feature="Registrering for e-faktura (EHF)",
        require_non_test=True,
        require_verified=True,
        expected_orgnr=orgnr,
    )
    registration = await peppol_service.get_registration(db, company=fresh_company)
    recorded = await peppol_service.record_registration(
        db,
        company=fresh_company,
        registration=registration,
        remote_company_id=remote.legal_entity_id,
        remote_registration_id=remote.peppol_registration_id,
        verified=True,
    )
    return remote, recorded, fresh_company


async def commit_receiving_state(
    db: DbSession,
    registration: PeppolRegistration,
    *,
    enabled: bool,
    actor: PostIoActor | None = None,
    expected_orgnr: str | None = None,
) -> PeppolRegistration:
    """Persist ``receiving_enabled`` after post-I/O re-verification; map races to 409."""
    target = registration
    if actor is not None:
        fresh_company, _, _ = await lock_company_for_peppol_write(
            db,
            actor=actor,
            required_permission=Permission.ORGANIZATION_MANAGE,
            feature="Mottak av e-faktura (EHF)",
            require_non_test=True,
            require_verified=True,
            expected_orgnr=expected_orgnr,
        )
        locked = await db.scalar(
            select(PeppolRegistration)
            .where(PeppolRegistration.company_id == fresh_company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is not None:
            target = locked
    peppol_service.set_receiving_state(target, enabled=enabled)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if enabled:
            raise ReceivingAlreadyClaimedError(
                "dette organisasjonsnummeret tar allerede imot e-faktura i et annet "
                "regnskap i Myntos. Slå av mottak der først før du slår det på her"
            ) from exc
        raise
    return target


async def execute_reserved_send(
    db: DbSession,
    *,
    company_id: int,
    reserved: peppol_service.ReservedSend,
) -> PeppolTransmission:
    """Upload a reserved EHF XML to Ademico and finalize its transmission row uninterruptibly."""
    kind = "kreditnota" if reserved.document_type is DocumentType.KREDITNOTA else "faktura"
    filename = f"{kind}-{reserved.document_number or reserved.document_id}.xml"

    try:
        sent = await ademico.send(xml=reserved.xml, filename=filename)
    except ademico.RecipientUnreachableError as error:

        async def _discard_unreachable() -> None:
            await peppol_service.discard_reserved_send(
                db, company_id=company_id, transmission_id=reserved.transmission_id
            )
            await db.commit()

        await run_uninterruptible(_discard_unreachable())
        raise RecipientNotOnPeppolError(
            "kunden kan ikke motta e-faktura (EHF), så ingenting ble sendt. "
            "Send PDF-en til kunden selv"
        ) from error
    except (ademico.AdemicoRefusedError, ademico.ParticipantConflictError) as error:
        refused_err = refused_error("fakturaen", error)

        async def _fail_refused() -> None:
            await peppol_service.fail_reserved_send(
                db,
                company_id=company_id,
                transmission_id=reserved.transmission_id,
                failure_category="access_point_refused",
                failure_message=str(refused_err),
            )
            await db.commit()

        await run_uninterruptible(_fail_refused())
        raise refused_err from error
    except ademico.SendTimedOutError as error:
        uncertain_msg = (
            "Sendingen fikk et usikkert svar fra tilgangspunktet, så vi vet ikke om fakturaen "
            "kom frem. Spør kunden om fakturaen har kommet frem før du sender på nytt."
        )

        async def _mark_timeout_uncertain() -> None:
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

        await run_uninterruptible(_mark_timeout_uncertain())
        raise SendUncertainError(uncertain_msg) from error
    except ademico.AdemicoError as error:

        async def _fail_transport() -> None:
            await peppol_service.fail_reserved_send(
                db,
                company_id=company_id,
                transmission_id=reserved.transmission_id,
                failure_category="transport",
                failure_message=UNAVAILABLE_DETAIL,
            )
            await db.commit()

        await run_uninterruptible(_fail_transport())
        raise AccessPointUnavailableError(UNAVAILABLE_DETAIL) from error
    except BaseException:
        uncertain_msg = (
            "Sendingen fikk et usikkert svar på grunn av en uventet feil under overføring. "
            "Spør kunden om fakturaen har kommet frem før du sender på nytt."
        )

        async def _mark_aborted_uncertain() -> None:
            await db.rollback()
            await peppol_service.mark_reserved_send_uncertain(
                db,
                company_id=company_id,
                transmission_id=reserved.transmission_id,
                document_id=reserved.document_id,
                failure_category="send_uncertain",
                failure_message=uncertain_msg,
            )
            await db.commit()

        await run_uninterruptible(_mark_aborted_uncertain())
        raise

    async def _commit_sent() -> PeppolTransmission:
        completed = await peppol_service.complete_reserved_send(
            db,
            company_id=company_id,
            transmission_id=reserved.transmission_id,
            remote_document_id=sent.id,
            status=TransmissionStatus(sent.delivery.status),
            failure_category=sent.delivery.failure_category,
            failure_message=sent.delivery.failure_message,
        )
        if completed.status != TransmissionStatus.FAILED:
            await ext.record_peppol_ehf_usage(db, company_id=company_id)
        await db.commit()
        return completed

    return await run_uninterruptible(_commit_sent())


def incoming_summary(
    doc: PeppolIncomingDocument,
    *,
    vat_registered: bool,
    has_orgnr: bool = False,
    supplier_by_orgnr: dict[str, int],
    supplier_invoice_by_voucher: dict[int, int] | None = None,
    attachment_count: int | None = None,
    extras: ubl_reader.IncomingDocumentExtras | None = None,
) -> IncomingInvoiceSummaryResponse:
    """Serialize one incoming EHF row into its list/summary API representation."""
    resolved_extras: ubl_reader.IncomingDocumentExtras | None
    if attachment_count is None and extras is None:
        attachments, resolved_extras = ubl_reader.extract_attachments_and_extras(doc.ehf_xml)
        resolved_attachment_count = len(attachments)
    else:
        resolved_attachment_count = (
            attachment_count
            if attachment_count is not None
            else len(ubl_reader.extract_embedded_attachments(doc.ehf_xml))
        )
        resolved_extras = (
            extras
            if extras is not None
            else (
                ubl_reader.extract_document_extras(doc.ehf_xml)
                if ("PrepaidAmount" in doc.ehf_xml or "PayableAmount" in doc.ehf_xml)
                else None
            )
        )
    prepaid_amount = (
        resolved_extras.prepaid_amount if resolved_extras is not None else Decimal("0.00")
    )
    payable_amount = (
        resolved_extras.payable_amount
        if resolved_extras is not None and resolved_extras.payable_amount is not None
        else doc.gross_amount - prepaid_amount
    )
    return IncomingInvoiceSummaryResponse(
        id=doc.id,
        document_type=doc.document_type,
        invoice_number=doc.invoice_number,
        issue_date=doc.issue_date,
        due_date=doc.due_date,
        currency=doc.currency,
        net_amount=doc.net_amount,
        vat_amount=doc.vat_amount,
        gross_amount=doc.gross_amount,
        prepaid_amount=prepaid_amount,
        payable_amount=payable_amount,
        seller_name=doc.seller_name,
        seller_orgnr=doc.seller_orgnr,
        seller_peppol_id=doc.seller_peppol_id,
        payment_reference=doc.payment_reference,
        seller_bank_account=doc.seller_bank_account,
        status=doc.status,
        voucher_id=doc.voucher_id,
        supplier_invoice_id=(
            (supplier_invoice_by_voucher or {}).get(doc.voucher_id)
            if doc.voucher_id is not None
            else None
        ),
        has_embedded_pdf=doc.has_embedded_pdf,
        attachment_count=resolved_attachment_count,
        received_at=doc.received_at,
        booked_at=doc.booked_at,
        dismissed_at=doc.dismissed_at,
        suggested_tax_code=ubl_reader.suggest_input_tax_code(
            doc.tax_subtotals_json, vat_registered=vat_registered, has_orgnr=has_orgnr
        ),
        has_mixed_vat=ubl_reader.has_multiple_tax_subtotals(doc.tax_subtotals_json),
        suggested_party_id=(supplier_by_orgnr.get(doc.seller_orgnr) if doc.seller_orgnr else None),
    )


def incoming_detail(
    doc: PeppolIncomingDocument,
    *,
    vat_registered: bool,
    has_orgnr: bool = False,
    supplier_by_orgnr: dict[str, int],
    supplier_invoice_by_voucher: dict[int, int] | None = None,
) -> IncomingInvoiceDetailResponse:
    """Serialize one incoming EHF row with lines, VAT subtotals, extras, and attachments."""
    embedded_attachments, extras = ubl_reader.extract_attachments_and_extras(doc.ehf_xml)
    summary = incoming_summary(
        doc,
        vat_registered=vat_registered,
        has_orgnr=has_orgnr,
        supplier_by_orgnr=supplier_by_orgnr,
        supplier_invoice_by_voucher=supplier_invoice_by_voucher,
        attachment_count=len(embedded_attachments),
        extras=extras,
    )
    try:
        raw_lines = json.loads(doc.lines_json)
    except ValueError:
        logger.exception("Corrupted lines_json on incoming EHF %s", doc.id)
        raw_lines = []
    try:
        raw_subtotals = json.loads(doc.tax_subtotals_json)
    except ValueError:
        logger.exception("Corrupted tax_subtotals_json on incoming EHF %s", doc.id)
        raw_subtotals = []
    lines = [
        IncomingLineResponse(
            line_id=str(item.get("line_id") or ""),
            description=str(item.get("description") or ""),
            quantity=str(item.get("quantity") or "0"),
            unit_code=str(item.get("unit_code") or "EA"),
            unit_price=str(item["unit_price"]) if item.get("unit_price") is not None else None,
            net_amount=str(item.get("net_amount") or "0.00"),
            vat_category=(
                str(item["vat_category"]) if item.get("vat_category") is not None else None
            ),
            vat_percent=str(item["vat_percent"]) if item.get("vat_percent") is not None else None,
        )
        for item in raw_lines
        if isinstance(item, dict)
    ]
    subtotals = [
        IncomingTaxSubtotalResponse(
            taxable_amount=str(item.get("taxable_amount") or "0.00"),
            tax_amount=str(item.get("tax_amount") or "0.00"),
            category=str(item["category"]) if item.get("category") is not None else None,
            percent=str(item["percent"]) if item.get("percent") is not None else None,
        )
        for item in raw_subtotals
        if isinstance(item, dict)
    ]
    allowances_charges = [
        IncomingAllowanceChargeResponse(
            is_charge=ac.is_charge,
            amount=format(ac.amount, "f"),
            reason=ac.reason,
            vat_category=ac.vat_category,
            vat_percent=format(ac.vat_percent, "f") if ac.vat_percent is not None else None,
        )
        for ac in extras.allowances_charges
    ]
    attachments = [
        IncomingAttachmentResponse(
            index=att.index,
            doc_id=att.doc_id,
            filename=att.filename,
            content_type=att.mime_type,
            size_bytes=att.size_bytes,
            description=att.description,
            is_invoice_pdf=att.is_invoice_pdf,
        )
        for att in embedded_attachments
    ]
    return IncomingInvoiceDetailResponse(
        **summary.model_dump(),
        buyer_reference=doc.buyer_reference,
        order_reference=doc.order_reference,
        note=doc.note,
        ehf_sha256=doc.ehf_sha256,
        credited_invoice_number=extras.credited_invoice_number,
        delivery_date=extras.delivery_date,
        allowances_charges=allowances_charges,
        attachments=attachments,
        lines=lines,
        tax_subtotals=subtotals,
    )
