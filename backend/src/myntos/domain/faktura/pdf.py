"""The human-readable salgsdokument, as a PDF.

The EHF XML is what a business customer's system reads and what the law requires
between bokføringspliktige. This is what a person reads: the consumer's copy, the
one attached to an email, and the one that goes into the bilag archive so the
document exists in a form anyone can open in five years without a UBL parser.

**Written by hand, with no PDF library.** The same trade as
:mod:`myntos.storage.sigv4`: what is needed here is a fixed one-page-per-N-lines
layout in Helvetica, which is a few hundred lines of byte assembly, against a
dependency that would have to be trusted with a legally required document and
kept patched for the next decade. The base-14 fonts are guaranteed present in
every conforming reader, so nothing is embedded and the output is a few kilobytes.
An optional company logo is embedded as a pure-Python ``/DCTDecode`` Image
XObject from a pre-normalised baseline RGB JPEG.

Two details that are easy to get wrong:

**Text is encoded WinAnsi (cp1252), not UTF-8.** A base-14 Type1 font with
``/WinAnsiEncoding`` maps single bytes; writing UTF-8 produces mojibake exactly on
æ, ø and å, which is to say on every Norwegian invoice. Characters outside cp1252
are transliterated rather than dropped, so a customer named with a Polish ł gets
``l`` and not a hole.

**Byte offsets in the xref table must be exact.** They are computed while
assembling, never estimated; a table that disagrees with the file by one byte
produces a PDF that some readers repair silently and others refuse.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.core.formatting import format_kroner
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.compliance import describe_markings
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DocumentType,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import (
    DocumentTotals,
    effective_exchange_rate,
    nok_restatement,
    totals,
)
from myntos.domain.faktura.vat import VatCategory, percent
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.country import country_name
from myntos.domain.ledger.posting import ZERO

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage

# A4 in PostScript points.
PAGE_WIDTH = 595
PAGE_HEIGHT = 842
MARGIN = 48

REGULAR = "F1"
BOLD = "F2"

# Max drawn logo box in the top-left header, in PostScript points.
_LOGO_MAX_WIDTH = 132.0
_LOGO_MAX_HEIGHT = 36.0

# Helvetica advance widths, in 1/1000 em, for the printable ASCII range. Used to
# right-align amounts and to truncate descriptions to their column. Helvetica-Bold
# differs on letters but *not* on digits, space, comma or period -- every character
# a right-aligned amount is made of -- so one table serves both.
# fmt: off
# Laid out sixteen to a row so the index of a value is countable by eye; the
# formatter would otherwise put each of the ninety-five on its own line.
_ASCII_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
# Outside ASCII: the Norwegian letters, the accented ones a customer name may
# carry, and the dashes and section sign that cp1252 encodes directly.
_EXTRA_WIDTHS = {
    "æ": 889, "ø": 611, "å": 556, "Æ": 1000, "Ø": 778, "Å": 667,
    "é": 556, "è": 556, "ü": 556, "ä": 556, "ö": 556, "§": 556,
    "²": 333, "³": 333, "\u2013": 556, "\u2014": 1000,
}
# fmt: on
_FALLBACK_WIDTH = 556


_LABELS: dict[str, dict[str, str]] = {
    "nb": {
        "invoice": "FAKTURA",
        "credit_note": "KREDITNOTA",
        "number": "Nr.",
        "credit_number": "Nr.",
        "draft": "utkast",
        "issue_date": "Fakturadato",
        "delivery_date": "Leveringsdato",
        "due_date": "Forfall",
        "page": "Side",
        "page_sep": "av",
        "bill_to": "Faktureres til",
        "buyer_ref": "Deres referanse",
        "order_ref": "Ordrenummer",
        "delivery_place": "Leveringssted",
        "col_desc": "Beskrivelse",
        "col_qty": "Antall",
        "col_unit": "Enhet",
        "col_price": "Pris",
        "col_vat": "Mva",
        "col_amount_prefix": "Beløp",
        "line_discount": "Rabatt",
        "basis": "Grunnlag",
        "vat": "Merverdiavgift",
        "subtotal_lines": "Sum linjer eks. mva",
        "doc_discount": "Fakturarabatt",
        "net_total": "Sum eks. mva",
        "payable": "Å betale",
        "credited": "Krediteres",
        "currency_suffix": "kr",
        "currency": "Valuta",
        "exchange_rate": "Valutakurs",
        "rate_date": "Kursdato",
        "nok_vat_heading": "Mva i NOK (bokføringsforskriften § 5-1-1 nr. 6)",
        "nok_vat_total": "Sum mva i NOK",
        "nok_gross_total": "Totalt i NOK",
        "account": "Kontonummer",
        "iban": "IBAN",
        "bic": "BIC/SWIFT",
        "kid": "KID",
        "due": "Forfall",
        "reverse_charge_short": "OA",
        "attachments": "Vedlegg",
        "notes_heading": "Merknad",
        "notes_continued_heading": "Merknad (fortsettelse)",
        "notes_see_page": "Merknad: se side {page}",
    },
    "en": {
        "invoice": "INVOICE",
        "credit_note": "CREDIT NOTE",
        "number": "Invoice no.",
        "credit_number": "Credit note no.",
        "draft": "draft",
        "issue_date": "Issue date",
        "delivery_date": "Delivery date",
        "due_date": "Due date",
        "page": "Page",
        "page_sep": "of",
        "bill_to": "Bill to",
        "buyer_ref": "Your reference",
        "order_ref": "Order number",
        "delivery_place": "Delivery place",
        "col_desc": "Description",
        "col_qty": "Qty",
        "col_unit": "Unit",
        "col_price": "Unit price",
        "col_vat": "VAT",
        "col_amount_prefix": "Amount",
        "line_discount": "Discount",
        "basis": "Taxable amount",
        "vat": "VAT",
        "subtotal_lines": "Subtotal excl. VAT",
        "doc_discount": "Invoice discount",
        "net_total": "Total excl. VAT",
        "payable": "Total due",
        "credited": "Total credited",
        "currency_suffix": "NOK",
        "currency": "Currency",
        "exchange_rate": "Exchange rate",
        "rate_date": "Rate date",
        "nok_vat_heading": "VAT in NOK (Norwegian Bookkeeping Regulation § 5-1-1 nr. 6)",
        "nok_vat_total": "Total VAT in NOK",
        "nok_gross_total": "Total in NOK",
        "account": "Account number",
        "iban": "IBAN",
        "bic": "BIC/SWIFT",
        "kid": "KID",
        "due": "Due date",
        "reverse_charge_short": "RC",
        "attachments": "Attachments",
        "notes_heading": "Notes",
        "notes_continued_heading": "Notes (continued)",
        "notes_see_page": "Notes: see page {page}",
    },
}


def _lang(document: SalesDocument) -> str:
    language = getattr(document, "language", None) or DEFAULT_LANGUAGE
    return language if language in _LABELS else DEFAULT_LANGUAGE


def _labels(document: SalesDocument) -> dict[str, str]:
    return _LABELS[_lang(document)]


def _char_width(character: str) -> int:
    code = ord(character)
    if 32 <= code <= 126:
        return _ASCII_WIDTHS[code - 32]
    return _EXTRA_WIDTHS.get(character, _FALLBACK_WIDTH)


def text_width(text: str, size: float) -> float:
    """How wide ``text`` renders at ``size`` points."""
    return sum(_char_width(character) for character in text) * size / 1000


def truncate(text: str, size: float, limit: float) -> str:
    """``text`` shortened with an ellipsis until it fits ``limit`` points."""
    if text_width(text, size) <= limit:
        return text
    ellipsis = "…"
    while text and text_width(text + ellipsis, size) > limit:
        text = text[:-1]
    return text.rstrip() + ellipsis


def _split_token(token: str, size: float, limit: float) -> list[str]:
    """Break a single whitespace-free token that is wider than ``limit``.

    Prefers breaking after a hyphen or slash -- Norwegian cost-centre and project
    references often carry no spaces -- and falls back to a character cut so
    nothing is dropped or overruns its column.
    """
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


def wrap(
    text: str,
    size: float,
    limit: float,
    *,
    preserve_blank_lines: bool = False,
) -> list[str]:
    """Break ``text`` into lines that each fit within ``limit`` points.

    Used instead of :func:`truncate` where every character matters: a cut-off
    buyer reference, order number or free-text note drops information the
    customer was meant to read or route the invoice by.

    When ``preserve_blank_lines`` is true, intentional empty lines separating
    paragraphs or sections are kept as single ``""`` markers (stripping leading,
    trailing, and consecutive blank lines).
    """
    lines: list[str] = []
    pending_blank = False
    for paragraph in text.splitlines():
        words = paragraph.split()
        if not words:
            if preserve_blank_lines and lines:
                pending_blank = True
            continue
        if pending_blank:
            lines.append("")
            pending_blank = False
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


# Letters that carry a stroke or a bar rather than a detachable accent. NFKD
# does not decompose these, so decomposition alone leaves them to become "?".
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


def _encode(text: str) -> bytes:
    """Text as WinAnsi bytes, transliterating anything cp1252 cannot hold."""
    try:
        return text.encode("cp1252")
    except UnicodeEncodeError:
        folded = unicodedata.normalize("NFKD", text)
        stripped = "".join(c for c in folded if not unicodedata.combining(c))
        return stripped.translate(_TRANSLITERATIONS).encode("cp1252", errors="replace")


def _pdf_string(text: str) -> bytes:
    r"""A PDF literal string: ``(...)`` with ``\``, ``(`` and ``)`` escaped."""
    raw = _encode(text)
    for old, new in ((b"\\", b"\\\\"), (b"(", b"\\("), (b")", b"\\)")):
        raw = raw.replace(old, new)
    return b"(" + raw + b")"


@dataclass
class _Page:
    """One page's content stream, built as a list of operators."""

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
        """Draw ``value`` ending at ``x`` so numeric columns align cleanly."""
        self.text(x - text_width(value, size), y, value, size=size, bold=bold)

    def line(
        self, x1: float, y: float, x2: float, *, width: float = 0.5, grey: float = 0.75
    ) -> None:
        self.operators.append(
            b"q %s G %s w %s %s m %s %s l S Q"
            % (_number(grey), _number(width), _number(x1), _number(y), _number(x2), _number(y))
        )

    def image(self, x: float, y: float, width: float, height: float, *, name: str = "Im1") -> None:
        """Draw an XObject image with lower-left corner at ``(x, y)``."""
        self.operators.append(
            b"q %s 0 0 %s %s %s cm /%s Do Q"
            % (_number(width), _number(height), _number(x), _number(y), name.encode("ascii"))
        )

    def render(self) -> bytes:
        return b"\n".join(self.operators)


