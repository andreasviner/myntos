"""Pure-Python PDF renderer for quotes (tilbud) and order confirmations (ordrebekreftelse).

Zero external PDF dependencies: assembles an A4 PDF 1.4 file directly in base-14
Helvetica (WinAnsi/cp1252 encoding for æ, ø, å), with exact xref byte offsets and
optional company logo embedding as a ``/DCTDecode`` JPEG Image XObject.

Supports Norwegian Bokmål (``nb``) and English (``en``). Unlike sales invoices,
quotes and order confirmations carry no payment account, KID, or due date because
they are commercial offers rather than payment demands.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.domain.faktura.models import DEFAULT_LANGUAGE
from myntos.domain.faktura.totals import DocumentTotals
from myntos.domain.faktura.vat import VatCategory, percent
from myntos.domain.ledger.country import country_name
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus
from myntos.domain.tilbud.service import quote_totals

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage

# A4 in PostScript points.
PAGE_WIDTH = 595
PAGE_HEIGHT = 842
MARGIN = 48

REGULAR = "F1"
BOLD = "F2"

_LOGO_MAX_WIDTH = 132.0
_LOGO_MAX_HEIGHT = 36.0

# Helvetica advance widths (1/1000 em) for printable ASCII.
# fmt: off
_ASCII_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
_EXTRA_WIDTHS = {
    "æ": 889, "ø": 611, "å": 556, "Æ": 1000, "Ø": 778, "Å": 667,
    "é": 556, "è": 556, "ü": 556, "ä": 556, "ö": 556, "§": 556,
    "\u2013": 556, "…": 1000,
}
# fmt: on
_FALLBACK_WIDTH = 556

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
    },
}

_TRANSLITERATIONS = str.maketrans(
    {
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "ħ": "h",
        "Ħ": "H",
        "ŧ": "t",
        "Ŧ": "T",
        "ŋ": "n",
        "Ŋ": "N",
        "ı": "i",  # noqa: RUF001
        "ſ": "s",  # noqa: RUF001
        "ß": "ss",
        "œ": "oe",
        "Œ": "OE",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "Th",
        "ĸ": "k",
        "€": "EUR",
    }
)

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


def _char_width(character: str) -> int:
    code = ord(character)
    if 32 <= code <= 126:
        return _ASCII_WIDTHS[code - 32]
    return _EXTRA_WIDTHS.get(character, _FALLBACK_WIDTH)


def text_width(text: str, size: float) -> float:
    return sum(_char_width(character) for character in text) * size / 1000


def truncate(text: str, size: float, limit: float) -> str:
    if text_width(text, size) <= limit:
        return text
    ellipsis = "…"
    while text and text_width(text + ellipsis, size) > limit:
        text = text[:-1]
    return text.rstrip() + ellipsis


def _split_token(token: str, size: float, limit: float) -> list[str]:
    chunks: list[str] = []
    while token and text_width(token, size) > limit:
        end = 1
        while end < len(token) and text_width(token[: end + 1], size) <= limit:
            end += 1
        cut = end
        for index in range(end - 1, 0, -1):
            if token[index] in "-/":
                cut = index + 1
                break
        chunks.append(token[:cut])
        token = token[cut:]
    if token:
        chunks.append(token)
    return chunks


def wrap(text: str, size: float, limit: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines():
        words = paragraph.split()
        if not words:
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if text_width(candidate, size) <= limit:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            if text_width(word, size) <= limit:
                current = word
            else:
                parts = _split_token(word, size, limit)
                lines.extend(parts[:-1])
                current = parts[-1]
        if current:
            lines.append(current)
    return lines


def _encode(text: str) -> bytes:
    try:
        return text.encode("cp1252")
    except UnicodeEncodeError:
        folded = unicodedata.normalize("NFKD", text)
        stripped = "".join(c for c in folded if not unicodedata.combining(c))
        return stripped.translate(_TRANSLITERATIONS).encode("cp1252", errors="replace")


def _pdf_string(text: str) -> bytes:
    raw = _encode(text)
    for old, new in ((b"\\", b"\\\\"), (b"(", b"\\("), (b")", b"\\)")):
        raw = raw.replace(old, new)
    return b"(" + raw + b")"


def _number(value: float) -> bytes:
    text = f"{value:.2f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return (text or "0").encode("ascii")


def _logo_box(logo: LogoImage) -> tuple[float, float]:
    scale = min(_LOGO_MAX_WIDTH / logo.width_px, _LOGO_MAX_HEIGHT / logo.height_px, 1.0)
    return logo.width_px * scale, logo.height_px * scale


@dataclass
class _Page:
    operators: list[bytes] = field(default_factory=list)

    def text(self, x: float, y: float, value: str, *, size: float = 9, bold: bool = False) -> None:
        if not value:
            return
        self.operators.append(
            b"BT /%s %s Tf 1 0 0 1 %s %s Tm %s Tj ET"
            % (
                (BOLD if bold else REGULAR).encode("ascii"),
                _number(size),
                _number(x),
                _number(y),
                _pdf_string(value),
            )
        )

    def right(self, x: float, y: float, value: str, *, size: float = 9, bold: bool = False) -> None:
        self.text(x - text_width(value, size), y, value, size=size, bold=bold)

    def line(
        self, x1: float, y: float, x2: float, *, width: float = 0.5, grey: float = 0.75
    ) -> None:
        self.operators.append(
            b"q %s G %s w %s %s m %s %s l S Q"
            % (_number(grey), _number(width), _number(x1), _number(y), _number(x2), _number(y))
        )

    def image(self, x: float, y: float, width: float, height: float, *, name: str = "Im1") -> None:
        self.operators.append(
            b"q %s 0 0 %s %s %s cm /%s Do Q"
            % (_number(width), _number(height), _number(x), _number(y), name.encode("ascii"))
        )

    def render(self) -> bytes:
        return b"\n".join(self.operators)


def _build_pdf(pages: list[_Page], *, logo: LogoImage | None = None) -> bytes:
    objects: dict[int, bytes] = {}
    first_page_id = 6 if logo is not None else 5
    page_ids = [first_page_id + index * 2 for index in range(len(pages))]

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = b" ".join(b"%d 0 R" % page_id for page_id in page_ids)
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))
    objects[3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects[4] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )

    xobject_clause = b""
    if logo is not None:
        objects[5] = (
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            b"/Length %d >>\nstream\n%s\nendstream"
            % (logo.width_px, logo.height_px, len(logo.jpeg_bytes), logo.jpeg_bytes)
        )
        xobject_clause = b" /XObject << /Im1 5 0 R >>"

    for index, page in enumerate(pages):
        page_id = page_ids[index]
        contents_id = page_id + 1
        objects[page_id] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << /%s 3 0 R /%s 4 0 R >>%s >> /Contents %d 0 R >>"
            % (
                PAGE_WIDTH,
                PAGE_HEIGHT,
                REGULAR.encode("ascii"),
                BOLD.encode("ascii"),
                xobject_clause,
                contents_id,
            )
        )
        stream = page.render()
        objects[contents_id] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)

    out = bytearray(b"%PDF-1.4\n")
    out += b"%\xe2\xe3\xcf\xd3\n"
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, objects[number])

    xref_offset = len(out)
    count = len(objects) + 1
    out += b"xref\n0 %d\n" % count
    out += b"0000000000 65535 f \n"
    for number in sorted(objects):
        out += b"%010d 00000 n \n" % offsets[number]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref_offset)
    return bytes(out)


def _kroner(amount: Decimal) -> str:
    quantized = amount.quantize(Decimal("0.01"))
    sign = "-" if quantized < 0 else ""
    whole, _, fraction = f"{abs(quantized):.2f}".partition(".")
    grouped = ""
    for index, digit in enumerate(reversed(whole)):
        if index and index % 3 == 0:
            grouped = " " + grouped
        grouped = digit + grouped
    return f"{sign}{grouped},{fraction}"


def _quantity(value: Decimal) -> str:
    normalised = value.normalize()
    text = format(normalised, "f")
    return text.replace(".", ",")


def _subtotal_label(category: VatCategory, rate_percent: Decimal, *, lang: str = "nb") -> str:
    if lang == "en":
        if category is VatCategory.STANDARD:
            return f"Standard VAT, {rate_percent} %"
        return {
            VatCategory.ZERO_RATED: "Zero-rated (0 %)",
            VatCategory.EXEMPT: "VAT exempt",
            VatCategory.EXPORT: "Export (0 %)",
            VatCategory.REVERSE_CHARGE: "Reverse charge",
            VatCategory.OUT_OF_SCOPE: "Outside VAT scope",
            VatCategory.EEA_SUPPLY: "Intra-EEA supply",
        }[category]
    if category is VatCategory.STANDARD:
        return f"Avgiftspliktig omsetning, {rate_percent} %"
    return {
        VatCategory.ZERO_RATED: "Avgiftsfri omsetning (0 %)",
        VatCategory.EXEMPT: "Omsetning unntatt merverdiavgift",
        VatCategory.EXPORT: "Utførsel, avgiftsfritt",
        VatCategory.REVERSE_CHARGE: "Omvendt avgiftsplikt",
        VatCategory.OUT_OF_SCOPE: "Utenfor merverdiavgiftsloven",
        VatCategory.EEA_SUPPLY: "Levering innen EØS",
    }[category]


def _exemption_reasons(computed: DocumentTotals) -> list[str]:
    seen: list[str] = []
    for subtotal in computed.subtotals:
        if subtotal.reason and subtotal.reason not in seen:
            seen.append(subtotal.reason)
    return seen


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
) -> float:
    labels = _labels(quote)
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    title = (
        labels["ordrebekreftelse"] if quote.kind is QuoteKind.ORDREBEKREFTELSE else labels["tilbud"]
    )
    page.right(right, top - 4, title, size=15, bold=True)

    seller_top = float(top - 4)
    if logo is not None:
        draw_w, draw_h = _logo_box(logo)
        page.image(MARGIN, top - draw_h, draw_w, draw_h)
        seller_top = top - draw_h - 14

    page.text(MARGIN, seller_top, company.name, size=15, bold=True)
    y: float = seller_top - 18
    for value in (
        company.address_line,
        " ".join(filter(None, (company.postal_code, company.city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    suffix = " MVA" if company.vat_registered else ""
    page.text(MARGIN, y, f"Org.nr. {company.orgnr}{suffix}", size=8.5)
    y -= 11
    if company.in_foretaksregisteret:
        page.text(MARGIN, y, "Foretaksregisteret", size=8.5, bold=True)
        y -= 11
    contact = "  |  ".join(filter(None, (company.email, company.phone, company.website)))
    if contact:
        page.text(MARGIN, y, truncate(contact, 8.0, 290), size=8.0)
        y -= 11

    number_label = (
        labels["order_no"] if quote.kind is QuoteKind.ORDREBEKREFTELSE else labels["quote_no"]
    )
    meta: list[tuple[str, str]] = [
        (number_label, quote.quote_number),
        (labels["date"], quote.issue_date.isoformat()),
    ]
    if quote.valid_until is not None and quote.kind is QuoteKind.TILBUD:
        meta.append((labels["valid_until"], quote.valid_until.isoformat()))
    if quote.delivery_date is not None:
        meta.append((labels["delivery_date"], quote.delivery_date.isoformat()))
    if quote.status in (
        QuoteStatus.UTKAST,
        QuoteStatus.AKSEPTERT,
        QuoteStatus.AVSLATT,
        QuoteStatus.UTLOPT,
    ):
        status_label = labels.get(f"status_{quote.status.value}", quote.status.value)
        meta.append((labels["status"], status_label))
    if page_count > 1:
        meta.append((labels["page"], f"{page_no} {labels['page_sep']} {page_count}"))

    meta_y: float = top - 24
    for label, value in meta:
        page.right(right - 90, meta_y, label, size=8.5)
        page.right(right, meta_y, value, size=8.5, bold=label == number_label)
        meta_y -= 12

    y = min(y, meta_y) - 14
    page.text(MARGIN, y, labels["to"], size=7.5)
    y -= 13
    buyer_y = y
    page.text(MARGIN, y, quote.buyer_name, size=10, bold=True)
    y -= 12
    buyer_country_code = (getattr(quote, "buyer_country", None) or "NO").strip().upper()
    buyer_country_line = (
        country_name(buyer_country_code, language=quote.language or DEFAULT_LANGUAGE)
        if buyer_country_code and buyer_country_code != "NO"
        else None
    )
    for value in (
        quote.buyer_address_line,
        " ".join(filter(None, (quote.buyer_postal_code, quote.buyer_city))),
        buyer_country_line,
        f"Org.nr. {quote.buyer_orgnr}" if quote.buyer_orgnr else None,
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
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
            for line in intro:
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


def _foot_height(quote: Quote, computed: DocumentTotals) -> float:
    terms = _terms_lines(quote)
    terms_height = (18 + 11 * len(terms)) if terms else 0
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


def _foot(page: _Page, quote: Quote, computed: DocumentTotals, y: float) -> None:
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

    terms = _terms_lines(quote)
    if terms:
        y -= 8
        page.text(MARGIN, y, labels["terms_heading"], size=8.5, bold=True)
        y -= 12
        for line in terms:
            page.text(MARGIN, y, line, size=8.5)
            y -= 11


def _paginate(
    quote: Quote,
    company: Company,
    computed: DocumentTotals,
    *,
    logo: LogoImage | None = None,
) -> list[list[QuoteLine]]:
    probe_first = _Page()
    start_first = _table_head(
        probe_first,
        quote,
        _header(probe_first, quote, company, page_no=1, page_count=2, logo=logo),
    )
    probe_next = _Page()
    start_next = _table_head(
        probe_next,
        quote,
        _header(probe_next, quote, company, page_no=2, page_count=2, logo=logo),
    )
    foot_height = _foot_height(quote, computed)
    line_floor = MARGIN + 24
    foot_floor = MARGIN + foot_height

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

    if y - foot_height < MARGIN and pages[-1]:
        pages.append([])
    return pages


def render(quote: Quote, company: Company, *, logo: LogoImage | None = None) -> bytes:
    """Render ``quote`` as pure-Python PDF bytes, optionally with ``company``'s logo."""
    computed = quote_totals(quote)
    labels = _labels(quote)
    chunks = _paginate(quote, company, computed, logo=logo)
    foot_height = _foot_height(quote, computed)
    pages: list[_Page] = []

    for index, chunk in enumerate(chunks):
        page = _Page()
        pages.append(page)
        y = _table_head(
            page,
            quote,
            _header(
                page,
                quote,
                company,
                page_no=index + 1,
                page_count=len(chunks),
                logo=logo,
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
            _foot(page, quote, computed, min(y, MARGIN + foot_height))

    return _build_pdf(pages, logo=logo)


def filename_for(quote: Quote) -> str:
    """Suggested download filename for the quote or order confirmation PDF."""
    if _lang(quote) == "en":
        prefix = "order-confirmation" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "quote"
    else:
        prefix = "ordrebekreftelse" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "tilbud"
    return f"{prefix}-{quote.quote_number}.pdf"
