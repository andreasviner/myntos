"""Shared response builders and helper utilities for invoicing (faktura) routes."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable, Sequence
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo

from myntos.api.deps import DbSession
from myntos.api.v1.peppol import transmission_response
from myntos.core.clock import as_utc, utc_now
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import is_english
from myntos.domain.faktura import compliance, kid
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PDF_STYLE,
    PdfStyle,
    RecurringInvoice,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.service import CreditSummary
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import PeppolTransmission
from myntos.integrations import ademico

from .schemas import (
    CreditNoteRefundResponse,
    FakturaResponse,
    InvoiceAttachmentSummaryResponse,
    InvoicePaymentResponse,
    InvoiceSeriesResponse,
    LinePayload,
    LineResponse,
    RecurringInvoiceResponse,
    TaxSubtotalResponse,
    ViolationResponse,
)

logger = logging.getLogger("myntos.api.v1.faktura")

_OSLO = ZoneInfo("Europe/Oslo")


def _oslo_today() -> date:
    """Today in Norway, used for overdue invoice checks and default exchange-rate date."""
    return utc_now().astimezone(_OSLO).date()


def _call_oslo_today() -> date:
    """Dispatch through ``myntos.api.v1.faktura._oslo_today`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.faktura")
    fn: Callable[[], date] = getattr(mod, "_oslo_today", _oslo_today)
    return fn()


def _violation_response(v: compliance.Violation) -> ViolationResponse:
    msg = localize_text(v.message)
    if is_english() and v.field == "sent":
        msg = msg.replace("e-post", "email").replace("delingslenke", "share link")
    return ViolationResponse(rule=v.rule, field=v.field, message=msg, severity=v.severity)


def _line_response(line: SalesDocumentLine) -> LineResponse:
    return LineResponse(
        line_no=line.line_no,
        description=line.description,
        quantity=line.quantity,
        unit_code=line.unit_code,
        unit_price=line.unit_price,
        discount_percent=line.discount_rate * 100,
        tax_code=line.tax_code,
        tax_rate_percent=line.tax_rate * 100,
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
        title=template.title,
        interval=template.interval,
        next_issue_date=template.next_issue_date,
        end_date=template.end_date,
        payment_terms_days=template.payment_terms_days,
        language=template.language,
        delivery_place=template.delivery_place,
        buyer_reference=template.buyer_reference,
        order_reference=template.order_reference,
        note=template.note,
        document_discount_percent=template.document_discount_rate * 100,
        document_discount_amount=template.document_discount_amount,
        lines=[
            LinePayload(
                description=item.description,
                quantity=item.quantity,
                unit_price=item.unit_price,
                tax_code=item.tax_code,
                unit_code=item.unit_code,
                discount_percent=item.discount_rate * 100,
                income_account_number=item.income_account_number,
            )
            for item in parsed
        ],
        active=template.active,
        last_generated_at=(
            None if template.last_generated_at is None else as_utc(template.last_generated_at)
        ),
        created_at=as_utc(template.created_at),
        updated_at=as_utc(template.updated_at),
    )


async def _peppol_setup_required(db: DbSession, company: Company) -> bool:
    """Whether this company still needs to activate EHF before issuing a business invoice.

    False when this deployment has no Peppol access point configured, or when
    the seller is a private individual without a 9-digit orgnr (who cannot
    register on Peppol and is outside lov 19. juni 2026 nr. 39).
    """
    if not company.has_orgnr or not ademico.is_configured():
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
            today=today or document.issue_date or utc_now().date(),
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
        exchange_rate=document.exchange_rate,
        exchange_rate_date=document.exchange_rate_date,
        buyer_reference=document.buyer_reference,
        order_reference=document.order_reference,
        sales_order_reference=document.sales_order_reference,
        project_reference=document.project_reference,
        payment_reference=document.payment_reference,
        payment_reference_auto=document.payment_reference_auto,
        note=document.note,
        reverse_charge=document.reverse_charge,
        document_discount_percent=document.document_discount_rate * 100,
        document_discount_amount=document.document_discount_amount,
        language=document.language or DEFAULT_LANGUAGE,
        pdf_style=PdfStyle(getattr(document, "pdf_style", None) or DEFAULT_PDF_STYLE),
        lines=[_line_response(line) for line in document.lines],
        subtotals=[
            TaxSubtotalResponse(
                category=subtotal.category.value,
                rate_percent=subtotal.percent,
                reason=localize_text(subtotal.reason) if subtotal.reason else None,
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
    summaries = await faktura_service.credit_summaries(db, [document.id])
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
    return _faktura_response(
        document,
        credit_summary=summary,
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        attachments=attachments,
    )