def _number(value: float) -> bytes:
    """A PDF numeric literal: two decimals at most, never exponent notation."""
    text = f"{value:.2f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return (text or "0").encode("ascii")


def _logo_box(logo: LogoImage) -> tuple[float, float]:
    """Scale logo pixel dimensions to fit inside ``_LOGO_MAX_WIDTH x _LOGO_MAX_HEIGHT`` pt."""
    scale = min(_LOGO_MAX_WIDTH / logo.width_px, _LOGO_MAX_HEIGHT / logo.height_px, 1.0)
    return logo.width_px * scale, logo.height_px * scale


def _build_pdf(pages: list[_Page], *, logo: LogoImage | None = None) -> bytes:
    """Assemble pages (and optional logo Image XObject) into a PDF file.

    Object numbering is fixed: 1 catalog, 2 page tree, 3 and 4 the two fonts,
    optionally 5 for the logo Image XObject, then a (page, contents) pair per
    page. Fixing it keeps xref construction a single pass.
    """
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
    # A binary comment marks the file as containing binary data, so a transport
    # that guesses at text does not mangle it.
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


# --- Layout ---------------------------------------------------------------------


def _kroner(amount: Decimal) -> str:
    """``12345.6`` -> ``12 345,60`` without repeating a currency symbol on every row."""
    return format_kroner(amount)


