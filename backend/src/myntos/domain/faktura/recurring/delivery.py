"""Pre-issue delivery channel planning for automated recurring invoices.

Split out of :mod:`myntos.domain.faktura.recurring.runner` so channel
precondition checks (Peppol/ELMA lookup, monthly EHF fair-use quota, and EEA
document email address validation) stay cleanly isolated from draft creation
and post-commit delivery execution.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core import doc_mail
from myntos.core.config import get_settings
from myntos.core.mail_guard import non_deliverable_reason
from myntos.db.session import run_uninterruptible
from myntos.domain.faktura.errors import InvalidRecurringInvoiceError
from myntos.domain.faktura.models import RecurringDeliveryChannel, RecurringInvoice
from myntos.domain.ledger.models import Company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import PeppolError
from myntos.domain.peppol.models import TransmissionStatus
from myntos.integrations import ademico, peppol_smp

logger = logging.getLogger(__name__)


def effective_recipient_email(template: RecurringInvoice) -> str | None:
    """Resolve the recipient email for a recurring template, falling back to ``party.email``."""
    direct = (template.recipient_email or "").strip()
    if direct:
        return direct
    party = template.__dict__.get("party")
    party_email = (getattr(party, "email", None) or "").strip() if party is not None else ""
    return party_email or None


def _validate_planned_email_addresses(company: Company, template: RecurringInvoice) -> None:
    """Validate recipient, BCC, and reply-to addresses before consuming an invoice number."""
    recipient = effective_recipient_email(template)
    if not recipient:
        return
    check_deliverability = get_settings().environment == "production"
    try:
        clean_to = doc_mail._validate_email_address(recipient)
    except Exception as err:
        raise InvalidRecurringInvoiceError(str(err)) from err
    if check_deliverability:
        to_problem = non_deliverable_reason(clean_to)
        if to_problem is not None:
            raise InvalidRecurringInvoiceError(
                f"mottakerens e-postadresse kan ikke sendes til ({to_problem})"
            )
    effective_bcc = (
        (template.bcc_email or "").strip()
        or (getattr(company, "invoice_bcc_email", None) or "").strip()
        or None
    )
    if effective_bcc:
        try:
            clean_bcc = doc_mail._validate_email_address(
                effective_bcc, field_label="blindkopi-adressen"
            )
        except Exception as err:
            raise InvalidRecurringInvoiceError(str(err)) from err
        if check_deliverability:
            bcc_problem = non_deliverable_reason(clean_bcc)
            if bcc_problem is not None:
                raise InvalidRecurringInvoiceError(
                    f"blindkopi-adressen kan ikke sendes til ({bcc_problem})"
                )
    raw_reply_to = (getattr(company, "email", None) or "").strip()
    if raw_reply_to:
        try:
            doc_mail._validate_email_address(raw_reply_to, field_label="svaradressen")
        except Exception as err:
            raise InvalidRecurringInvoiceError(str(err)) from err


async def plan_delivery_channels(
    db: AsyncSession,
    *,
    company: Company,
    template: RecurringInvoice,
    prefetched_can_receive_ehf: bool | None = None,
    prefetched_smp_error: peppol_smp.SmpLookupError | None = None,
) -> tuple[bool, bool, bool]:
    """Validate delivery preconditions BEFORE issuing so failed preconditions never spend a number.

    Returns ``(send_ehf, send_email, peppol_setup_required)``.

    When Peppol/ELMA lookup fails transiently for a business customer (whether
    channel is ``ehf``, ``ehf_og_epost``, or ``auto``), refuses to silently
    downgrade to PDF email so mandatory B2B e-invoices wait and retry instead.
    """
    channel = template.delivery_channel
    is_test = bool(getattr(company, "is_test", False))
    peppol_configured = ademico.is_configured() and not is_test
    registration = (
        await peppol_service.get_registration(db, company=company)
        if company.has_orgnr and not is_test
        else None
    )
    company_peppol_verified = bool(registration is not None and registration.is_verified)
    peppol_setup_required = bool(
        not is_test and company.has_orgnr and peppol_configured and not company_peppol_verified
    )

    if is_test or channel == RecurringDeliveryChannel.INGEN.value:
        return False, False, peppol_setup_required

    buyer_orgnr = template.party.orgnr
    buyer_can_receive_ehf = False
    if peppol_configured and company_peppol_verified and buyer_orgnr:
        try:
            if prefetched_smp_error is not None:
                raise prefetched_smp_error
            if prefetched_can_receive_ehf is not None:
                buyer_can_receive_ehf = prefetched_can_receive_ehf
            else:
                raise peppol_smp.SmpLookupError(
                    "Peppol SMP lookup was not prefetched outside DB locks"
                )
        except peppol_smp.SmpLookupError as error:
            if channel in {
                RecurringDeliveryChannel.EHF.value,
                RecurringDeliveryChannel.EHF_OG_EPOST.value,
            } or (channel == RecurringDeliveryChannel.AUTO.value and template.buyer_is_business):
                raise InvalidRecurringInvoiceError(
                    "kunne ikke slå opp kundens EHF-mottak i Peppol akkurat nå; utsetter "
                    "kjøringen for nytt forsøk i stedet for å sende PDF"
                ) from error
            buyer_can_receive_ehf = False

    recipient_email = effective_recipient_email(template)
    eea_mail_ready = doc_mail.is_eea_doc_mail_configured() and bool(recipient_email)

    if channel == RecurringDeliveryChannel.EHF.value:
        if not peppol_configured:
            logger.warning(
                "Recurring EHF blocked for company_id=%s template_id=%s: Peppol AP not configured",
                company.id,
                template.id,
            )
            raise InvalidRecurringInvoiceError(
                "EHF-sending er midlertidig utilgjengelig. Prøv igjen senere eller last ned PDF."
            )
        if not company_peppol_verified:
            raise InvalidRecurringInvoiceError(
                "selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending"
            )
        if not buyer_orgnr or not buyer_can_receive_ehf:
            raise InvalidRecurringInvoiceError("kunden kan ikke motta EHF over Peppol")
        await peppol_service.require_ehf_monthly_quota(db, company_id=company.id)
        return True, False, peppol_setup_required

    if channel == RecurringDeliveryChannel.EPOST.value:
        if not recipient_email:
            raise InvalidRecurringInvoiceError("mottakerens e-postadresse mangler på malen")
        if not doc_mail.is_eea_doc_mail_configured():
            logger.warning(
                "Recurring email blocked for company_id=%s template_id=%s: "
                "EEA_DOC_MAIL_* not configured",
                company.id,
                template.id,
            )
            raise InvalidRecurringInvoiceError(
                "E-postutsending av dokumenter er midlertidig utilgjengelig. "
                "Prøv igjen senere eller last ned PDF."
            )
        _validate_planned_email_addresses(company, template)
        return False, True, peppol_setup_required

    if channel == RecurringDeliveryChannel.EHF_OG_EPOST.value:
        if not peppol_configured or not company_peppol_verified:
            raise InvalidRecurringInvoiceError(
                "selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending"
            )
        if not buyer_orgnr or not buyer_can_receive_ehf:
            raise InvalidRecurringInvoiceError("kunden kan ikke motta EHF over Peppol")
        if not recipient_email:
            raise InvalidRecurringInvoiceError("mottakerens e-postadresse mangler på malen")
        if not doc_mail.is_eea_doc_mail_configured():
            logger.warning(
                "Recurring EHF+email blocked for company_id=%s template_id=%s: "
                "EEA_DOC_MAIL_* not configured",
                company.id,
                template.id,
            )
            raise InvalidRecurringInvoiceError(
                "E-postutsending av dokumenter er midlertidig utilgjengelig. "
                "Prøv igjen senere eller last ned PDF."
            )
        _validate_planned_email_addresses(company, template)
        await peppol_service.require_ehf_monthly_quota(db, company_id=company.id)
        return True, True, peppol_setup_required

    # Default: AUTO (prefer EHF over Peppol, fall back to EEA email PDF when
    # Peppol lookup definitively returned False or buyer has no orgnr).
    if buyer_can_receive_ehf:
        await peppol_service.require_ehf_monthly_quota(db, company_id=company.id)
        return True, False, peppol_setup_required
    if eea_mail_ready:
        _validate_planned_email_addresses(company, template)
        return False, True, peppol_setup_required
    if buyer_orgnr and peppol_configured and not company_peppol_verified:
        raise InvalidRecurringInvoiceError(
            "selskapet må aktivere e-faktura (EHF) før automatisk utsending"
        )
    if not recipient_email:
        raise InvalidRecurringInvoiceError(
            "kunden kan ikke motta EHF og malen mangler e-postadresse for automatisk utsending"
        )
    logger.warning(
        "Recurring AUTO delivery blocked for company_id=%s template_id=%s: "
        "EEA_DOC_MAIL_* not configured and buyer cannot receive EHF",
        company.id,
        template.id,
    )
    raise InvalidRecurringInvoiceError(
        "E-postutsending av dokumenter er midlertidig utilgjengelig og kunden kan ikke motta EHF."
    )


async def dispatch_recurring_ehf(
    db: AsyncSession,
    *,
    company: Company,
    template_id: int,
    document_id: int,
    run_id: int,
    trigger_value: str,
    commit_before_delivery: bool,
) -> tuple[bool, bool, str | None]:
    """Reserve, commit, and send an issued recurring invoice over Peppol EHF.

    Reserves the unique live ``PeppolTransmission`` row and commits BEFORE
    calling :func:`ademico.send` (when ``commit_before_delivery`` is True) so
    no database connection or row lock is held during the 90-second upload.

    Returns ``(delivered, ehf_uncertain, error_message)``.
    """
    company_id = company.id
    reserved: peppol_service.ReservedSend | None = None
    reserve_committed = False
    send_started = False
    try:
        reserved = await peppol_service.reserve_send(db, company=company, document_pk=document_id)
        if commit_before_delivery:

            async def _commit_reserve() -> None:
                nonlocal reserve_committed
                await db.commit()
                reserve_committed = True

            await run_uninterruptible(_commit_reserve())
        filename = f"faktura-{reserved.document_number or reserved.document_id}.xml"
        send_started = True
        sent = await ademico.send(xml=reserved.xml, filename=filename)
    except ademico.SendTimedOutError as error:
        uncertain_msg = (
            "EHF-sendingen fikk tidsavbrudd eller usikkert svar (usikker levering): "
            "tilgangspunktet svarte ikke sikkert, så vi vet ikke om fakturaen gikk. "
            "Spør kunden om de har fått den før eventuell ny utsending"
        )
        if reserved is not None:
            cat = "send_timeout" if type(error) is ademico.SendTimedOutError else "send_uncertain"

            async def _mark_timeout_uncertain() -> None:
                await peppol_service.mark_reserved_send_uncertain(
                    db,
                    company_id=company.id,
                    transmission_id=reserved.transmission_id,
                    document_id=document_id,
                    failure_category=cat,
                    failure_message=uncertain_msg,
                )
                await ext.record_peppol_ehf_usage(db, company_id=company.id)
                if commit_before_delivery:
                    await db.commit()

            await run_uninterruptible(_mark_timeout_uncertain())
        logger.error(
            "Recurring invoice EHF send uncertain: company_id=%s template_id=%s "
            "doc_id=%s run_id=%s trigger=%s (%s)",
            company.id,
            template_id,
            document_id,
            run_id,
            trigger_value,
            type(error).__name__,
        )
        return False, True, uncertain_msg
    except ademico.RecipientUnreachableError as error:
        if reserved is not None:

            async def _discard_unreachable() -> None:
                await peppol_service.discard_reserved_send(
                    db, company_id=company.id, transmission_id=reserved.transmission_id
                )
                if commit_before_delivery:
                    await db.commit()

            await run_uninterruptible(_discard_unreachable())
        logger.error(
            "Recurring invoice EHF recipient unreachable: company_id=%s template_id=%s "
            "doc_id=%s run_id=%s trigger=%s",
            company.id,
            template_id,
            document_id,
            run_id,
            trigger_value,
        )
        return False, False, f"EHF feilet: {error}"
    except (PeppolError, ademico.AdemicoError) as error:
        err_msg = str(error)
        if reserved is not None:

            async def _fail_transport() -> None:
                await peppol_service.fail_reserved_send(
                    db,
                    company_id=company.id,
                    transmission_id=reserved.transmission_id,
                    failure_category="transport",
                    failure_message=err_msg,
                )
                if commit_before_delivery:
                    await db.commit()

            await run_uninterruptible(_fail_transport())
        logger.error(
            "Recurring invoice EHF send failed: company_id=%s template_id=%s doc_id=%s "
            "run_id=%s trigger=%s (%s)",
            company.id,
            template_id,
            document_id,
            run_id,
            trigger_value,
            type(error).__name__,
        )
        return False, False, f"EHF feilet: {error}"
    except Exception:
        logger.exception(
            "Unexpected error sending recurring invoice EHF: company_id=%s template_id=%s "
            "doc_id=%s run_id=%s trigger=%s",
            company.id,
            template_id,
            document_id,
            run_id,
            trigger_value,
        )
        if reserved is not None and send_started:
            uncertain_msg = (
                "EHF-sendingen fikk en uventet feil under overføring (usikker levering). "
                "Spør kunden om fakturaen har kommet frem før eventuell ny utsending"
            )

            async def _mark_unexpected_uncertain() -> None:
                if commit_before_delivery and not db.in_nested_transaction():
                    await db.rollback()
                    await db.refresh(company)
                    await db.refresh(company, attribute_names=["bank_accounts"])
                await peppol_service.mark_reserved_send_uncertain(
                    db,
                    company_id=company_id,
                    transmission_id=reserved.transmission_id,
                    document_id=document_id,
                    failure_category="send_uncertain",
                    failure_message=uncertain_msg,
                )
                if commit_before_delivery:
                    await db.commit()

            await run_uninterruptible(_mark_unexpected_uncertain())
            return False, True, uncertain_msg
        if reserved is not None and (reserve_committed or not commit_before_delivery):

            async def _fail_unexpected() -> None:
                if commit_before_delivery and not db.in_nested_transaction():
                    await db.rollback()
                    await db.refresh(company)
                    await db.refresh(company, attribute_names=["bank_accounts"])
                await peppol_service.fail_reserved_send(
                    db,
                    company_id=company_id,
                    transmission_id=reserved.transmission_id,
                    failure_category="transport",
                    failure_message="EHF feilet av en uventet årsak",
                )
                if commit_before_delivery:
                    await db.commit()

            await run_uninterruptible(_fail_unexpected())
        elif commit_before_delivery and not db.in_nested_transaction():
            # Clear any aborted transaction from a failed reserve_send / commit so
            # Phase 2 email delivery and run finalization do not hit PendingRollbackError,
            # and refresh company so post-rollback callers never hit MissingGreenlet.
            async def _rollback_and_refresh() -> None:
                await db.rollback()
                await db.refresh(company)
                await db.refresh(company, attribute_names=["bank_accounts"])

            await run_uninterruptible(_rollback_and_refresh())
        return False, False, "EHF feilet av en uventet årsak"
    except BaseException:
        if reserved is not None and send_started:
            uncertain_msg = (
                "EHF-sendingen fikk et usikkert svar på grunn av en uventet feil under "
                "overføring (usikker levering). Spør kunden om fakturaen har kommet frem "
                "før eventuell ny utsending"
            )

            async def _mark_aborted_uncertain() -> None:
                if commit_before_delivery and not db.in_nested_transaction():
                    await db.rollback()
                await peppol_service.mark_reserved_send_uncertain(
                    db,
                    company_id=company_id,
                    transmission_id=reserved.transmission_id,
                    document_id=document_id,
                    failure_category="send_uncertain",
                    failure_message=uncertain_msg,
                )
                if commit_before_delivery:
                    await db.commit()

            await run_uninterruptible(_mark_aborted_uncertain())
        elif reserved is not None and reserve_committed:

            async def _discard_before_send() -> None:
                if not db.in_nested_transaction():
                    await db.rollback()
                await peppol_service.discard_reserved_send(
                    db, company_id=company_id, transmission_id=reserved.transmission_id
                )
                await db.commit()

            await run_uninterruptible(_discard_before_send())
        raise

    async def _commit_sent() -> tuple[TransmissionStatus, str | None]:
        transmission = await peppol_service.complete_reserved_send(
            db,
            company_id=company.id,
            transmission_id=reserved.transmission_id,
            remote_document_id=sent.id,
            status=TransmissionStatus(sent.delivery.status),
            failure_category=sent.delivery.failure_category,
            failure_message=sent.delivery.failure_message,
        )
        final_status = transmission.status
        final_failure_message = transmission.failure_message
        if final_status != TransmissionStatus.FAILED:
            await ext.record_peppol_ehf_usage(db, company_id=company.id)
        if commit_before_delivery:
            await db.commit()
        return final_status, final_failure_message

    final_status, final_failure_message = await run_uninterruptible(_commit_sent())
    if final_status == TransmissionStatus.FAILED:
        logger.error(
            "Recurring invoice EHF completed with FAILED status: company_id=%s template_id=%s "
            "doc_id=%s run_id=%s trigger=%s",
            company.id,
            template_id,
            document_id,
            run_id,
            trigger_value,
        )
        detail = (final_failure_message or "").strip()
        return False, False, f"EHF feilet: {detail}" if detail else "EHF feilet"
    return True, False, None
