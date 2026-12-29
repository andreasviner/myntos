"""Shared response builders and helper utilities for invoicing (faktura) routes."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Callable, Sequence
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select

from myntos.api.deps import CurrentCaller, CurrentCompany, DbSession
from myntos.api.psd2_gate import parse_int_path_param
from myntos.api.v1.peppol import transmission_response
from myntos.core.clock import as_utc, utc_now
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import is_english
from myntos.core.mail import Mailer
from myntos.domain.bilag import context as bilag_context
from myntos.domain.faktura import compliance, kid
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import (
    InvalidRecurringInvoiceError,
    RecurringInvoiceNotFoundError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PDF_STYLE,
    PdfStyle,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.recurring.placeholders import parse_skipped_periods_from_text
from myntos.domain.faktura.service import CreditSummary
from myntos.domain.faktura.service._common import _MAX_PG_INT32
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.faktura.vat import clean_decimal, percent
from myntos.domain.identity.errors import EmailVerificationRequiredError
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus, User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import PeppolTransmission
from myntos.integrations import ademico

from .recurring_schemas import (
    RecurringDeliveryPreviewResponse,
    RecurringInvoiceResponse,
    RecurringPreviewRequest,
    RecurringPreviewResponse,
    RecurringRunResponse,
    RecurringUpcomingRunResponse,
)
from .schemas import (
    CreditNoteRefundResponse,
    FakturaResponse,
    InvoiceAttachmentSummaryResponse,
    InvoicePaymentResponse,
    InvoiceSeriesResponse,
    LinePayload,
    LineResponse,
    TaxSubtotalResponse,
    ViolationResponse,
    discount_percent_to_rate,
)

logger = logging.getLogger("myntos.api.v1.faktura")

_OSLO = ZoneInfo("Europe/Oslo")


_EMAIL_CAPABLE_DELIVERY_CHANNELS: frozenset[str] = frozenset(
    {
        RecurringDeliveryChannel.AUTO.value,
        RecurringDeliveryChannel.EPOST.value,
        RecurringDeliveryChannel.EHF_OG_EPOST.value,
    }
)
_EMAIL_VERIFICATION_REQUIRED_MSG = (
    "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du sender "
    "dokumenter på e-post"
)
_AGENT_AUTO_SEND_GUARD_MSG = (
    "en API-nøkkel kan ikke aktivere eller endre en fast faktura med automatisk utsending "
    "uten godkjenning; bruk PUT …/faste-fakturaer/{recurring_id}/automatisering i stedet"
)
_AGENT_PENDING_SEND_GUARD_MSG = (
    "en API-nøkkel kan ikke endre den faste fakturaen mens en godkjenning for automatisk "
    "utsending eller kjøring venter på /godkjenning/"
)


async def _pending_send_approval_template_ids(db: DbSession, *, company_id: int) -> frozenset[int]:
    """Return recurring template IDs with a pending or running ``key_send`` approval.

    Parses path segments via :func:`parse_int_path_param` so non-canonical integer
    segments (``042``, ``+42``) cannot bypass TOCTOU checks.
    """
    paths = await db.scalars(
        select(AgentApproval.path).where(
            AgentApproval.company_id == company_id,
            or_(
                AgentApproval.status == AgentApprovalStatus.RUNNING,
                and_(
                    AgentApproval.status == AgentApprovalStatus.PENDING,
                    AgentApproval.expires_at > utc_now(),
                ),
            ),
        )
    )
    pending_ids: set[int] = set()
    for raw_path in paths:
        parts = [p for p in raw_path.strip("/").split("/") if p]
        if len(parts) >= 2 and parts[0] == "api" and parts[1] == "v1":
            parts = parts[2:]
        if (
            len(parts) == 5
            and parts[0] == "companies"
            and parse_int_path_param(parts[1]) == company_id
            and parts[2] == "faste-fakturaer"
            and parts[4] in {"automatisering", "kjor"}
        ):
            tid = parse_int_path_param(parts[3])
            if tid is not None:
                pending_ids.add(tid)
    return frozenset(pending_ids)


async def _guard_agent_recurring_mutation(
    db: DbSession,
    *,
    context: CurrentCompany,
    caller: CurrentCaller,
    recurring_id: int,
    pausing_only: bool = False,
    enabling_auto_send: bool = False,
) -> None:
    """Block agent keys from altering, deleting, or advancing approved auto_send schedules."""
    if caller.key is None:
        return
    # Lock the template row so a concurrent PUT .../automatisering approval
    # replay cannot race with this mutation and switch automation_mode mid-flight.
    existing = await recurring_service.get_recurring(
        db, company=context.company, recurring_id=recurring_id, for_update=True
    )
    mutating_auto_send = (
        existing.automation_mode == RecurringAutomationMode.AUTO_SEND.value and not pausing_only
    )
    if enabling_auto_send or mutating_auto_send:
        raise InvalidRecurringInvoiceError(_AGENT_AUTO_SEND_GUARD_MSG)
    if not pausing_only:
        pending_ids = await _pending_send_approval_template_ids(db, company_id=context.company.id)
        if recurring_id in pending_ids:
            raise InvalidRecurringInvoiceError(_AGENT_PENDING_SEND_GUARD_MSG)


def _preview_spec_from_request(
    payload: RecurringPreviewRequest,
) -> recurring_service.RecurringPreviewSpec:
    return recurring_service.RecurringPreviewSpec(
        party_id=payload.party_id,
        title=payload.title,
        interval=payload.interval,
        next_issue_date=payload.next_issue_date,
        lines=tuple(line.to_input() for line in payload.lines),
        end_date=payload.end_date,
        payment_terms_days=payload.payment_terms_days,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        bank_account_id=payload.bank_account_id,
        payment_reference_auto=payload.payment_reference_auto,
        buyer_is_business=payload.buyer_is_business,
        reverse_charge=payload.reverse_charge,
        delivery_place=payload.delivery_place,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        project_reference=payload.project_reference,
        note=payload.note,
        document_discount_rate=discount_percent_to_rate(
            payload.document_discount_percent, is_document=True
        ),
        document_discount_amount=payload.document_discount_amount,
        automation_mode=payload.automation_mode.value,
        delivery_channel=payload.delivery_channel.value,
        recipient_email=payload.recipient_email,
        bcc_email=payload.bcc_email,
        email_subject=payload.email_subject,
        email_message=payload.email_message,
        include_share_link=payload.include_share_link,
    )


def _require_valid_recurring_id(recurring_id: int) -> None:
    """Reject out-of-range int32 recurring IDs as 404 before querying PostgreSQL ``INT4``."""
    if recurring_id < 1 or recurring_id > _MAX_PG_INT32:
        raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")


def _require_valid_optional_project_id(project_id: int | None) -> None:
    """Reject out-of-range int32 project IDs as 404 before querying PostgreSQL ``INT4``."""
    if project_id is not None and (project_id < 1 or project_id > _MAX_PG_INT32):
        from myntos.domain.timer.errors import ProjectNotFoundError

        raise ProjectNotFoundError("finner ikke prosjektet")


def _require_verified_email_for_recurring_send(
    *,
    company: Company,
    user: User,
    post: Mailer,
    automation_mode: str,
    delivery_channel: str,
) -> None:
    """Require a verified account email before enabling or executing email-capable auto_send.

    Mirrors ``POST /utsendelse/epost/send``, ``PUT /utsendelse/purreplan``, and
    ``POST /utsendelse/purreplan/kjor`` so an unverified account cannot use
    recurring invoice automation to bypass email verification. Test companies
    are skipped so they still answer 409 ``test_company_forbidden``.
    """
    if getattr(company, "is_test", False):
        return
    if (
        automation_mode == RecurringAutomationMode.AUTO_SEND.value
        and delivery_channel in _EMAIL_CAPABLE_DELIVERY_CHANNELS
        and post.configured
        and user.email_verified_at is None
    ):
        raise EmailVerificationRequiredError(_EMAIL_VERIFICATION_REQUIRED_MSG)


def _oslo_today() -> date:
    """Today in Norway, used for overdue invoice checks and default exchange-rate date."""
    return utc_now().astimezone(_OSLO).date()


def _call_oslo_today() -> date:
    """Dispatch through ``myntos.api.v1.faktura._oslo_today`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.faktura")
    fn: Callable[[], date] = getattr(mod, "_oslo_today", _oslo_today)
    return fn()


_SENTENCE_SPLIT_RE = re.compile(r"(?<=\.) (?=[A-ZÆØÅ])")


def _localize_reason(reason: str | None) -> str | None:
    if not reason:
        return None
    if not is_english():
        return reason
    direct = localize_text(reason)
    if direct != reason:
        return direct
    # Combined multi-sentence exemption reasons (e.g. tax_code "0" + "6" under
    # EN 16931 category "E") localize sentence-by-sentence without splitting on
    # lowercase abbreviations such as "jf. lovens kapittel 3.".
    parts = _SENTENCE_SPLIT_RE.split(reason)
    if len(parts) > 1:
        translated = [localize_text(part) for part in parts]
        if any(t != p for t, p in zip(translated, parts, strict=True)):
            return " ".join(translated)
    return direct


def _violation_response(v: compliance.Violation) -> ViolationResponse:
    msg = localize_text(v.message)
    if is_english() and v.field == "sent":
        msg = msg.replace("e-post", "email").replace("delingslenke", "share link")
    return ViolationResponse(rule=v.rule, field=v.field, message=msg, severity=v.severity)


def _line_response(line: SalesDocumentLine) -> LineResponse:
    return LineResponse(
        line_no=line.line_no,
        description=line.description,
        quantity=clean_decimal(line.quantity),
        unit_code=line.unit_code,
        unit_price=clean_decimal(line.unit_price),
        discount_percent=percent(line.discount_rate),
        tax_code=line.tax_code,
        tax_rate_percent=percent(line.tax_rate),
        income_account_number=line.income_account_number,
        net_amount=line.net_amount,
        vat_amount=line.vat_amount,
    )


def _recurring_response(template: RecurringInvoice) -> RecurringInvoiceResponse:
    parsed = recurring_service.parse_lines(template.lines_json)
    return RecurringInvoiceResponse(
        id=template.id,
        party_id=template.party_id,
        party_name=template.party.name,
        party_orgnr=template.party.orgnr,
        title=template.title,
        interval=template.interval,
        next_issue_date=template.next_issue_date,
        anchor_day=template.anchor_day,
        end_date=template.end_date,
        payment_terms_days=template.payment_terms_days,
        language=template.language,
        pdf_style=None if template.pdf_style is None else PdfStyle(template.pdf_style),
        currency_code=template.currency_code or "NOK",
        bank_account_id=template.bank_account_id,
        payment_reference_auto=template.payment_reference_auto,
        buyer_is_business=bool(template.buyer_is_business),
        reverse_charge=bool(template.reverse_charge),
        delivery_place=template.delivery_place,
        buyer_reference=template.buyer_reference,
        order_reference=template.order_reference,
        project_reference=template.project_reference,
        project_id=template.project_id,
        project_code=template.project.code if template.project is not None else None,
        project_name=template.project.name if template.project is not None else None,
        dimension_value_ids=template.get_dimension_value_ids(),
        note=template.note,
        document_discount_percent=percent(template.document_discount_rate),
        document_discount_amount=template.document_discount_amount,
        lines=[
            LinePayload(
                description=item.description,
                quantity=clean_decimal(item.quantity),
                unit_price=clean_decimal(item.unit_price),
                tax_code=item.tax_code,
                unit_code=item.unit_code,
                discount_percent=percent(item.discount_rate),
                income_account_number=item.income_account_number,
            )
            for item in parsed
        ],
        automation_mode=RecurringAutomationMode(
            template.automation_mode or RecurringAutomationMode.MANUELL.value
        ),
        delivery_channel=RecurringDeliveryChannel(
            template.delivery_channel or RecurringDeliveryChannel.AUTO.value
        ),
        recipient_email=template.recipient_email,
        bcc_email=template.bcc_email,
        email_subject=template.email_subject,
        email_message=template.email_message,
        include_share_link=bool(template.include_share_link),
        active=template.active,
        last_generated_at=(
            None if template.last_generated_at is None else as_utc(template.last_generated_at)
        ),
        last_sent_at=None if template.last_sent_at is None else as_utc(template.last_sent_at),
        last_run_status=(
            None
            if template.last_run_status is None
            else RecurringRunStatus(template.last_run_status)
        ),
        last_run_error=template.last_run_error,
        last_document_id=template.last_document_id,
        failure_count=template.failure_count or 0,
        created_at=as_utc(template.created_at),
        updated_at=as_utc(template.updated_at),
    )


def _recurring_run_response(run: RecurringInvoiceRun) -> RecurringRunResponse:
    doc = run.sales_document
    return RecurringRunResponse(
        id=run.id,
        recurring_invoice_id=run.recurring_invoice_id,
        sales_document_id=run.sales_document_id,
        document_number=None if doc is None else doc.document_number,
        scheduled_for=run.scheduled_for,
        trigger=RecurringRunTrigger(run.trigger),
        status=RecurringRunStatus(run.status),
        delivery_summary=run.delivery_summary,
        error_message=run.error_message,
        skipped_periods=parse_skipped_periods_from_text(run.error_message, run.delivery_summary),
        executed_at=as_utc(run.executed_at),
    )


def _recurring_preview_response(
    preview: recurring_service.RecurringPreviewResult,
) -> RecurringPreviewResponse:
    doc = preview.document
    computed = preview.computed
    delivery = preview.delivery
    return RecurringPreviewResponse(
        buyer_name=doc.buyer_name,
        buyer_orgnr=doc.buyer_orgnr,
        buyer_address_line=doc.buyer_address_line,
        buyer_postal_code=doc.buyer_postal_code,
        buyer_city=doc.buyer_city,
        buyer_country=doc.buyer_country,
        buyer_is_business=doc.buyer_is_business,
        seller_bank_account=doc.seller_bank_account,
        preview_document_number=preview.preview_document_number,
        preview_payment_reference=preview.preview_payment_reference,
        issue_date=doc.issue_date or preview.upcoming[0].issue_date,
        delivery_date=doc.delivery_date or doc.issue_date or preview.upcoming[0].issue_date,
        due_date=doc.due_date or preview.upcoming[0].due_date,
        currency_code=doc.currency_code,
        language=doc.language or DEFAULT_LANGUAGE,
        pdf_style=PdfStyle(doc.pdf_style or DEFAULT_PDF_STYLE),
        buyer_reference=doc.buyer_reference,
        order_reference=doc.order_reference,
        project_reference=doc.project_reference,
        note=doc.note,
        lines=[_line_response(line) for line in doc.lines],
        subtotals=[
            TaxSubtotalResponse(
                category=subtotal.category.value,
                rate_percent=subtotal.percent,
                reason=_localize_reason(subtotal.reason),
                taxable_amount=subtotal.taxable_amount,
                tax_amount=subtotal.tax_amount,
            )
            for subtotal in computed.subtotals
        ],
        line_total=computed.line_total,
        allowance_total=computed.allowance_total,
        net_total=computed.tax_exclusive,
        vat_total=computed.tax_total,
        gross_total=computed.payable,
        markings=compliance.describe_markings(doc),
        violations=[_violation_response(v) for v in preview.violations],
        delivery=RecurringDeliveryPreviewResponse(
            automation_mode=RecurringAutomationMode(delivery.automation_mode),
            delivery_channel=RecurringDeliveryChannel(delivery.delivery_channel),
            peppol_configured=delivery.peppol_configured,
            company_peppol_verified=delivery.company_peppol_verified,
            buyer_can_receive_ehf=delivery.buyer_can_receive_ehf,
            eea_email_configured=delivery.eea_email_configured,
            will_send_ehf=delivery.will_send_ehf,
            will_send_email=delivery.will_send_email,
            from_email=delivery.from_email,
            reply_to=delivery.reply_to,
            recipient_email=delivery.recipient_email,
            bcc_email=delivery.bcc_email,
            email_subject=delivery.email_subject,
            email_text_body=delivery.email_text_body,
            email_html_body=delivery.email_html_body,
            pdf_filename=delivery.pdf_filename,
            include_share_link=delivery.include_share_link,
            summary=delivery.summary,
            blockers=list(delivery.blockers),
            warnings=list(delivery.warnings),
        ),
        upcoming=[
            RecurringUpcomingRunResponse(
                issue_date=item.issue_date,
                due_date=item.due_date,
                period_label=item.period_label,
                is_final=item.is_final,
            )
            for item in preview.upcoming
        ],
        can_auto_send=preview.can_auto_send,
    )


async def _peppol_setup_required(db: DbSession, company: Company) -> bool:
    """Whether this company still needs to activate EHF before issuing a business invoice.

    False when this deployment has no Peppol access point configured, or when
    the seller is a private individual without a 9-digit orgnr (who cannot
    register on Peppol and is outside lov 19. juni 2026 nr. 39).
    """
    if getattr(company, "is_test", False) or not company.has_orgnr or not ademico.is_configured():
        return False
    registration = await peppol_service.get_registration(db, company=company)
    return registration is None or not registration.is_verified


def _faktura_response(
    document: SalesDocument,
    *,
    credited_by: int | None = None,
    credit_summary: CreditSummary | None = None,
    sending: PeppolTransmission | None = None,
    settlement: faktura_payments.Settlement | None = None,
    refund_settlement: faktura_payments.RefundSettlement | None = None,
    attachments: Sequence[InvoiceExtraAttachment] = (),
    today: date | None = None,
    peppol_setup_required: bool = False,
    violations_override: Sequence[compliance.Violation] | None = None,
    seller_bank_account_ocr_enabled: bool | None = None,
    seller_bank_account_kid_config: kid.KidConfig | None = None,
    internal_note: str | None = None,
) -> FakturaResponse:
    computed = totals(document)
    nok = nok_restatement(document, computed)
    owing = settlement is not None and settlement.state in {
        faktura_payments.PaymentState.UBETALT,
        faktura_payments.PaymentState.DELVIS_BETALT,
    }
    if document.is_issued:
        violations: Sequence[compliance.Violation] = []
    elif violations_override is not None:
        violations = violations_override
    else:
        violations = compliance.check(
            document,
            today=today or document.issue_date or _call_oslo_today(),
            peppol_setup_required=peppol_setup_required,
            attachments=attachments,
            seller_bank_account_ocr_enabled=seller_bank_account_ocr_enabled,
            seller_bank_account_kid_config=seller_bank_account_kid_config,
        )
    credit_ids = list(credit_summary.document_ids) if credit_summary is not None else []
    latest_credit = credit_ids[-1] if credit_ids else credited_by
    credited_amount = credit_summary.credited_amount if credit_summary is not None else ZERO
    remaining_creditable = (
        max(ZERO, computed.payable - credited_amount)
        if document.is_issued and not document.is_credit_note
        else None
    )
    nok_sub_by_key = (
        {(sub.category, sub.rate): sub for sub in nok.subtotals} if nok is not None else {}
    )
    return FakturaResponse(
        id=document.id,
        document_type=document.document_type,
        status=document.status,
        document_number=document.document_number,
        party_id=document.party_id,
        buyer_name=document.buyer_name,
        buyer_orgnr=document.buyer_orgnr,
        buyer_address_line=document.buyer_address_line,
        buyer_postal_code=document.buyer_postal_code,
        buyer_city=document.buyer_city,
        buyer_country=document.buyer_country,
        buyer_is_business=document.buyer_is_business,
        seller_name=document.seller_name,
        seller_orgnr=document.seller_orgnr,
        seller_vat_registered=document.seller_vat_registered,
        seller_in_foretaksregisteret=document.seller_in_foretaksregisteret,
        seller_bank_account=document.seller_bank_account,
        seller_iban=document.seller_iban,
        seller_bic=document.seller_bic,
        bank_account_id=document.bank_account_id,
        issue_date=document.issue_date,
        delivery_date=document.delivery_date,
        delivery_place=document.delivery_place,
        due_date=document.due_date,
        currency_code=document.currency_code,
        exchange_rate=(
            None if document.exchange_rate is None else clean_decimal(document.exchange_rate)
        ),
        exchange_rate_date=document.exchange_rate_date,
        buyer_reference=document.buyer_reference,
        order_reference=document.order_reference,
        sales_order_reference=document.sales_order_reference,
        project_reference=document.project_reference,
        project_id=document.project_id,
        project_code=document.project.code if document.project is not None else None,
        project_name=document.project.name if document.project is not None else None,
        dimension_value_ids=document.get_dimension_value_ids(),
        payment_reference=document.payment_reference,
        payment_reference_auto=document.payment_reference_auto,
        note=document.note,
        internal_note=internal_note,
        reverse_charge=document.reverse_charge,
        document_discount_percent=percent(document.document_discount_rate),
        document_discount_amount=document.document_discount_amount,
        language=document.language or DEFAULT_LANGUAGE,
        pdf_style=PdfStyle(getattr(document, "pdf_style", None) or DEFAULT_PDF_STYLE),
        lines=[_line_response(line) for line in document.lines],
        subtotals=[
            TaxSubtotalResponse(
                category=subtotal.category.value,
                rate_percent=subtotal.percent,
                reason=_localize_reason(subtotal.reason),
                taxable_amount=subtotal.taxable_amount,
                tax_amount=subtotal.tax_amount,
                taxable_amount_nok=(
                    nok_sub_by_key[(subtotal.category, subtotal.rate)].taxable_amount_nok
                    if (subtotal.category, subtotal.rate) in nok_sub_by_key
                    else None
                ),
                tax_amount_nok=(
                    nok_sub_by_key[(subtotal.category, subtotal.rate)].tax_amount_nok
                    if (subtotal.category, subtotal.rate) in nok_sub_by_key
                    else None
                ),
            )
            for subtotal in computed.subtotals
        ],
        line_total=computed.line_total,
        allowance_total=computed.allowance_total,
        net_total=computed.tax_exclusive,
        vat_total=computed.tax_total,
        gross_total=computed.payable,
        net_total_nok=None if nok is None else nok.tax_exclusive_nok,
        vat_total_nok=None if nok is None else nok.tax_total_nok,
        gross_total_nok=None if nok is None else nok.payable_nok,
        markings=compliance.describe_markings(document),
        violations=[_violation_response(v) for v in violations],
        voucher_id=document.transaction_pk,
        credits_document_id=document.credits_document_pk,
        credited_by_document_id=latest_credit,
        credited_by_document_ids=credit_ids,
        credited_amount=credited_amount,
        remaining_creditable=remaining_creditable,
        has_ehf=document.has_ehf,
        attachments=[
            InvoiceAttachmentSummaryResponse(
                id=att.id,
                filename=att.filename,
                content_type=att.content_type,
                size_bytes=att.size_bytes,
                description=att.description,
                ehf_compatible=portal_service.is_ehf_compatible_type(att.content_type),
                included_in_ehf=att.included_in_ehf,
                created_at=as_utc(att.created_at),
            )
            for att in attachments
        ],
        ehf_sending=None if sending is None else transmission_response(sending),
        payment_state=None if settlement is None else settlement.state,
        paid_amount=None if settlement is None else settlement.paid,
        outstanding=None if settlement is None else settlement.outstanding,
        paid_nok=None if settlement is None else settlement.paid_nok,
        outstanding_nok=None if settlement is None else settlement.outstanding_nok,
        overpayment_amount=ZERO if settlement is None else settlement.overpayment_total,
        overdue=(
            owing
            and document.due_date is not None
            and document.due_date < (today or _call_oslo_today())
        ),
        payments=[]
        if settlement is None
        else [
            InvoicePaymentResponse(
                voucher_id=payment.voucher_id,
                voucher_no=payment.voucher_no,
                paid_on=payment.paid_on,
                amount=payment.amount,
                payment_account=payment.payment_account,
                paid_nok=payment.paid_nok,
                settled_nok=payment.settled_nok,
                fx_gain_loss=payment.fx_gain_loss,
                overpayment_amount=payment.overpayment_amount,
            )
            for payment in settlement.payments
        ],
        refunded_amount=None if refund_settlement is None else refund_settlement.refunded,
        remaining_refundable=(
            None if refund_settlement is None else refund_settlement.remaining_refundable
        ),
        refunded_nok=None if refund_settlement is None else refund_settlement.refunded_nok,
        remaining_refundable_nok=(
            None if refund_settlement is None else refund_settlement.remaining_refundable_nok
        ),
        refunds=[]
        if refund_settlement is None
        else [
            CreditNoteRefundResponse(
                voucher_id=refund.voucher_id,
                voucher_no=refund.voucher_no,
                refunded_on=refund.refunded_on,
                amount=refund.amount,
                payment_account=refund.payment_account,
                paid_nok=refund.paid_nok,
                settled_nok=refund.settled_nok,
                fx_gain_loss=refund.fx_gain_loss,
            )
            for refund in refund_settlement.refunds
        ],
    )


def _number_series_response(
    status_obj: faktura_service.NumberSeriesStatus,
    *,
    issue_date: date,
    kid_config: kid.KidConfig | None = None,
) -> InvoiceSeriesResponse:
    sep: Literal["-", ""] = "" if status_obj.year_separator == "" else "-"
    return InvoiceSeriesResponse(
        number_format=status_obj.number_format,
        prefix=status_obj.prefix,
        can_change_prefix=status_obj.can_change_prefix,
        sequence_digits=status_obj.sequence_digits,
        year_digits=status_obj.year_digits,
        year_separator=sep,
        sequential_digits=status_obj.sequential_digits,
        current_year=status_obj.current_year,
        next_number=status_obj.next_number,
        next_document_number=status_obj.next_document_number,
        next_payment_reference=kid.preview_for_next(
            status_obj.next_document_number,
            issue_date=issue_date,
            config=kid_config,
            prefix=status_obj.prefix,
        ),
        minimum_next_number=status_obj.minimum_next_number,
        highest_issued_number=status_obj.highest_issued_number,
        sequential_next_number=status_obj.sequential_next_number,
        sequential_minimum_next_number=status_obj.sequential_minimum_next_number,
        sequential_highest_issued=status_obj.sequential_highest_issued,
        year_next_number=status_obj.year_next_number,
        year_minimum_next_number=status_obj.year_minimum_next_number,
        year_highest_issued=status_obj.year_highest_issued,
        issued_count=status_obj.issued_count,
    )


async def _settled_faktura_response(
    db: DbSession,
    *,
    company: Company,
    document: SalesDocument,
) -> FakturaResponse:
    """Build a complete ``FakturaResponse`` after mutating an issued invoice's payments."""
    summaries = await faktura_service.credit_summaries(db, [document.id], company_id=company.id)
    summary = summaries.get(document.id)
    sent = await peppol_service.latest_transmissions(
        db, company=company, document_pks=[document.id]
    )
    settled = await faktura_payments.settlements(
        db,
        company=company,
        documents=[document],
        credited_amounts={document.id: summary.credited_amount} if summary is not None else None,
        credited_nok_amounts=(
            {document.id: summary.credited_amount_nok} if summary is not None else None
        ),
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=company, document_pk=document.id
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, company.id, [document.id]
    )
    return _faktura_response(
        document,
        credit_summary=summary,
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        attachments=attachments,
        internal_note=internal_notes.get(document.id),
    )


async def _draft_faktura_response(
    db: DbSession,
    *,
    company: Company,
    document: SalesDocument,
    peppol_setup_required: bool,
) -> FakturaResponse:
    """Build a ``FakturaResponse`` for a newly generated draft including book-state violations."""
    violations = await faktura_service.check_with_books(
        db,
        company=company,
        document=document,
        today=_call_oslo_today(),
        peppol_setup_required=peppol_setup_required,
    )
    return _faktura_response(
        document,
        peppol_setup_required=peppol_setup_required,
        violations_override=violations,
    )