def _quantity(value: Decimal) -> str:
    normalised = value.normalize()
    text = format(normalised, "f")
    return text.replace(".", ",")


def _format_rate(rate: Decimal) -> str:
    """Format an exchange rate with at least 4 decimals and Norwegian comma."""
    text = format(rate.normalize(), "f")
    whole, _, frac = text.partition(".")
    if len(frac) < 4:
        frac = frac.ljust(4, "0")
    return f"{whole},{frac}"


def _currency(document: SalesDocument) -> str:
    return (getattr(document, "currency_code", None) or "NOK").upper()


COLUMNS = {
    "description": MARGIN,
    "quantity": 330.0,
    "unit": 342.0,
    "price": 452.0,
    "vat": 490.0,
    "amount": PAGE_WIDTH - MARGIN,
}


def _header(
    page: _Page,
    document: SalesDocument,
    *,
    page_no: int,
    page_count: int,
    logo: LogoImage | None = None,
) -> float:
    """The seller block, optional logo, title block and buyer block. Returns the next y."""
    labels = _labels(document)
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    title = labels["credit_note"] if document.is_credit_note else labels["invoice"]
    page.right(right, top - 4, title, size=15, bold=True)

    seller_top = float(top - 4)
    if logo is not None:
        draw_w, draw_h = _logo_box(logo)
        page.image(MARGIN, top - draw_h, draw_w, draw_h)
        seller_top = top - draw_h - 14

    page.text(MARGIN, seller_top, document.seller_name, size=15, bold=True)

    # Annotated: page geometry constants are ints, while text spacing yields floats.
    y: float = seller_top - 18
    for value in (
        document.seller_address_line,
        " ".join(filter(None, (document.seller_postal_code, document.seller_city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    # § 5-1-2: the orgnr, with "MVA" after it when the seller is registered.
    # Kept in Norwegian legal form regardless of document language. Omitted
    # cleanly for private individuals without an organisasjonsnummer.
    if document.seller_orgnr:
        suffix = " MVA" if document.seller_vat_registered else ""
        page.text(MARGIN, y, f"Org.nr. {document.seller_orgnr}{suffix}", size=8.5)
        y -= 11
    for marking in describe_markings(document):
        if marking != "Kreditnota":
            page.text(MARGIN, y, marking, size=8.5, bold=True)
            y -= 11

    # The title block, right-aligned against the seller block.
    number_label = labels["credit_number"] if document.is_credit_note else labels["number"]
    meta = [(number_label, document.document_number or labels["draft"])]
    if document.issue_date is not None:
        meta.append((labels["issue_date"], document.issue_date.isoformat()))
    if document.delivery_date is not None:
        meta.append((labels["delivery_date"], document.delivery_date.isoformat()))
    if document.due_date is not None and not document.is_credit_note:
        meta.append((labels["due_date"], document.due_date.isoformat()))
    currency = _currency(document)
    if currency != "NOK":
        meta.append((labels["currency"], currency))
        rate = effective_exchange_rate(document)
        if rate is not None and rate > ZERO:
            meta.append((labels["exchange_rate"], _format_rate(rate)))
        rate_date = getattr(document, "exchange_rate_date", None)
        if rate_date is not None:
            meta.append((labels["rate_date"], rate_date.isoformat()))
    if page_count > 1:
        meta.append((labels["page"], f"{page_no} {labels['page_sep']} {page_count}"))

    meta_y: float = top - 24
    for label, value in meta:
        page.right(right - 90, meta_y, label, size=8.5)
        page.right(right, meta_y, value, size=8.5, bold=label == number_label)
        meta_y -= 12

    y = min(y, meta_y) - 14
    page.text(MARGIN, y, labels["bill_to"], size=7.5)
    y -= 13
    buyer_y = y
    page.text(MARGIN, y, document.buyer_name, size=10, bold=True)
    y -= 12
    buyer_country_code = (getattr(document, "buyer_country", None) or "NO").strip().upper()
    buyer_country_line = (
        country_name(buyer_country_code, language=document.language or DEFAULT_LANGUAGE)
        if buyer_country_code and buyer_country_code != "NO"
        else None
    )
    for value in (
        document.buyer_address_line,
        " ".join(filter(None, (document.buyer_postal_code, document.buyer_city))),
        buyer_country_line,
        f"Org.nr. {document.buyer_orgnr}" if document.buyer_orgnr else None,
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    details = []
    if document.buyer_reference:
        details.append((labels["buyer_ref"], document.buyer_reference))
    if document.order_reference:
        details.append((labels["order_ref"], document.order_reference))
    if document.delivery_place:
        details.append((labels["delivery_place"], document.delivery_place))
    # Top-aligned with the buyer block so wrapped values grow downwards.
    detail_y = buyer_y
    for label, value in details:
        wrapped = wrap(value, 8.5, 130)
        if not wrapped:
            continue
        page.text(right - 200, detail_y, label, size=7.5)
        for index, line in enumerate(wrapped):
            if index:
                detail_y -= 10.5
            page.right(right, detail_y, line, size=8.5)
        detail_y -= 13

    return min(y, detail_y) - 16


def _table_head(page: _Page, document: SalesDocument, y: float) -> float:
    labels = _labels(document)
    currency = _currency(document)
    show_vat = not document.seller_is_private
    page.text(COLUMNS["description"], y, labels["col_desc"], size=7.5, bold=True)
    page.right(COLUMNS["quantity"], y, labels["col_qty"], size=7.5, bold=True)
    page.text(COLUMNS["unit"], y, labels["col_unit"], size=7.5, bold=True)
    page.right(COLUMNS["price"], y, labels["col_price"], size=7.5, bold=True)
    if show_vat:
        page.right(COLUMNS["vat"], y, labels["col_vat"], size=7.5, bold=True)
    page.right(
        COLUMNS["amount"], y, f"{labels['col_amount_prefix']} {currency}", size=7.5, bold=True
    )
    page.line(MARGIN, y - 5, PAGE_WIDTH - MARGIN)
    return y - 17


def _foot(
    page: _Page,
    document: SalesDocument,
    computed: DocumentTotals,
    y: float,
    *,
    attachment_names: Sequence[str] = (),
    note_lines: Sequence[str] | None = None,
) -> None:
    """The § 5-1-5 breakdown, optional document discount, totals, and payment line."""
    labels = _labels(document)
    lang = _lang(document)
    right = PAGE_WIDTH - MARGIN
    page.line(MARGIN, y + 10, right)
    y -= 2

    show_vat = not document.seller_is_private or computed.tax_total > ZERO
    if show_vat:
        # § 5-1-5: avgiftspliktig, avgiftsfritt and unntatt omsetning each shown and
        # summed for itself, and each rate separately.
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
        subtotal_lbl = (
            labels["subtotal_lines"] if show_vat else ("Sum" if lang == "nb" else "Subtotal")
        )
        page.text(MARGIN + 300, cursor_y, subtotal_lbl, size=9)
        page.right(right, cursor_y, _kroner(computed.line_total), size=9)
        cursor_y -= 14
        doc_rate = getattr(document, "document_discount_rate", None) or ZERO
        discount_label = (
            f"{labels['doc_discount']} ({percent(doc_rate)} %)"
            if doc_rate > ZERO
            else labels["doc_discount"]
        )
        page.text(MARGIN + 300, cursor_y, discount_label, size=9)
        page.right(right, cursor_y, f"-{_kroner(computed.allowance_total)}", size=9)
        cursor_y -= 14

    if show_vat:
        page.text(MARGIN + 300, cursor_y, labels["net_total"], size=9)
        page.right(right, cursor_y, _kroner(computed.tax_exclusive), size=9)
        cursor_y -= 14
        page.text(MARGIN + 300, cursor_y, labels["vat"], size=9)
        page.right(right, cursor_y, _kroner(computed.tax_total), size=9)
        page.line(MARGIN + 300, cursor_y - 6, right)
        cursor_y -= 20
    else:
        cursor_y -= 6
    total_label = labels["payable"] if not document.is_credit_note else labels["credited"]
    currency = _currency(document)
    formatted_total = (
        f"{_kroner(computed.payable)} {labels['currency_suffix']}"
        if currency == "NOK"
        else f"{currency} {_kroner(computed.payable)}"
    )
    page.text(MARGIN + 300, cursor_y, total_label, size=11, bold=True)
    page.right(right, cursor_y, formatted_total, size=11, bold=True)

    y = cursor_y - 24

    # Bokføringsforskriften § 5-1-1 nr. 6: when billing in foreign currency,
    # output VAT must be explicitly restated in NOK alongside the rate used.
    if currency != "NOK":
        nok = nok_restatement(document, computed)
        if nok is not None:
            page.line(MARGIN, y + 10, right, width=0.4, grey=0.8)
            page.text(MARGIN, y, labels["nok_vat_heading"], size=8.5, bold=True)
            y -= 12
            rate_date = getattr(document, "exchange_rate_date", None)
            rate_suffix = (
                f" ({labels['rate_date'].lower()} {rate_date.isoformat()})"
                if rate_date is not None
                else ""
            )
            page.text(
                MARGIN,
                y,
                f"{labels['exchange_rate']}: 1 {currency} = {_format_rate(nok.exchange_rate)} NOK"
                f"{rate_suffix}",
                size=7.5,
            )
            y -= 12
            for sub_fx, sub_nok in zip(computed.subtotals, nok.subtotals, strict=True):
                page.text(
                    MARGIN,
                    y,
                    _subtotal_label(sub_fx.category, sub_fx.percent, lang=lang),
                    size=8,
                )
                basis_text = (
                    f"NOK {_kroner(sub_nok.taxable_amount_nok)}"
                    if lang == "en"
                    else f"{_kroner(sub_nok.taxable_amount_nok)} kr"
                )
                vat_text = (
                    f"NOK {_kroner(sub_nok.tax_amount_nok)}"
                    if lang == "en"
                    else f"{_kroner(sub_nok.tax_amount_nok)} kr"
                )
                page.right(COLUMNS["price"], y, basis_text, size=8)
                page.right(right, y, vat_text, size=8)
                y -= 11
            nok_vat_str = (
                f"NOK {_kroner(nok.tax_total_nok)}"
                if lang == "en"
                else f"{_kroner(nok.tax_total_nok)} kr"
            )
            nok_gross_str = (
                f"NOK {_kroner(nok.payable_nok)}"
                if lang == "en"
                else f"{_kroner(nok.payable_nok)} kr"
            )
            page.text(MARGIN, y, labels["nok_vat_total"], size=8.5, bold=True)
            page.right(COLUMNS["price"], y, nok_vat_str, size=8.5, bold=True)
            page.right(right, y, f"{labels['nok_gross_total']}: {nok_gross_str}", size=8.5)
            y -= 18

    if show_vat:
        for reason in _exemption_reasons(computed):
            page.text(MARGIN, y, reason, size=7.5)
            y -= 10

    display_note_lines = _note_lines(document) if note_lines is None else list(note_lines)
    if display_note_lines:
        y -= 6
        for index, line in enumerate(display_note_lines):
            if index:
                y -= 11
            if line:
                page.text(MARGIN, y, line, size=8.5)
        y -= 12

    if not document.is_credit_note:
        payment = []
        if document.seller_bank_account:
            payment.append(f"{labels['account']} {document.seller_bank_account}")
        if document.payment_reference:
            payment.append(f"{labels['kid']} {document.payment_reference}")
        if document.due_date is not None:
            payment.append(f"{labels['due']} {document.due_date.isoformat()}")
        if payment:
            y -= 6
            page.text(MARGIN, y, "   ".join(payment), size=9, bold=True)
            y -= 13
        intl_payment = []
        seller_iban = getattr(document, "seller_iban", None)
        seller_bic = getattr(document, "seller_bic", None)
        if seller_iban:
            intl_payment.append(f"{labels['iban']} {format_iban(seller_iban)}")
        if seller_bic:
            intl_payment.append(f"{labels['bic']} {seller_bic}")
        if intl_payment:
            page.text(MARGIN, y, "   ".join(intl_payment), size=8.5, bold=True)
            y -= 12

    att_lines = _attachment_lines(document, attachment_names)
    if att_lines:
        y -= 4
        for index, line in enumerate(att_lines):
            if index:
                y -= 10
            page.text(MARGIN, y, line, size=8.0)


def _attachment_lines(document: SalesDocument, attachment_names: Sequence[str]) -> list[str]:
    names = [name.strip() for name in attachment_names if name and name.strip()]
    if not names:
        return []
    labels = _labels(document)
    return wrap(f"{labels['attachments']}: {', '.join(names)}", 8.0, PAGE_WIDTH - 2 * MARGIN)


def _note_lines(document: SalesDocument) -> list[str]:
    if not document.note:
        return []
    return wrap(document.note, 8.5, PAGE_WIDTH - 2 * MARGIN, preserve_blank_lines=True)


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
    """The stated reason behind every zero-rated group, deduplicated in order."""
    seen: list[str] = []
    for subtotal in computed.subtotals:
        if subtotal.reason and subtotal.reason not in seen:
            seen.append(subtotal.reason)
    return seen


def _foot_height(
    document: SalesDocument,
    computed: DocumentTotals,
    *,
    attachment_names: Sequence[str] = (),
    inline_note_line_count: int | None = None,
) -> float:
    """How much vertical room the foot needs so lines never collide with totals."""
    note_count = (
        len(_note_lines(document)) if inline_note_line_count is None else inline_note_line_count
    )
    extra_note_lines = max(0, note_count - 1)
    discount_rows = 28 if computed.allowance_total > ZERO else 0
    nok_block = 0
    if _currency(document) != "NOK" and nok_restatement(document, computed) is not None:
        nok_block = 52 + 11 * len(computed.subtotals)
    intl_payment = (
        16
        if not document.is_credit_note
        and (getattr(document, "seller_iban", None) or getattr(document, "seller_bic", None))
        else 0
    )
    att_lines = _attachment_lines(document, attachment_names)
    att_block = (14 + 10 * len(att_lines)) if att_lines else 0
    return (
        150
        + discount_rows
        + nok_block
        + intl_payment
        + att_block
        + 12 * len(computed.subtotals)
        + 10 * len(_exemption_reasons(computed))
        + 11 * extra_note_lines
    )


def _row_height(line: SalesDocumentLine) -> float:
    """How much vertical room one line needs, discount note included."""
    return 14 + (10 if line.discount_rate > ZERO else 0)


_NOTE_PAGE_LINE_STEP = 11.5
_NOTE_PAGE_BLANK_STEP = 7.0
_NOTE_PAGE_TOP_OFFSET = 84.0
_NOTE_PAGE_FLOOR = MARGIN + 6.0


def _continuation_header(
    page: _Page,
    document: SalesDocument,
    *,
    page_no: int,
    page_count: int,
    is_first_notes_page: bool,
) -> float:
    """Compact header for overflow note pages so maximum vertical space stays available."""
    labels = _labels(document)
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    title = labels["credit_note"] if document.is_credit_note else labels["invoice"]
    page.text(MARGIN, top - 4, document.seller_name, size=12, bold=True)
    if document.seller_orgnr:
        suffix = " MVA" if document.seller_vat_registered else ""
        page.text(MARGIN, top - 18, f"Org.nr. {document.seller_orgnr}{suffix}", size=8)

    page.right(right, top - 4, title, size=13, bold=True)
    number_label = labels["credit_number"] if document.is_credit_note else labels["number"]
    number_value = document.document_number or labels["draft"]
    page.right(right - 90, top - 19, number_label, size=8.5)
    page.right(right, top - 19, number_value, size=8.5, bold=True)
    page.right(right - 90, top - 30, labels["page"], size=8.5)
    page.right(right, top - 30, f"{page_no} {labels['page_sep']} {page_count}", size=8.5)

    page.line(MARGIN, top - 42, right)
    heading = labels["notes_heading"] if is_first_notes_page else labels["notes_continued_heading"]
    page.text(MARGIN, top - 62, heading, size=10.5, bold=True)
    page.line(MARGIN, top - 68, right, width=0.4, grey=0.82)
    return top - _NOTE_PAGE_TOP_OFFSET


def _paginate_notes(note_lines: Sequence[str]) -> list[list[str]]:
    """Split overflow note lines across continuation pages cleanly."""
    start_y = PAGE_HEIGHT - MARGIN - _NOTE_PAGE_TOP_OFFSET
    pages: list[list[str]] = []
    current: list[str] = []
    y = start_y

    for line in note_lines:
        if not current and not line:
            # Never start a continuation page with a leading blank line.
            continue
        step = _NOTE_PAGE_LINE_STEP if line else _NOTE_PAGE_BLANK_STEP
        if current and y - step < _NOTE_PAGE_FLOOR:
            while current and not current[-1]:
                current.pop()
            if current:
                pages.append(current)
            current = []
            y = start_y
            if not line:
                continue
        current.append(line)
        y -= step

    while current and not current[-1]:
        current.pop()
    if current:
        pages.append(current)
    return pages


@dataclass(frozen=True)
class _LayoutPlan:
    line_chunks: list[list[SalesDocumentLine]]
    note_pages: list[list[str]]
    foot_height: float
    overflow_notes: bool


def _plan_layout(
    document: SalesDocument,
    computed: DocumentTotals,
    *,
    logo: LogoImage | None = None,
    attachment_names: Sequence[str] = (),
) -> _LayoutPlan:
    """Paginate line items and decide whether notes stay inline or flow onto page 2+.

    Totals and payment details stay anchored on the final line-item page. If the
    wrapped note fits in the remaining vertical space above the bottom margin,
    it renders inline above the payment line; otherwise the final line-item page
    carries a short 'see page N' pointer and the full notes flow across dedicated
    continuation pages without ever pushing payment info off page 1 or clipping.
    """
    probe = _Page()
    start = _table_head(
        probe, document, _header(probe, document, page_no=1, page_count=2, logo=logo)
    )
    all_note_lines = _note_lines(document)
    base_foot_height = _foot_height(
        document,
        computed,
        attachment_names=attachment_names,
        inline_note_line_count=1 if all_note_lines else 0,
    )
    full_foot_height = _foot_height(
        document,
        computed,
        attachment_names=attachment_names,
        inline_note_line_count=len(all_note_lines),
    )
    line_floor = MARGIN + 24
    foot_floor = MARGIN + base_foot_height

    line_chunks: list[list[SalesDocumentLine]] = [[]]
    y = start
    remaining = list(document.lines)
    while remaining:
        line = remaining[0]
        height = _row_height(line)
        floor = foot_floor if len(remaining) == 1 else line_floor
        if y - height < floor and line_chunks[-1]:
            line_chunks.append([])
            y = start
            continue
        line_chunks[-1].append(line)
        remaining.pop(0)
        y -= height

    if y - base_foot_height < MARGIN and line_chunks[-1]:
        line_chunks.append([])
        y = start

    # Keep short notes inline on the invoice page; move long notes to page 2+
    # whenever they would not fit cleanly alongside totals and payment details.
    if all_note_lines and y - full_foot_height < MARGIN:
        return _LayoutPlan(
            line_chunks=line_chunks,
            note_pages=_paginate_notes(all_note_lines),
            foot_height=base_foot_height,
            overflow_notes=True,
        )

    return _LayoutPlan(
        line_chunks=line_chunks,
        note_pages=[],
        foot_height=full_foot_height,
        overflow_notes=False,
    )


def _paginate(
    document: SalesDocument,
    computed: DocumentTotals,
    *,
    logo: LogoImage | None = None,
    attachment_names: Sequence[str] = (),
) -> list[list[SalesDocumentLine]]:
    """Split lines across pages so total page count is known before drawing page 1."""
    return _plan_layout(
        document, computed, logo=logo, attachment_names=attachment_names
    ).line_chunks


def render(
    document: SalesDocument,
    *,
    logo: LogoImage | None = None,
    attachment_names: Sequence[str] = (),
) -> bytes:
    """``document`` as PDF bytes, optionally with an embedded company logo.

    Works on a draft as well as an issued document: a draft simply prints
    "utkast" (or "draft" in English) where the number goes.
    """
    computed = totals(document)
    lang = _lang(document)
    labels = _labels(document)
    plan = _plan_layout(document, computed, logo=logo, attachment_names=attachment_names)
    total_pages = len(plan.line_chunks) + len(plan.note_pages)
    pages: list[_Page] = []

    for index, chunk in enumerate(plan.line_chunks):
        page = _Page()
        pages.append(page)
        y = _table_head(
            page,
            document,
            _header(page, document, page_no=index + 1, page_count=total_pages, logo=logo),
        )
        for line in chunk:
            description = truncate(line.description, 9, COLUMNS["quantity"] - MARGIN - 34)
            unit_text = truncate(unit_label(line.unit_code, lang=lang, compact=True), 9, 48)
            page.text(COLUMNS["description"], y, description, size=9)
            page.right(COLUMNS["quantity"], y, _quantity(line.quantity), size=9)
            page.text(COLUMNS["unit"], y, unit_text, size=9)
            page.right(COLUMNS["price"], y, _kroner(line.unit_price), size=9)
            if not document.seller_is_private:
                page.right(COLUMNS["vat"], y, _vat_label(document, line.tax_rate), size=9)
            page.right(COLUMNS["amount"], y, _kroner(line.net_amount), size=9)
            y -= 14
            if line.discount_rate > ZERO:
                page.text(
                    COLUMNS["description"] + 8,
                    y + 3,
                    f"{labels['line_discount']} {percent(line.discount_rate)} %",
                    size=7.5,
                )
                y -= 10
        if index == len(plan.line_chunks) - 1:
            foot_note_lines = (
                [labels["notes_see_page"].format(page=len(plan.line_chunks) + 1)]
                if plan.overflow_notes
                else _note_lines(document)
            )
            _foot(
                page,
                document,
                computed,
                min(y, MARGIN + plan.foot_height),
                attachment_names=attachment_names,
                note_lines=foot_note_lines,
            )

    for note_index, note_chunk in enumerate(plan.note_pages):
        page = _Page()
        pages.append(page)
        page_no = len(plan.line_chunks) + note_index + 1
        y = _continuation_header(
            page,
            document,
            page_no=page_no,
            page_count=total_pages,
            is_first_notes_page=note_index == 0,
        )
        for note_line in note_chunk:
            if note_line:
                page.text(MARGIN, y, note_line, size=8.5)
                y -= _NOTE_PAGE_LINE_STEP
            else:
                y -= _NOTE_PAGE_BLANK_STEP

    return _build_pdf(pages, logo=logo)


def _vat_label(document: SalesDocument, rate: Decimal) -> str:
    """The rate as it appears in the line's VAT column."""
    if document.reverse_charge:
        return _labels(document)["reverse_charge_short"]
    return f"{percent(rate)} %"


def filename_for(document: SalesDocument) -> str:
    """What the archived and downloaded file is called."""
    if _lang(document) == "en":
        kind = "credit-note" if document.document_type is DocumentType.KREDITNOTA else "invoice"
        return f"{kind}-{document.document_number or 'draft'}.pdf"
    kind = "kreditnota" if document.document_type is DocumentType.KREDITNOTA else "faktura"
    return f"{kind}-{document.document_number or 'utkast'}.pdf"
