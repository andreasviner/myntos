"""Pure-Python A4 PDF generator for Pakkseddel / Følgeseddel (packing slip).

Reuses the base-14 Helvetica WinAnsi builder from :mod:`myntos.domain.faktura.pdf`
so Myntos keeps zero external PDF dependencies. Supports generating a packing slip
from either a :class:`~myntos.domain.faktura.models.SalesDocument` or a
:class:`~myntos.domain.tilbud.models.Quote`, in Norwegian Bokmål (``nb``) or
English (``en``), omitting prices by default (with optional price columns) and
including a receiver signature block on the final page.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.core.formatting import format_document_date, format_orgnr
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.models import DEFAULT_LANGUAGE, SalesDocument, SalesDocumentLine
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _kroner,
    _Page,
    _quantity,
    masthead,
    right_column_left,
    truncate,
    wrap,
)
from myntos.domain.faktura.totals import totals
from myntos.domain.ledger.country import country_name
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import is_test_document_number
from myntos.domain.tilbud.models import Quote

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage

_LABELS: dict[str, dict[str, str]] = {
    "nb": {
        "title": "PAKKSEDDEL",
        "subtitle": "Følgeseddel for varelevering",
        "invoice_ref": "Fakturanr.",
        "quote_ref": "Tilbuds-/ordrenr.",
        "order_ref": "Ordrenummer",
        "buyer_ref": "Deres referanse",
        "issue_date": "Dato",
        "delivery_date": "Leveringsdato",
        "delivery_place": "Leveringssted",
        "deliver_to": "Leveres til",
        "page": "Side",
        "page_sep": "av",
        "draft": "utkast",
        "col_pos": "Pos",
        "col_desc": "Vare / beskrivelse",
        "col_qty": "Antall",
        "col_unit": "Enhet",
        "col_check": "Kontroll",
        "col_price": "Pris",
        "col_amount": "Beløp eks. mva",
        "doc_discount": "Rabatt",
        "sum_net": "Sum eks. mva",
        "total_lines": "Antall varelinjer",
        "total_units": "Totalt antall kolli/enheter",
        "note_heading": "Leveringsmerknad",
        "sig_heading": "Kvittering for mottatt leveranse",
        "sig_statement": "Varene er kontrollert og mottatt i god stand.",
        "sig_date": "Dato og sted:",
        "sig_sign": "Signatur mottaker:",
        "sig_name": "Navn (blokkbokstaver):",
    },
    "en": {
        "title": "PACKING SLIP",
        "subtitle": "Delivery note",
        "invoice_ref": "Invoice no.",
        "quote_ref": "Quote / order no.",
        "order_ref": "Order number",
        "buyer_ref": "Your reference",
        "issue_date": "Date",
        "delivery_date": "Delivery date",
        "delivery_place": "Delivery place",
        "deliver_to": "Deliver to",
        "page": "Page",
        "page_sep": "of",
        "draft": "draft",
        "col_pos": "Pos",
        "col_desc": "Item / description",
        "col_qty": "Qty",
        "col_unit": "Unit",
        "col_check": "Checked",
        "col_price": "Unit price",
        "col_amount": "Net amount",
        "doc_discount": "Discount",
        "sum_net": "Total excl. VAT",
        "total_lines": "Total line items",
        "total_units": "Total quantity",
        "note_heading": "Delivery note",
        "sig_heading": "Delivery confirmation",
        "sig_statement": "Goods inspected and received in good order.",
        "sig_date": "Date and place:",
        "sig_sign": "Receiver signature:",
        "sig_name": "Printed name:",
    },
}


@dataclass(frozen=True)
class _PackingLine:
    line_no: int
    description: str
    quantity: Decimal
    unit_label: str
    unit_price: Decimal
    net_amount: Decimal


@dataclass(frozen=True)
class _PackingData:
    language: str
    currency_code: str
    seller_name: str
    seller_orgnr: str | None
    seller_address_line: str | None
    seller_postal_code: str | None
    seller_city: str | None
    seller_vat_registered: bool
    buyer_name: str
    buyer_orgnr: str | None
    buyer_address_line: str | None
    buyer_postal_code: str | None
    buyer_city: str | None
    buyer_country: str
    ref_label_key: str
    reference_number: str
    issue_date: date | None
    delivery_date: date | None
    delivery_place: str | None
    buyer_reference: str | None
    order_reference: str | None
    note: str | None
    lines: tuple[_PackingLine, ...]
    allowance_total: Decimal = ZERO
    net_total: Decimal = ZERO


def _resolved_language(raw: str | None) -> str:
    cleaned = (raw or DEFAULT_LANGUAGE).strip().lower()
    return cleaned if cleaned in _LABELS else DEFAULT_LANGUAGE


def _data_from_invoice(document: SalesDocument) -> _PackingData:
    lang = _resolved_language(getattr(document, "language", None))
    labels = _LABELS[lang]
    computed = totals(document)
    return _PackingData(
        language=lang,
        currency_code=(getattr(document, "currency_code", None) or "NOK").upper(),
        seller_name=document.seller_name,
        seller_orgnr=document.seller_orgnr,
        seller_address_line=document.seller_address_line,
        seller_postal_code=document.seller_postal_code,
        seller_city=document.seller_city,
        seller_vat_registered=document.seller_vat_registered,
        buyer_name=document.buyer_name,
        buyer_orgnr=document.buyer_orgnr,
        buyer_address_line=document.buyer_address_line,
        buyer_postal_code=document.buyer_postal_code,
        buyer_city=document.buyer_city,
        buyer_country=(getattr(document, "buyer_country", None) or "NO").strip().upper() or "NO",
        ref_label_key="invoice_ref",
        reference_number=document.document_number or labels["draft"],
        issue_date=document.issue_date,
        delivery_date=document.delivery_date,
        delivery_place=document.delivery_place,
        buyer_reference=document.buyer_reference,
        # The buyer's PO when there is one, else our quote or order number:
        # either is what the goods are checked against on arrival.
        order_reference=document.order_reference or document.sales_order_reference,
        note=document.note,
        lines=tuple(
            _PackingLine(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit_label=unit_label(line.unit_code, lang=lang, compact=True),
                unit_price=line.unit_price,
                net_amount=line.net_amount,
            )
            for line in document.lines
        ),
        allowance_total=computed.allowance_total,
        net_total=computed.tax_exclusive,
    )


def _data_from_quote(quote: Quote, company: Company) -> _PackingData:
    lang = _resolved_language(getattr(quote, "language", None))
    proxy_doc = SalesDocument(
        reverse_charge=False,
        document_discount_rate=quote.document_discount_rate,
        document_discount_amount=quote.document_discount_amount,
    )
    proxy_lines = [
        SalesDocumentLine(
            tax_code=line.tax_code,
            tax_rate=line.tax_rate,
            net_amount=line.net_amount,
        )
        for line in quote.lines
    ]
    computed = totals(proxy_doc, proxy_lines)
    return _PackingData(
        language=lang,
        currency_code="NOK",
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        seller_address_line=company.address_line,
        seller_postal_code=company.postal_code,
        seller_city=company.city,
        seller_vat_registered=company.vat_registered,
        buyer_name=quote.buyer_name,
        buyer_orgnr=quote.buyer_orgnr,
        buyer_address_line=quote.buyer_address_line,
        buyer_postal_code=quote.buyer_postal_code,
        buyer_city=quote.buyer_city,
        buyer_country=(getattr(quote, "buyer_country", None) or "NO").strip().upper() or "NO",
        ref_label_key="quote_ref",
        reference_number=quote.quote_number,
        issue_date=quote.issue_date,
        delivery_date=quote.delivery_date,
        delivery_place=None,
        buyer_reference=quote.buyer_reference,
        order_reference=quote.quote_number,
        note=quote.intro_text,
        lines=tuple(
            _PackingLine(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit_label=line.unit,
                unit_price=line.unit_price,
                net_amount=line.net_amount,
            )
            for line in quote.lines
        ),
        allowance_total=computed.allowance_total,
        net_total=computed.tax_exclusive,
    )


def _header(
    page: _Page,
    data: _PackingData,
    *,
    page_no: int,
    page_count: int,
    logo: LogoImage | None = None,
) -> float:
    labels = _LABELS[data.language]
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    page.right(right, top - 4, labels["title"], size=15, bold=True)
    page.right(right, top - 18, labels["subtitle"], size=8.5)

    meta: list[tuple[str, str, bool]] = [
        (labels[data.ref_label_key], data.reference_number, True),
    ]
    if data.delivery_date is not None:
        meta.append(
            (labels["delivery_date"], format_document_date(data.delivery_date, data.language), True)
        )
    if data.issue_date is not None:
        meta.append(
            (labels["issue_date"], format_document_date(data.issue_date, data.language), False)
        )
    if data.order_reference and data.order_reference != data.reference_number:
        meta.append((labels["order_ref"], data.order_reference, False))
    if page_count > 1:
        meta.append((labels["page"], f"{page_no} {labels['page_sep']} {page_count}", False))

    # The seller's name beside a logo stops short of the subtitle under the
    # title and of the meta labels, whichever reaches further left; a
    # two-line name comes down as far as the first meta row.
    y: float = masthead(
        page,
        data.seller_name,
        logo=logo,
        size=14,
        clear_of=min(
            right_column_left(
                title=labels["title"],
                title_size=15,
                label_right=right,
                labels=(labels["subtitle"],),
            ),
            right_column_left(
                title=labels["title"],
                title_size=15,
                label_right=right - 95,
                labels=(m[0] for m in meta),
            ),
        ),
    )
    for value in (
        data.seller_address_line,
        " ".join(filter(None, (data.seller_postal_code, data.seller_city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    if data.seller_orgnr:
        suffix = " MVA" if data.seller_vat_registered else ""
        page.text(MARGIN, y, f"Org.nr. {format_orgnr(data.seller_orgnr)}{suffix}", size=8.5)
        y -= 11

    meta_y: float = top - 34
    for label, value, is_bold in meta:
        page.right(right - 95, meta_y, label, size=8.5)
        page.right(right, meta_y, value, size=8.5, bold=is_bold)
        meta_y -= 12

    y = min(y, meta_y) - 14
    page.text(MARGIN, y, labels["deliver_to"], size=7.5)
    y -= 13
    buyer_y = y
    page.text(MARGIN, y, data.buyer_name, size=10.5, bold=True)
    y -= 13
    buyer_country_line = (
        country_name(data.buyer_country, language=data.language)
        if data.buyer_country and data.buyer_country != "NO"
        else None
    )
    for value in (
        data.buyer_address_line,
        " ".join(filter(None, (data.buyer_postal_code, data.buyer_city))),
        buyer_country_line,
        f"Org.nr. {format_orgnr(data.buyer_orgnr)}" if data.buyer_orgnr else None,
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    details: list[tuple[str, str]] = []
    if data.delivery_place:
        details.append((labels["delivery_place"], data.delivery_place))
    if data.buyer_reference:
        details.append((labels["buyer_ref"], data.buyer_reference))
    detail_y = buyer_y
    for label, value in details:
        wrapped = wrap(value, 8.5, 135)
        if not wrapped:
            continue
        page.text(right - 205, detail_y, label, size=7.5)
        for idx, text_line in enumerate(wrapped):
            if idx:
                detail_y -= 10.5
            page.right(right, detail_y, text_line, size=8.5)
        detail_y -= 13

    return min(y, detail_y) - 16


def _table_head(page: _Page, data: _PackingData, y: float, *, include_prices: bool) -> float:
    labels = _LABELS[data.language]
    right = PAGE_WIDTH - MARGIN
    page.text(MARGIN, y, labels["col_pos"], size=7.5, bold=True)
    page.text(MARGIN + 28, y, labels["col_desc"], size=7.5, bold=True)
    if include_prices:
        page.right(345.0, y, labels["col_qty"], size=7.5, bold=True)
        page.text(355.0, y, labels["col_unit"], size=7.5, bold=True)
        page.right(455.0, y, labels["col_price"], size=7.5, bold=True)
        page.right(right, y, labels["col_amount"], size=7.5, bold=True)
    else:
        page.right(415.0, y, labels["col_qty"], size=7.5, bold=True)
        page.text(428.0, y, labels["col_unit"], size=7.5, bold=True)
        page.right(right, y, labels["col_check"], size=7.5, bold=True)
    page.line(MARGIN, y - 5, right)
    return y - 17


def _note_lines(data: _PackingData) -> list[str]:
    if not data.note or not data.note.strip():
        return []
    return wrap(data.note.strip(), 8.5, PAGE_WIDTH - 2 * MARGIN)[:6]


def _foot_height(data: _PackingData, *, include_prices: bool) -> float:
    notes = _note_lines(data)
    note_height = (20 + 11 * len(notes)) if notes else 0
    price_height = (35 if data.allowance_total > ZERO else 22) if include_prices else 0
    return 155 + note_height + price_height


def _foot(page: _Page, data: _PackingData, y: float, *, include_prices: bool) -> None:
    labels = _LABELS[data.language]
    right = PAGE_WIDTH - MARGIN
    page.line(MARGIN, y + 10, right)
    y -= 4

    total_qty = sum((line.quantity for line in data.lines), start=ZERO)
    page.text(MARGIN, y, f"{labels['total_lines']}: {len(data.lines)}", size=8.5, bold=True)
    page.text(MARGIN + 150, y, f"{labels['total_units']}: {_quantity(total_qty)}", size=8.5)
    if include_prices:
        if data.allowance_total > ZERO:
            page.right(
                right,
                y,
                f"{labels['doc_discount']}: -{_kroner(data.allowance_total)} {data.currency_code}",
                size=8.5,
            )
            y -= 13
        page.right(
            right,
            y,
            f"{labels['sum_net']}: {_kroner(data.net_total)} {data.currency_code}",
            size=9,
            bold=True,
        )
    y -= 18

    notes = _note_lines(data)
    if notes:
        page.text(MARGIN, y, labels["note_heading"], size=8, bold=True)
        y -= 12
        for line in notes:
            page.text(MARGIN, y, line, size=8.5)
            y -= 11
        y -= 8

    # Receiver confirmation and physical signature block.
    page.line(MARGIN, y + 4, right, width=0.6, grey=0.55)
    y -= 12
    page.text(MARGIN, y, labels["sig_heading"], size=9.5, bold=True)
    y -= 13
    page.text(MARGIN, y, labels["sig_statement"], size=8.5)
    y -= 24

    page.text(MARGIN, y, labels["sig_date"], size=8.5)
    page.line(MARGIN + 95, y - 2, MARGIN + 235, width=0.5, grey=0.45)

    page.text(MARGIN + 255, y, labels["sig_sign"], size=8.5)
    page.line(MARGIN + 345, y - 2, right, width=0.5, grey=0.45)
    y -= 26

    page.text(MARGIN + 255, y, labels["sig_name"], size=8.5)
    page.line(MARGIN + 365, y - 2, right, width=0.5, grey=0.45)


def _render_packing_data(
    data: _PackingData,
    *,
    include_prices: bool = False,
    logo: LogoImage | None = None,
    is_test: bool = False,
) -> bytes:
    probe = _Page()
    start_y = _table_head(
        probe,
        data,
        _header(probe, data, page_no=1, page_count=2, logo=logo),
        include_prices=include_prices,
    )
    foot_height = _foot_height(data, include_prices=include_prices)
    line_floor = MARGIN + 24
    foot_floor = MARGIN + foot_height
    row_height = 16.0

    chunks: list[list[_PackingLine]] = [[]]
    y = start_y
    remaining = list(data.lines)
    while remaining:
        item = remaining[0]
        floor = foot_floor if len(remaining) == 1 else line_floor
        if y - row_height < floor and chunks[-1]:
            chunks.append([])
            y = start_y
            continue
        chunks[-1].append(item)
        remaining.pop(0)
        y -= row_height
    if y - foot_height < MARGIN and chunks[-1]:
        chunks.append([])

    pages: list[_Page] = []
    right = PAGE_WIDTH - MARGIN
    for idx, chunk in enumerate(chunks):
        page = _Page()
        if is_test:
            page.diagonal_watermark("TEST")
            page.test_banner(
                "TEST DOCUMENT - PACKING SLIP FROM A TEST COMPANY"
                if data.language == "en"
                else "TESTDOKUMENT - PAKKSEDDEL FRA TESTFORETAK"
            )
        pages.append(page)
        cursor_y = _table_head(
            page,
            data,
            _header(page, data, page_no=idx + 1, page_count=len(chunks), logo=logo),
            include_prices=include_prices,
        )
        for line in chunk:
            page.text(MARGIN, cursor_y, str(line.line_no), size=9)
            if include_prices:
                desc = truncate(line.description, 9, 240)
                page.text(MARGIN + 28, cursor_y, desc, size=9)
                page.right(345.0, cursor_y, _quantity(line.quantity), size=9)
                page.text(355.0, cursor_y, truncate(line.unit_label, 9, 44), size=9)
                page.right(455.0, cursor_y, _kroner(line.unit_price), size=9)
                page.right(right, cursor_y, _kroner(line.net_amount), size=9)
            else:
                desc = truncate(line.description, 9, 315)
                page.text(MARGIN + 28, cursor_y, desc, size=9)
                page.right(415.0, cursor_y, _quantity(line.quantity), size=9)
                page.text(428.0, cursor_y, truncate(line.unit_label, 9, 55), size=9)
                page.right(right, cursor_y, "[   ]", size=9)
            cursor_y -= row_height

        if idx == len(chunks) - 1:
            _foot(page, data, min(cursor_y, MARGIN + foot_height), include_prices=include_prices)

    return _build_pdf(pages, logo=logo)


def render_for_invoice(
    document: SalesDocument,
    *,
    include_prices: bool = False,
    logo: LogoImage | None = None,
    is_test: bool = False,
) -> bytes:
    """Render an A4 packing slip PDF for a sales invoice (omitting prices by default)."""
    return _render_packing_data(
        _data_from_invoice(document),
        include_prices=include_prices,
        logo=logo,
        is_test=is_test or is_test_document_number(document.document_number),
    )


def render_for_quote(
    quote: Quote,
    company: Company,
    *,
    include_prices: bool = False,
    logo: LogoImage | None = None,
) -> bytes:
    """Render an A4 packing slip PDF for a quote or order confirmation."""
    return _render_packing_data(
        _data_from_quote(quote, company),
        include_prices=include_prices,
        logo=logo,
        is_test=bool(getattr(company, "is_test", False)),
    )


def filename_for_invoice_pakkseddel(document: SalesDocument) -> str:
    """Suggested download filename for an invoice packing slip."""
    lang = _resolved_language(getattr(document, "language", None))
    prefix = "packing-slip-invoice" if lang == "en" else "pakkseddel-faktura"
    fallback = "draft" if lang == "en" else "utkast"
    return f"{prefix}-{document.document_number or fallback}.pdf"


def filename_for_quote_pakkseddel(quote: Quote) -> str:
    """Suggested download filename for a quote/order packing slip."""
    lang = _resolved_language(getattr(quote, "language", None))
    prefix = "packing-slip" if lang == "en" else "pakkseddel"
    return f"{prefix}-{quote.quote_number}.pdf"
