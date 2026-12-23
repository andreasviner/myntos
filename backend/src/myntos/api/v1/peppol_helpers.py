"""Response serialization helpers for incoming Peppol / EHF documents."""

from __future__ import annotations

import json
import logging
from decimal import Decimal

from myntos.api.v1.peppol_schemas import (
    IncomingAllowanceChargeResponse,
    IncomingAttachmentResponse,
    IncomingInvoiceDetailResponse,
    IncomingInvoiceSummaryResponse,
    IncomingLineResponse,
    IncomingTaxSubtotalResponse,
)
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import PeppolIncomingDocument

logger = logging.getLogger(__name__)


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
    embedded_attachments = ubl_reader.extract_embedded_attachments(doc.ehf_xml)
    extras = ubl_reader.extract_document_extras(doc.ehf_xml)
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
