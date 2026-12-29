"""Pure-Python PDF renderer for quotes (tilbud) and order confirmations (ordrebekreftelse).

Zero external PDF dependencies: assembles an A4 PDF 1.4 file directly in base-14
Helvetica (WinAnsi/cp1252 encoding for æ, ø, å), with exact xref byte offsets and
optional company logo embedding as a ``/DCTDecode`` JPEG Image XObject.

Supports Norwegian Bokmål (``nb``) and English (``en``). Unlike sales invoices,
quotes and order confirmations carry no payment account, KID, or due date because
they are commercial offers rather than payment demands.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from myntos.core.formatting import format_document_date, format_orgnr
from myntos.domain.faktura.models import DEFAULT_LANGUAGE
from myntos.domain.faktura.pdf import (
    MARGIN as MARGIN,
)
from myntos.domain.faktura.pdf import (
    PAGE_HEIGHT as PAGE_HEIGHT,
)
from myntos.domain.faktura.pdf import (
    PAGE_WIDTH as PAGE_WIDTH,
)
from myntos.domain.faktura.pdf import (
    _build_pdf,
    _exemption_reasons,
    _kroner,
    _Page,
    _quantity,
    _subtotal_label,
    masthead,
    right_column_left,
)
from myntos.domain.faktura.pdf import (
    truncate as truncate,
)
from myntos.domain.faktura.pdf import (
    wrap as wrap,
)
from myntos.domain.faktura.totals import DocumentTotals
from myntos.domain.faktura.vat import percent
from myntos.domain.ledger.country import country_name
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus
from myntos.domain.tilbud.service import quote_totals

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage

_LABELS: dict[str, dict[str, str]] = {
    "nb": {
        "tilbud": "TILBUD",
        "ordrebekreftelse": "ORDREBEKREFTELSE",
        "quote_no": "Tilbudsnr.",
        "order_no": "Ordrenr.",
        "date": "Dato",
        "valid_until": "Gyldig til",
        "delivery_date": "Leveringsdato",
        "status": "Status",
        "status_utkast": "Utkast",
        "status_sendt": "Sendt",
        "status_akseptert": "Akseptert",
        "status_avslatt": "Avslått",
        "status_utlopt": "Utløpt",
        "status_fakturert": "Fakturert",
        "page": "Side",
        "page_sep": "av",
        "to": "Til",
        "buyer_ref": "Deres referanse",
        "col_desc": "Beskrivelse",
        "col_qty": "Antall",
        "col_unit": "Enhet",
        "col_price": "Pris",
        "col_vat": "Mva",
        "col_amount": "Beløp NOK",
        "line_discount": "Rabatt",
        "basis": "Grunnlag",
        "vat": "Merverdiavgift",
        "subtotal_lines": "Sum linjer eks. mva",
        "doc_discount": "Rabatt",
        "net_total": "Sum eks. mva",
        "grand_total": "Totalt inkl. mva",
        "currency_suffix": "kr",
        "terms_heading": "Vilkår",
        "terms_see_page": "Se vilkår på side {page}.",
    },
    "en": {
        "tilbud": "QUOTE",
        "ordrebekreftelse": "ORDER CONFIRMATION",
        "quote_no": "Quote no.",
        "order_no": "Order no.",
        "date": "Date",
        "valid_until": "Valid until",
        "delivery_date": "Delivery date",
        "status": "Status",
        "status_utkast": "Draft",
        "status_sendt": "Sent",
        "status_akseptert": "Accepted",
        "status_avslatt": "Declined",
        "status_utlopt": "Expired",
        "status_fakturert": "Invoiced",
        "page": "Page",
        "page_sep": "of",
        "to": "To",
        "buyer_ref": "Your reference",
        "col_desc": "Description",
        "col_qty": "Qty",
        "col_unit": "Unit",
        "col_price": "Unit price",
        "col_vat": "VAT",
        "col_amount": "Amount NOK",
        "line_discount": "Discount",
        "basis": "Taxable amount",
        "vat": "VAT",
        "subtotal_lines": "Subtotal excl. VAT",
        "doc_discount": "Discount",
        "net_total": "Total excl. VAT",
        "grand_total": "Total incl. VAT",
        "currency_suffix": "NOK",
        "terms_heading": "Terms and conditions",
        "terms_see_page": "See terms and conditions on page {page}.",
    },
}

COLUMNS = {
    "description": MARGIN,
    "quantity": 330.0,
    "unit": 368.0,
    "price": 452.0,
    "vat": 490.0,
    "amount": PAGE_WIDTH - MARGIN,
}


def _lang(quote: Quote) -> str:
    language = getattr(quote, "language", None) or DEFAULT_LANGUAGE
    return language if language in _LABELS else DEFAULT_LANGUAGE


def _labels(quote: Quote) -> dict[str, str]:
    return _LABELS[_lang(quote)]


def _intro_lines(quote: Quote) -> list[str]:
    if not quote.intro_text:
        return []
    return wrap(quote.intro_text, 9.0, PAGE_WIDTH - 2 * MARGIN)


def _terms_lines(quote: Quote) -> list[str]:
    if not quote.terms_text:
        return []
    return wrap(quote.terms_text, 8.5, PAGE_WIDTH - 2 * MARGIN)


def _header(
    page: _Page,
    quote: Quote,
    company: Company,
    *,
    page_no: int,
    page_count: int,
    logo: LogoImage | None = None,
    status_override: QuoteStatus | None = None,
) -> float:
    labels = _labels(quote)
    lang = _lang(quote)
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    title = (
        labels["ordrebekreftelse"] if quote.kind is QuoteKind.ORDREBEKREFTELSE else labels["tilbud"]
    )
    page.right(right, top - 4, title, size=15, bold=True)

    # Built before the seller block: the name beside a logo must stop short of it.
    number_label = (
        labels["order_no"] if quote.kind is QuoteKind.ORDREBEKREFTELSE else labels["quote_no"]
    )
    meta: list[tuple[str, str]] = [
        (number_label, quote.quote_number),
        (labels["date"], format_document_date(quote.issue_date, lang)),
    ]
    if quote.valid_until is not None and quote.kind is QuoteKind.TILBUD:
        meta.append((labels["valid_until"], format_document_date(quote.valid_until, lang)))
    if quote.delivery_date is not None:
        meta.append((labels["delivery_date"], format_document_date(quote.delivery_date, lang)))
    effective_status = status_override if status_override is not None else quote.status
    if effective_status in (
        QuoteStatus.UTKAST,
        QuoteStatus.AKSEPTERT,
        QuoteStatus.AVSLATT,
        QuoteStatus.UTLOPT,
    ):
        status_label = labels.get(f"status_{effective_status.value}", effective_status.value)
        meta.append((labels["status"], status_label))
    if page_count > 1:
        meta.append((labels["page"], f"{page_no} {labels['page_sep']} {page_count}"))

    y: float = masthead(
        page,
        company.name,
        logo=logo,
        size=15,
        clear_of=right_column_left(
            title=title, title_size=15, label_right=right - 90, labels=(m[0] for m in meta)
        ),
    )
    for value in (
        company.address_line,
        " ".join(filter(None, (company.postal_code, company.city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    if company.orgnr:
        suffix = " MVA" if company.vat_registered else ""
        page.text(MARGIN, y, f"Org.nr. {format_orgnr(company.orgnr)}{suffix}", size=8.5)
        y -= 11
    if company.in_foretaksregisteret:
        page.text(MARGIN, y, "Foretaksregisteret", size=8.5, bold=True)
        y -= 11
    contact = "  |  ".join(filter(None, (company.email, company.phone, company.website)))
    if contact:
        page.text(MARGIN, y, truncate(contact, 8.0, 290), size=8.0)
        y -= 11

    meta_y: float = top - 24
    for label, value in meta:
        page.right(right - 90, meta_y, label, size=8.5)
        page.right(right, meta_y, value, size=8.5, bold=label == number_label)
        meta_y -= 12

    y = min(y, meta_y) - 14
    page.text(MARGIN, y, labels["to"], size=7.5)
    y -= 13
    buyer_y = y
    buyer_col_width = (right - 210) - MARGIN if quote.buyer_reference else (PAGE_WIDTH - 2 * MARGIN)
    for buyer_line in wrap(quote.buyer_name, 10.0, buyer_col_width, bold=True) or [
        quote.buyer_name
    ]:
        page.text(MARGIN, y, buyer_line, size=10, bold=True)
        y -= 12
    buyer_country_code = (getattr(quote, "buyer_country", None) or "NO").strip().upper()
    buyer_country_line = (
        country_name(buyer_country_code, language=lang)
        if buyer_country_code and buyer_country_code != "NO"
        else None
    )
    for value in (
        quote.buyer_address_line,
        " ".join(filter(None, (quote.buyer_postal_code, quote.buyer_city))),
        buyer_country_line,
        f"Org.nr. {format_orgnr(quote.buyer_orgnr)}" if quote.buyer_orgnr else None,
    ):
        if value:
            for wrapped_val in wrap(value, 8.5, buyer_col_width) or [value]:
                page.text(MARGIN, y, wrapped_val, size=8.5)
                y -= 11

    detail_y = buyer_y
    if quote.buyer_reference:
        wrapped = wrap(quote.buyer_reference, 8.5, 130)
        if wrapped:
            page.text(right - 200, detail_y, labels["buyer_ref"], size=7.5)
            for index, line in enumerate(wrapped):
                if index:
                    detail_y -= 10.5
                page.right(right, detail_y, line, size=8.5)
            detail_y -= 13

    y = min(y, detail_y) - 12
    if page_no == 1:
        intro = _intro_lines(quote)
        if intro:
            # Keep room for the table header and at least a few lines on page 1
            # so very long intro text never pushes coordinates below MARGIN.
            intro_floor = MARGIN + 140.0
            for idx, line in enumerate(intro):
                if y - 12 < intro_floor and idx < len(intro) - 1:
                    page.text(MARGIN, y, truncate(line, 9.0, PAGE_WIDTH - 2 * MARGIN), size=9)
                    y -= 12
                    break
                page.text(MARGIN, y, line, size=9)
                y -= 12
            y -= 8

    return y


def _table_head(page: _Page, quote: Quote, y: float) -> float:
    labels = _labels(quote)
    page.text(COLUMNS["description"], y, labels["col_desc"], size=7.5, bold=True)
    page.right(COLUMNS["quantity"], y, labels["col_qty"], size=7.5, bold=True)
    page.text(COLUMNS["unit"], y, labels["col_unit"], size=7.5, bold=True)
    page.right(COLUMNS["price"], y, labels["col_price"], size=7.5, bold=True)
    page.right(COLUMNS["vat"], y, labels["col_vat"], size=7.5, bold=True)
    page.right(COLUMNS["amount"], y, labels["col_amount"], size=7.5, bold=True)
    page.line(MARGIN, y - 5, PAGE_WIDTH - MARGIN)
    return y - 17


def _foot_height(
    quote: Quote,
    computed: DocumentTotals,
    *,
    inline_terms_line_count: int | None = None,
) -> float:
    terms_count = (
        len(_terms_lines(quote)) if inline_terms_line_count is None else inline_terms_line_count
    )
    terms_height = (20 + 11 * terms_count) if terms_count > 0 else 0
    discount_rows = 28 if computed.allowance_total > ZERO else 0
    return (
        130
        + discount_rows
        + 12 * len(computed.subtotals)
        + 10 * len(_exemption_reasons(computed))
        + terms_height
    )


def _row_height(line: QuoteLine) -> float:
    return 14 + (10 if line.discount_percent > ZERO else 0)


def _foot(
    page: _Page,
    quote: Quote,
    computed: DocumentTotals,
    y: float,
    *,
    terms_lines: list[str] | None = None,
) -> None:
    labels = _labels(quote)
    lang = _lang(quote)
    right = PAGE_WIDTH - MARGIN
    page.line(MARGIN, y + 10, right)
    y -= 2

    if computed.subtotals:
        page.right(COLUMNS["price"], y, labels["basis"], size=7.5)
        page.right(right, y, labels["vat"], size=7.5)
        y -= 13
        for subtotal in computed.subtotals:
            page.text(
                MARGIN, y, _subtotal_label(subtotal.category, subtotal.percent, lang=lang), size=8.5
            )
            page.right(COLUMNS["price"], y, _kroner(subtotal.taxable_amount), size=8.5)
            page.right(right, y, _kroner(subtotal.tax_amount), size=8.5)
            y -= 12

    y -= 4
    page.line(MARGIN + 300, y + 8, right)
    cursor_y = y - 4
    if computed.allowance_total > ZERO:
        page.text(MARGIN + 300, cursor_y, labels["subtotal_lines"], size=9)
        page.right(right, cursor_y, _kroner(computed.line_total), size=9)
        cursor_y -= 14
        doc_rate = quote.document_discount_rate or ZERO
        discount_label = (
            f"{labels['doc_discount']} ({percent(doc_rate)} %)"
            if doc_rate > ZERO
            else labels["doc_discount"]
        )
        page.text(MARGIN + 300, cursor_y, discount_label, size=9)
        page.right(right, cursor_y, f"-{_kroner(computed.allowance_total)}", size=9)
        cursor_y -= 14

    page.text(MARGIN + 300, cursor_y, labels["net_total"], size=9)
    page.right(right, cursor_y, _kroner(computed.tax_exclusive), size=9)
    cursor_y -= 14
    page.text(MARGIN + 300, cursor_y, labels["vat"], size=9)
    page.right(right, cursor_y, _kroner(computed.tax_total), size=9)
    page.line(MARGIN + 300, cursor_y - 6, right)
    cursor_y -= 20
    page.text(MARGIN + 300, cursor_y, labels["grand_total"], size=11, bold=True)
    page.right(
        right,
        cursor_y,
        f"{_kroner(computed.payable)} {labels['currency_suffix']}",
        size=11,
        bold=True,
    )

    y = cursor_y - 22
    for reason in _exemption_reasons(computed):
        page.text(MARGIN, y, reason, size=7.5)
        y -= 10

    terms = _terms_lines(quote) if terms_lines is None else terms_lines
    if terms:
        y -= 8
        page.text(MARGIN, y, labels["terms_heading"], size=8.5, bold=True)
        y -= 12
        for line in terms:
            page.text(MARGIN, y, line, size=8.5)
            y -= 11


def _paginate_terms(terms: list[str], start_y: float) -> list[list[str]]:
    """Split long terms text across continuation pages cleanly without clipping."""
    floor = MARGIN + 12.0
    pages: list[list[str]] = []
    current: list[str] = []
    y = start_y - 20.0
    for line in terms:
        if current and y - 11.0 < floor:
            pages.append(current)
            current = []
            y = start_y - 20.0
        current.append(line)
        y -= 11.0
    if current:
        pages.append(current)
    return pages


def _paginate(
    quote: Quote,
    company: Company,
    computed: DocumentTotals,
    *,
    logo: LogoImage | None = None,
    status_override: QuoteStatus | None = None,
) -> tuple[list[list[QuoteLine]], list[list[str]], float, bool]:
    probe_first = _Page()
    start_first = _table_head(
        probe_first,
        quote,
        _header(
            probe_first,
            quote,
            company,
            page_no=1,
            page_count=2,
            logo=logo,
            status_override=status_override,
        ),
    )
    probe_next = _Page()
    next_header_y = _header(
        probe_next,
        quote,
        company,
        page_no=2,
        page_count=2,
        logo=logo,
        status_override=status_override,
    )
    start_next = _table_head(probe_next, quote, next_header_y)

    all_terms = _terms_lines(quote)
    base_foot_height = _foot_height(quote, computed, inline_terms_line_count=1 if all_terms else 0)
    full_foot_height = _foot_height(quote, computed, inline_terms_line_count=len(all_terms))
    line_floor = MARGIN + 24
    foot_floor = MARGIN + base_foot_height

    pages: list[list[QuoteLine]] = [[]]
    y = start_first
    remaining = list(quote.lines)
    while remaining:
        line = remaining[0]
        height = _row_height(line)
        floor = foot_floor if len(remaining) == 1 else line_floor
        if y - height < floor and pages[-1]:
            pages.append([])
            y = start_next
            continue
        pages[-1].append(line)
        remaining.pop(0)
        y -= height

    if y - base_foot_height < MARGIN and pages[-1]:
        pages.append([])
        y = start_next

    if all_terms and y - full_foot_height < MARGIN:
        terms_pages = _paginate_terms(all_terms, next_header_y)
        return pages, terms_pages, base_foot_height, True

    return pages, [], full_foot_height, False


def render(
    quote: Quote,
    company: Company,
    *,
    logo: LogoImage | None = None,
    status_override: QuoteStatus | None = None,
) -> bytes:
    """Render ``quote`` as pure-Python PDF bytes, optionally with ``company``'s logo.

    Pass ``status_override=QuoteStatus.SENDT`` when rendering the outgoing email
    attachment for a draft quote so the customer receives a clean offer without
    ``Status: Utkast`` while the database status waits for delivery confirmation.
    """
    computed = quote_totals(quote)
    labels = _labels(quote)
    chunks, terms_pages, foot_height, overflow_terms = _paginate(
        quote, company, computed, logo=logo, status_override=status_override
    )
    total_pages = len(chunks) + len(terms_pages)
    pages: list[_Page] = []

    is_test = bool(getattr(company, "is_test", False))
    en = _lang(quote) == "en"
    for index, chunk in enumerate(chunks):
        page = _Page()
        if is_test:
            page.diagonal_watermark("TEST")
            page.test_banner(
                "TEST DOCUMENT - NOT A BINDING OFFER (TEST COMPANY)"
                if en
                else "TESTDOKUMENT - IKKE ET BINDENDE TILBUD (TESTFORETAK)"
            )
        pages.append(page)
        y = _table_head(
            page,
            quote,
            _header(
                page,
                quote,
                company,
                page_no=index + 1,
                page_count=total_pages,
                logo=logo,
                status_override=status_override,
            ),
        )
        for line in chunk:
            description = truncate(line.description, 9, COLUMNS["quantity"] - MARGIN - 34)
            page.text(COLUMNS["description"], y, description, size=9)
            page.right(COLUMNS["quantity"], y, _quantity(line.quantity), size=9)
            page.text(COLUMNS["unit"], y, truncate(line.unit, 9, 44), size=9)
            page.right(COLUMNS["price"], y, _kroner(line.unit_price), size=9)
            page.right(COLUMNS["vat"], y, f"{percent(line.tax_rate)} %", size=9)
            page.right(COLUMNS["amount"], y, _kroner(line.net_amount), size=9)
            y -= 14
            if line.discount_percent > ZERO:
                disc_pct = line.discount_percent.normalize()
                disc_str = format(disc_pct, "f").replace(".", ",")
                page.text(
                    COLUMNS["description"] + 8,
                    y + 3,
                    f"{labels['line_discount']} {disc_str} %",
                    size=7.5,
                )
                y -= 10
        if index == len(chunks) - 1:
            inline_terms = (
                [labels["terms_see_page"].format(page=len(chunks) + 1)]
                if overflow_terms
                else _terms_lines(quote)
            )
            _foot(
                page,
                quote,
                computed,
                min(y, MARGIN + foot_height),
                terms_lines=inline_terms,
            )

    for terms_idx, terms_chunk in enumerate(terms_pages):
        page = _Page()
        if is_test:
            page.diagonal_watermark("TEST")
            page.test_banner(
                "TEST DOCUMENT - NOT A BINDING OFFER (TEST COMPANY)"
                if en
                else "TESTDOKUMENT - IKKE ET BINDENDE TILBUD (TESTFORETAK)"
            )
        pages.append(page)
        y = _header(
            page,
            quote,
            company,
            page_no=len(chunks) + terms_idx + 1,
            page_count=total_pages,
            logo=logo,
            status_override=status_override,
        )
        page.text(MARGIN, y, labels["terms_heading"], size=9.5, bold=True)
        page.line(MARGIN, y - 5, PAGE_WIDTH - MARGIN)
        y -= 20
        for terms_line in terms_chunk:
            page.text(MARGIN, y, terms_line, size=8.5)
            y -= 11

    return _build_pdf(pages, logo=logo)


def filename_for(quote: Quote) -> str:
    """Suggested download filename for the quote or order confirmation PDF."""
    if _lang(quote) == "en":
        prefix = "order-confirmation" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "quote"
    else:
        prefix = "ordrebekreftelse" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "tilbud"
    return f"{prefix}-{quote.quote_number}.pdf"
