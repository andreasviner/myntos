"""Human-readable PDF for a received EHF invoice or credit note.

Many Norwegian suppliers embed a PDF inside the EHF XML
(``cac:AdditionalDocumentReference``); when present, Myntos returns and
archives that PDF directly. When the supplier sent UBL XML alone, this module
renders a clean A4 summary in base-14 Helvetica using the same dependency-free
WinAnsi PDF builder as :mod:`myntos.domain.faktura.pdf`, so every booked
incoming EHF has a readable document in the append-only bilag archive.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from myntos.core.formatting import format_decimal as _fmt_dec
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _Page,
    truncate,
    wrap,
)
from myntos.domain.peppol.models import IncomingDocumentType, PeppolIncomingDocument
from myntos.domain.peppol.ubl_reader import (
    extract_attachments_and_extras,
    extract_visual_invoice_pdf,
)

logger = logging.getLogger(__name__)
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9æøåÆØÅ._-]+")


def _dato(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value is not None else "-"


def _amount(value: Decimal | str | None, currency: str = "") -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            return "-"
        try:
            num = Decimal(cleaned)
        except InvalidOperation:
            return value[:64]
    else:
        num = value
    if not num.is_finite():
        return "-"
    try:
        quantized = num.quantize(Decimal("0.01"))
    except InvalidOperation:
        return "-"
    formatted = f"{quantized:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} {currency}".strip()


def _safe_fmt_dec(value: object, *, default: str = "") -> str:
    """Format a numeric string/Decimal safely, falling back on corrupted or non-finite values."""
    if value is None or value == "" or isinstance(value, bool):
        return default
    if isinstance(value, Decimal):
        num = value
    elif isinstance(value, int):
        num = Decimal(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            return default
        try:
            num = Decimal(cleaned)
        except InvalidOperation:
            return default
    else:
        return default
    if not num.is_finite() or (num != 0 and (num.adjusted() > 12 or num.adjusted() < -15)):
        return default
    return _fmt_dec(num)


def filename_for(document: PeppolIncomingDocument) -> str:
    """Safe filename for downloading or archiving the PDF of ``document``."""
    kind = (
        "ehf-kreditnota"
        if document.document_type is IncomingDocumentType.KREDITNOTA
        else "ehf-faktura"
    )
    cleaned = _SAFE_FILENAME.sub("-", document.invoice_number.strip()).strip("-")[:60]
    return f"{kind}-{cleaned or document.id}.pdf"


def render_summary(document: PeppolIncomingDocument) -> bytes:
    """Render a readable A4 PDF summary of a received EHF document."""
    right_edge = PAGE_WIDTH - MARGIN
    title = (
        "Innkommende kreditnota (EHF)"
        if document.document_type is IncomingDocumentType.KREDITNOTA
        else "Innkommende faktura (EHF)"
    )

    try:
        lines = json.loads(document.lines_json)
    except ValueError:
        logger.exception("Corrupted lines_json when rendering EHF PDF %s", document.id)
        lines = []
    if not isinstance(lines, list):
        lines = []

    try:
        subtotals = json.loads(document.tax_subtotals_json)
    except ValueError:
        logger.exception("Corrupted tax_subtotals_json when rendering EHF PDF %s", document.id)
        subtotals = []
    if not isinstance(subtotals, list):
        subtotals = []

    embedded_attachments, extras = extract_attachments_and_extras(document.ehf_xml)
    supporting_filenames = [att.filename for att in embedded_attachments if not att.is_invoice_pdf]

    pages: list[_Page] = []

    def new_page(page_no: int) -> tuple[_Page, float]:
        page = _Page()
        pages.append(page)
        y = PAGE_HEIGHT - MARGIN
        page.text(MARGIN, y, title, size=15, bold=True)
        page.right(right_edge, y + 2, f"Side {page_no}", size=8)
        y -= 18
        page.text(MARGIN, y, truncate(document.seller_name, 11, 340), size=11, bold=True)
        page.right(right_edge, y, f"Nr. {truncate(document.invoice_number, 10, 160)}", size=10)
        y -= 14
        if document.seller_orgnr:
            page.text(MARGIN, y, f"Org.nr. {document.seller_orgnr}", size=9)
        elif document.seller_peppol_id:
            page.text(MARGIN, y, f"Peppol: {document.seller_peppol_id}", size=9)
        page.right(right_edge, y, f"Dato: {_dato(document.issue_date)}", size=9)
        y -= 12
        if document.due_date is not None:
            page.right(right_edge, y, f"Forfall: {_dato(document.due_date)}", size=9)
        if document.seller_bank_account:
            page.text(MARGIN, y, f"Kontonr.: {document.seller_bank_account}", size=9)
        y -= 12
        if document.payment_reference:
            page.text(MARGIN, y, f"KID: {document.payment_reference}", size=9)
        if document.buyer_reference:
            page.right(
                right_edge,
                y,
                f"Ref.: {truncate(document.buyer_reference, 9, 200)}",
                size=9,
            )
        if extras.credited_invoice_number or extras.delivery_date is not None:
            y -= 12
            if extras.credited_invoice_number:
                page.text(
                    MARGIN,
                    y,
                    f"Krediterer faktura nr. {truncate(extras.credited_invoice_number, 9, 240)}",
                    size=9,
                )
            if extras.delivery_date is not None:
                page.right(
                    right_edge,
                    y,
                    f"Leveringsdato: {_dato(extras.delivery_date)}",
                    size=9,
                )
        y -= 14
        page.line(MARGIN, y, right_edge, width=0.75, grey=0.5)
        y -= 16
        # Table header
        page.text(MARGIN, y, "Beskrivelse", size=8.5, bold=True)
        page.right(MARGIN + 320, y, "Antall", size=8.5, bold=True)
        page.right(MARGIN + 380, y, "Mva", size=8.5, bold=True)
        page.right(right_edge, y, f"Beløp ({document.currency})", size=8.5, bold=True)
        y -= 6
        page.line(MARGIN, y, right_edge, width=0.5, grey=0.75)
        return page, y - 14

    page, y = new_page(1)
    for item in lines:
        if not isinstance(item, dict):
            continue
        if y < MARGIN + 120:
            page, y = new_page(len(pages) + 1)
        desc = truncate(str(item.get("description") or ""), 9, 255)
        raw_unit = str(item.get("unit_code") or "")
        raw_qty = item.get("quantity")
        qty_str = _safe_fmt_dec(raw_qty)
        qty = f"{qty_str} {unit_label(raw_unit, lang='nb', compact=True)}".strip()
        raw_vat = item.get("vat_percent")
        vat_str = _safe_fmt_dec(raw_vat)
        vat = f"{vat_str} %" if vat_str else "-"
        net = _amount(item.get("net_amount"))
        page.text(MARGIN, y, desc, size=9)
        page.right(MARGIN + 320, y, truncate(qty, 8.5, 65), size=8.5)
        page.right(MARGIN + 380, y, vat, size=8.5)
        page.right(right_edge, y, net, size=9)
        y -= 14

    for ac in extras.allowances_charges:
        if y < MARGIN + 120:
            page, y = new_page(len(pages) + 1)
        prefix = "Tillegg" if ac.is_charge else "Rabatt"
        label = f"{prefix}: {ac.reason}" if ac.reason else prefix
        vat = f"{_fmt_dec(ac.vat_percent)} %" if ac.vat_percent is not None else "-"
        signed = ac.amount if ac.is_charge else -ac.amount
        page.text(MARGIN, y, truncate(label, 9, 255), size=9)
        page.right(MARGIN + 380, y, vat, size=8.5)
        page.right(right_edge, y, _amount(signed), size=9)
        y -= 14

    if y < MARGIN + 115:
        page, y = new_page(len(pages) + 1)

    y -= 6
    page.line(MARGIN, y, right_edge, width=0.75, grey=0.5)
    y -= 16

    for sub in subtotals:
        if not isinstance(sub, dict):
            continue
        raw_pct = sub.get("percent")
        pct_str = _safe_fmt_dec(raw_pct)
        rate = f"{pct_str} %" if pct_str else "0 %"
        cat = str(sub.get("category") or "")
        label = f"Mva-grunnlag ({rate}" + (f", {cat})" if cat else ")")
        page.text(MARGIN, y, label, size=8.5)
        page.right(MARGIN + 390, y, _amount(sub.get("taxable_amount")), size=8.5)
        page.right(right_edge, y, _amount(sub.get("tax_amount")), size=8.5)
        y -= 12

    y -= 4
    page.text(MARGIN + 280, y, "Sum eks. mva", size=9)
    page.right(right_edge, y, _amount(document.net_amount, document.currency), size=9)
    y -= 13
    page.text(MARGIN + 280, y, "Merverdiavgift", size=9)
    page.right(right_edge, y, _amount(document.vat_amount, document.currency), size=9)
    if extras.prepaid_amount != Decimal("0.00"):
        y -= 13
        page.text(MARGIN + 280, y, "Sum inkl. mva", size=9, bold=True)
        page.right(
            right_edge, y, _amount(document.gross_amount, document.currency), size=9, bold=True
        )
        y -= 13
        page.text(MARGIN + 280, y, "Forhåndsbetalt", size=9)
        page.right(right_edge, y, _amount(-extras.prepaid_amount, document.currency), size=9)
        payable = (
            extras.payable_amount
            if extras.payable_amount is not None
            else document.gross_amount - extras.prepaid_amount
        )
        y -= 15
        page.text(MARGIN + 280, y, "Å betale", size=10.5, bold=True)
        page.right(right_edge, y, _amount(payable, document.currency), size=10.5, bold=True)
    else:
        y -= 15
        page.text(MARGIN + 280, y, "Å betale", size=10.5, bold=True)
        page.right(
            right_edge, y, _amount(document.gross_amount, document.currency), size=10.5, bold=True
        )
    y -= 18

    if document.note:
        for line in wrap(document.note, 8, right_edge - MARGIN)[:4]:
            if y < MARGIN + 24:
                break
            page.text(MARGIN, y, line, size=8)
            y -= 10

    if supporting_filenames:
        att_text = f"Vedlegg: {', '.join(supporting_filenames)}"
        for line in wrap(att_text, 8, right_edge - MARGIN)[:3]:
            if y < MARGIN + 18:
                break
            page.text(MARGIN, y, line, size=8)
            y -= 10

    page.text(
        MARGIN,
        MARGIN,
        f"Mottatt over Peppol (SHA-256: {document.ehf_sha256[:16]}…)",
        size=7.5,
    )
    return _build_pdf(pages)


def pdf_for(document: PeppolIncomingDocument) -> tuple[bytes, str]:
    """Return ``(pdf_bytes, filename)``: the visual invoice PDF or a rendered summary.

    Supporting receipt or timesheet PDFs (``is_invoice_pdf=False``) are never
    substituted for the invoice itself; they are archived separately alongside
    the rendered summary when booking.
    """
    embedded = extract_visual_invoice_pdf(document.ehf_xml)
    if embedded is not None:
        return embedded
    return render_summary(document), filename_for(document)
