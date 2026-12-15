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
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.core.formatting import format_kroner
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.compliance import describe_markings
from myntos.domain.faktura.logo import LogoLayout
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PDF_STYLE,
    DocumentType,
    InvoiceStatus,
    PdfStyle,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import (
    DocumentTotals,
    effective_exchange_rate,
    line_net,
    nok_restatement,
    totals,
)
from myntos.domain.faktura.vat import VatCategory, percent
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.country import country_name
from myntos.domain.ledger.posting import ZERO, quantize_money

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage
    from myntos.domain.ledger.models import Company

# A4 in PostScript points.
PAGE_WIDTH = 595
PAGE_HEIGHT = 842
MARGIN = 48

REGULAR = "F1"
BOLD = "F2"

# Max drawn logo box in the top-left header, in PostScript points.
_LOGO_MAX_WIDTH = 132.0
_LOGO_MAX_HEIGHT = 36.0
# Larger box when only the logo stands at the top (``compact_name`` layout),
# still clamped against the right-hand title/meta column. The legal seller name
# moves to a quiet page footer below ``MARGIN``.
_LOGO_COMPACT_MAX_WIDTH = 175.0
_LOGO_COMPACT_MAX_HEIGHT = 44.0
_COMPACT_FOOTER_SIZE = 7.5
_COMPACT_FOOTER_LEADING = 9.5
_COMPACT_FOOTER_BASE = 20.0

# Helvetica advance widths, in 1/1000 em, for the printable ASCII range. Used to
# right-align amounts and to truncate descriptions to their column. Helvetica-Bold
# differs on letters but *not* on digits, space, comma or period -- every character
# a right-aligned amount is made of -- so this table serves bold amounts too.
# Bold *words* that must fit a width (the seller's name beside the logo) are
# measured with ``_ASCII_WIDTHS_BOLD`` below instead.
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
# Helvetica-Bold, from the same AFM metrics. Up to ten per cent wider than the
# regular cut on lowercase, which is the difference between a name that fits
# beside the logo and one that runs into the invoice title.
_ASCII_WIDTHS_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)
_EXTRA_WIDTHS_BOLD = {
    "æ": 889, "ø": 611, "å": 556, "Æ": 1000, "Ø": 778, "Å": 722,
    "é": 556, "è": 556, "ü": 611, "ä": 556, "ö": 611, "§": 556,
    "²": 333, "³": 333, "\u2013": 556, "\u2014": 1000,
}
# fmt: on
_FALLBACK_WIDTH = 556
_FALLBACK_WIDTH_BOLD = 611

# Times-Roman / Times-Bold advance widths (Adobe Base-14 AFM, 1/1000 em),
# used by the ``klassisk`` serif invoice style so right-aligned numbers and
# wrapped lines measure identically to what PDF readers draw.
# fmt: off
_TIMES_ASCII_WIDTHS = (
    250, 333, 408, 500, 500, 833, 778, 180, 333, 333, 500, 564, 250, 333, 250, 278,
    500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 278, 278, 564, 564, 564, 444,
    921, 722, 667, 667, 722, 611, 556, 722, 722, 333, 389, 722, 611, 889, 722, 722,
    556, 722, 667, 556, 611, 722, 722, 944, 722, 722, 611, 333, 278, 333, 469, 500,
    333, 444, 500, 444, 500, 444, 333, 500, 500, 278, 278, 500, 278, 778, 500, 500,
    500, 500, 333, 389, 278, 500, 500, 722, 500, 500, 444, 480, 200, 480, 541,
)
_TIMES_EXTRA_WIDTHS = {
    "æ": 667, "ø": 500, "å": 444, "Æ": 889, "Ø": 722, "Å": 722,
    "é": 444, "è": 444, "ü": 500, "ä": 444, "ö": 500, "§": 500,
    "²": 300, "³": 300, "\u2013": 500, "\u2014": 1000, "\u2026": 1000,
}
_TIMES_ASCII_WIDTHS_BOLD = (
    250, 333, 555, 500, 500, 1000, 833, 278, 333, 333, 500, 570, 250, 333, 250, 278,
    500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 333, 333, 570, 570, 570, 500,
    930, 722, 667, 722, 722, 667, 611, 778, 778, 389, 500, 778, 667, 944, 722, 778,
    611, 778, 722, 556, 667, 722, 722, 1000, 722, 722, 667, 333, 278, 333, 581, 500,
    333, 500, 556, 444, 556, 444, 333, 500, 556, 278, 333, 556, 278, 833, 556, 500,
    556, 556, 444, 389, 333, 556, 500, 722, 500, 500, 444, 394, 220, 394, 520,
)
_TIMES_EXTRA_WIDTHS_BOLD = {
    "æ": 722, "ø": 500, "å": 500, "Æ": 1000, "Ø": 778, "Å": 722,
    "é": 444, "è": 444, "ü": 556, "ä": 500, "ö": 500, "§": 500,
    "²": 300, "³": 300, "\u2013": 500, "\u2014": 1000, "\u2026": 1000,
}
# fmt: on
_TIMES_FALLBACK_WIDTH = 500
_TIMES_FALLBACK_WIDTH_BOLD = 556

_Rgb = tuple[float, float, float]


@dataclass(frozen=True)
class _StyleSpec:
    """Visual parameters for one of the five invoice PDF looks."""

    preset: PdfStyle
    serif: bool = False
    top_bar_height: float = 0.0
    top_bar_rgb: _Rgb | None = None
    title_size: float = 15.0
    title_rgb: _Rgb | None = None
    title_spaced: bool = False
    ink_rgb: _Rgb | None = None
    muted_rgb: _Rgb | None = None
    accent_rgb: _Rgb | None = None
    rule_rgb: _Rgb | None = None
    rule_grey: float = 0.75
    rule_width: float = 0.5
    header_divider: str = "none"  # "none" | "double" | "accent" | "hairline"
    meta_box_fill: _Rgb | None = None
    meta_box_stroke: _Rgb | None = None
    table_head_fill: _Rgb | None = None
    table_head_text_rgb: _Rgb | None = None
    table_head_top_rule: bool = False
    table_head_bottom_rgb: _Rgb | None = None
    table_head_bottom_width: float = 0.5
    row_step: float = 14.0
    row_zebra_fill: _Rgb | None = None
    row_hairline_rgb: _Rgb | None = None
    total_box_fill: _Rgb | None = None
    total_box_stroke: _Rgb | None = None
    total_text_rgb: _Rgb | None = None
    total_double_underline: bool = False
    payment_style: str = "inline"  # "inline" | "card" | "minimal" | "framed_card"
    payment_card_fill: _Rgb | None = None
    payment_card_stroke: _Rgb | None = None
    payment_card_top_rgb: _Rgb | None = None


_STYLE_SPECS: dict[PdfStyle, _StyleSpec] = {
    PdfStyle.STANDARD: _StyleSpec(preset=PdfStyle.STANDARD),
    PdfStyle.MODERNE: _StyleSpec(
        preset=PdfStyle.MODERNE,
        top_bar_height=7.0,
        top_bar_rgb=(0.043, 0.478, 0.380),
        title_size=16.5,
        title_rgb=(0.043, 0.478, 0.380),
        ink_rgb=(0.063, 0.125, 0.110),
        muted_rgb=(0.320, 0.400, 0.380),
        accent_rgb=(0.043, 0.478, 0.380),
        rule_rgb=(0.790, 0.855, 0.835),
        header_divider="hairline",
        meta_box_fill=(0.945, 0.969, 0.961),
        meta_box_stroke=(0.820, 0.885, 0.865),
        table_head_fill=(0.914, 0.953, 0.937),
        table_head_text_rgb=(0.063, 0.125, 0.110),
        table_head_bottom_rgb=(0.043, 0.478, 0.380),
        table_head_bottom_width=1.0,
        row_step=15.0,
        row_hairline_rgb=(0.900, 0.935, 0.922),
        total_box_fill=(0.914, 0.953, 0.937),
        total_box_stroke=(0.043, 0.478, 0.380),
        total_text_rgb=(0.043, 0.478, 0.380),
        payment_style="card",
        payment_card_fill=(0.945, 0.969, 0.961),
        payment_card_stroke=(0.820, 0.885, 0.865),
    ),
    PdfStyle.KLASSISK: _StyleSpec(
        preset=PdfStyle.KLASSISK,
        serif=True,
        title_size=17.0,
        title_rgb=(0.110, 0.120, 0.120),
        ink_rgb=(0.110, 0.120, 0.120),
        muted_rgb=(0.380, 0.390, 0.380),
        accent_rgb=(0.180, 0.190, 0.190),
        rule_rgb=(0.680, 0.690, 0.680),
        header_divider="double",
        table_head_top_rule=True,
        table_head_bottom_rgb=(0.180, 0.190, 0.190),
        table_head_bottom_width=0.9,
        row_step=14.5,
        total_double_underline=True,
        payment_style="inline",
    ),
    PdfStyle.MINIMALISTISK: _StyleSpec(
        preset=PdfStyle.MINIMALISTISK,
        title_size=12.5,
        title_rgb=(0.150, 0.160, 0.160),
        title_spaced=True,
        ink_rgb=(0.130, 0.140, 0.140),
        muted_rgb=(0.480, 0.500, 0.500),
        accent_rgb=(0.400, 0.420, 0.420),
        rule_rgb=(0.860, 0.870, 0.870),
        rule_width=0.4,
        header_divider="hairline",
        table_head_text_rgb=(0.460, 0.480, 0.480),
        table_head_bottom_rgb=(0.840, 0.850, 0.850),
        table_head_bottom_width=0.4,
        row_step=16.0,
        payment_style="minimal",
    ),
    PdfStyle.KONTRAST: _StyleSpec(
        preset=PdfStyle.KONTRAST,
        top_bar_height=8.0,
        top_bar_rgb=(0.106, 0.180, 0.294),
        title_size=17.0,
        title_rgb=(0.106, 0.180, 0.294),
        ink_rgb=(0.090, 0.120, 0.170),
        muted_rgb=(0.360, 0.420, 0.500),
        accent_rgb=(0.106, 0.180, 0.294),
        rule_rgb=(0.760, 0.810, 0.870),
        header_divider="accent",
        table_head_fill=(0.106, 0.180, 0.294),
        table_head_text_rgb=(1.0, 1.0, 1.0),
        table_head_bottom_rgb=(0.106, 0.180, 0.294),
        table_head_bottom_width=0.5,
        row_step=16.0,
        row_zebra_fill=(0.957, 0.969, 0.984),
        total_box_fill=(0.106, 0.180, 0.294),
        total_box_stroke=(0.106, 0.180, 0.294),
        total_text_rgb=(1.0, 1.0, 1.0),
        payment_style="framed_card",
        payment_card_fill=(0.957, 0.969, 0.984),
        payment_card_stroke=(0.720, 0.780, 0.855),
        payment_card_top_rgb=(0.106, 0.180, 0.294),
    ),
}


def _style_of(document: SalesDocument, style: PdfStyle | str | None = None) -> _StyleSpec:
    raw = style if style is not None else getattr(document, "pdf_style", None) or DEFAULT_PDF_STYLE
    if isinstance(raw, PdfStyle):
        return _STYLE_SPECS.get(raw, _STYLE_SPECS[PdfStyle.STANDARD])
    if isinstance(raw, str):
        try:
            return _STYLE_SPECS[PdfStyle(raw.strip().lower())]
        except ValueError:
            return _STYLE_SPECS[PdfStyle.STANDARD]
    return _STYLE_SPECS[PdfStyle.STANDARD]


# The masthead when the company has a logo: the logo, a thin rule, and the name
# beside it in a smaller size. The name used to stand under the logo at full
# letterhead size, which read as two letterheads stacked, and a customer took
# their logo off rather than send invoices that way (feedback, December 2026).
# The logo already says who is sending; the name stays because § 5-1-1 nr. 2
# asks for it, and because many logos are only a mark.
_MASTHEAD_NAME_SIZE = 12.0
_MASTHEAD_LEADING = 14.0
_MASTHEAD_GAP = 12.0  # on each side of the rule
_MASTHEAD_RULE_WIDTH = 0.75
_MASTHEAD_RULE_GREY = 0.6
# Room kept between the name and the title and meta column on its right.
_MASTHEAD_CLEARANCE = 18.0
# Helvetica's cap height, in em. A line is centred on its capitals, which is
# where the eye puts its middle, and not on the full ascender-to-descender box.
_CAP_HEIGHT = 0.718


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
        "order_ref": "Bestillingsnr.",
        "sales_order_ref": "Vårt tilbud/ordre",
        "project_ref": "Prosjekt",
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
        "payment_heading": "Betalingsinformasjon",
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
        "order_ref": "PO number",
        "sales_order_ref": "Our quote/order",
        "project_ref": "Project",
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
        "payment_heading": "Payment details",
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


def _char_width(character: str, *, bold: bool = False, serif: bool = False) -> int:
    code = ord(character)
    if serif:
        if 32 <= code <= 126:
            return (_TIMES_ASCII_WIDTHS_BOLD if bold else _TIMES_ASCII_WIDTHS)[code - 32]
        if bold:
            return _TIMES_EXTRA_WIDTHS_BOLD.get(character, _TIMES_FALLBACK_WIDTH_BOLD)
        return _TIMES_EXTRA_WIDTHS.get(character, _TIMES_FALLBACK_WIDTH)
    if 32 <= code <= 126:
        return (_ASCII_WIDTHS_BOLD if bold else _ASCII_WIDTHS)[code - 32]
    if bold:
        return _EXTRA_WIDTHS_BOLD.get(character, _FALLBACK_WIDTH_BOLD)
    return _EXTRA_WIDTHS.get(character, _FALLBACK_WIDTH)


def text_width(text: str, size: float, *, bold: bool = False, serif: bool = False) -> float:
    """How wide ``text`` renders at ``size`` points."""
    return sum(_char_width(character, bold=bold, serif=serif) for character in text) * size / 1000


def truncate(text: str, size: float, limit: float, *, serif: bool = False) -> str:
    """``text`` shortened with an ellipsis until it fits ``limit`` points."""
    if text_width(text, size, serif=serif) <= limit:
        return text
    ellipsis = "…"
    while text and text_width(text + ellipsis, size, serif=serif) > limit:
        text = text[:-1]
    return text.rstrip() + ellipsis


def _split_token(
    token: str, size: float, limit: float, *, bold: bool = False, serif: bool = False
) -> list[str]:
    """Break a single whitespace-free token that is wider than ``limit``.

    Prefers breaking after a hyphen or slash -- Norwegian cost-centre and project
    references often carry no spaces -- and falls back to a character cut so
    nothing is dropped or overruns its column.
    """
    chunks: list[str] = []
    while token and text_width(token, size, bold=bold, serif=serif) > limit:
        end = 1
        while (
            end < len(token) and text_width(token[: end + 1], size, bold=bold, serif=serif) <= limit
        ):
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
    bold: bool = False,
    serif: bool = False,
) -> list[str]:
    """Break ``text`` into lines that each fit within ``limit`` points.

    Used instead of :func:`truncate` where every character matters: a cut-off
    buyer reference, order number or free-text note drops information the
    customer was meant to read or route the invoice by.

    When ``preserve_blank_lines`` is true, intentional empty lines separating
    paragraphs or sections are kept as single ``""`` markers (stripping leading,
    trailing, and consecutive blank lines). ``bold`` measures in the bold cut
    and ``serif`` switches to Times metrics for the classic invoice style.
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
            if text_width(candidate, size, bold=bold, serif=serif) <= limit:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            if text_width(word, size, bold=bold, serif=serif) <= limit:
                current = word
            else:
                parts = _split_token(word, size, limit, bold=bold, serif=serif)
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


def _rgb_bytes(rgb: _Rgb) -> bytes:
    return b"%s %s %s" % (_number(rgb[0]), _number(rgb[1]), _number(rgb[2]))


@dataclass
class _Page:
    """One page's content stream, built as a list of operators."""

    operators: list[bytes] = field(default_factory=list)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 9,
        bold: bool = False,
        grey: float = 0.0,
        rgb: _Rgb | None = None,
    ) -> None:
        if not value:
            return
        body = b"BT /%s %s Tf 1 0 0 1 %s %s Tm %s Tj ET" % (
            (BOLD if bold else REGULAR).encode("ascii"),
            _number(size),
            _number(x),
            _number(y),
            _pdf_string(value),
        )
        if rgb is not None:
            self.operators.append(b"q %s rg %s Q" % (_rgb_bytes(rgb), body))
        elif grey > 0.0:
            self.operators.append(b"q %s g %s Q" % (_number(grey), body))
        else:
            self.operators.append(body)

    def right(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 9,
        bold: bool = False,
        grey: float = 0.0,
        rgb: _Rgb | None = None,
        serif: bool = False,
    ) -> None:
        """Draw ``value`` ending at ``x`` so numeric columns align cleanly."""
        self.text(
            x - text_width(value, size, bold=bold, serif=serif),
            y,
            value,
            size=size,
            bold=bold,
            grey=grey,
            rgb=rgb,
        )

    def line(
        self,
        x1: float,
        y: float,
        x2: float,
        *,
        width: float = 0.5,
        grey: float = 0.75,
        rgb: _Rgb | None = None,
    ) -> None:
        stroke = b"%s RG" % _rgb_bytes(rgb) if rgb is not None else b"%s G" % _number(grey)
        self.operators.append(
            b"q %s %s w %s %s m %s %s l S Q"
            % (stroke, _number(width), _number(x1), _number(y), _number(x2), _number(y))
        )

    def vline(
        self,
        x: float,
        y1: float,
        y2: float,
        *,
        width: float = 0.5,
        grey: float = 0.75,
        rgb: _Rgb | None = None,
    ) -> None:
        stroke = b"%s RG" % _rgb_bytes(rgb) if rgb is not None else b"%s G" % _number(grey)
        self.operators.append(
            b"q %s %s w %s %s m %s %s l S Q"
            % (stroke, _number(width), _number(x), _number(y1), _number(x), _number(y2))
        )

    def rect(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        *,
        fill_rgb: _Rgb | None = None,
        stroke_rgb: _Rgb | None = None,
        line_width: float = 0.5,
    ) -> None:
        """Draw a filled and/or stroked rectangle with lower-left corner ``(x, y)``."""
        if fill_rgb is None and stroke_rgb is None:
            return
        parts: list[bytes] = [b"q"]
        if fill_rgb is not None:
            parts.append(b"%s rg" % _rgb_bytes(fill_rgb))
        if stroke_rgb is not None:
            parts.append(b"%s RG %s w" % (_rgb_bytes(stroke_rgb), _number(line_width)))
        paint = (
            b"B"
            if (fill_rgb is not None and stroke_rgb is not None)
            else (b"f" if fill_rgb is not None else b"S")
        )
        parts.append(
            b"%s %s %s %s re %s Q"
            % (_number(x), _number(y), _number(width), _number(height), paint)
        )
        self.operators.append(b" ".join(parts))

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


def _pdf_logo(logo: LogoImage | None) -> LogoImage | None:
    """Drop a logo when layout is ``none`` so no unused image XObject is embedded."""
    if logo is None or logo.layout is LogoLayout.NONE:
        return None
    return logo


def _logo_box(
    logo: LogoImage,
    *,
    max_width: float = _LOGO_MAX_WIDTH,
    max_height: float = _LOGO_MAX_HEIGHT,
) -> tuple[float, float]:
    """Scale logo pixel dimensions to fit inside ``max_width x max_height`` pt."""
    scale = min(max_width / logo.width_px, max_height / logo.height_px, 1.0)
    return logo.width_px * scale, logo.height_px * scale


def right_column_left(
    *,
    title: str,
    title_size: float,
    label_right: float,
    labels: Iterable[str],
    serif: bool = False,
) -> float:
    """Where a header's right-hand column starts: its bold title and its 8.5 pt labels.

    The masthead keeps the seller's name left of this. Both stand on the top
    lines of the page, beside the logo, so either can be what the name meets.
    """
    title_left = PAGE_WIDTH - MARGIN - text_width(title, title_size, bold=True, serif=serif)
    widest_label = max((text_width(label, 8.5, serif=serif) for label in labels), default=0.0)
    return min(title_left, label_right - widest_label)


def masthead(
    page: _Page,
    name: str,
    *,
    logo: LogoImage | None,
    size: float,
    clear_of: float,
    serif: bool = False,
    ink_rgb: _Rgb | None = None,
    rule_rgb: _Rgb | None = None,
) -> float:
    """Draw the seller's name and optional logo using ``logo.layout``. Returns the address's y.

    Without a logo (or with ``LogoLayout.NONE``) the name is the
    letterhead: ``size`` points on the top line, as it always was. Otherwise:

    - ``side_by_side``: logo, thin vertical rule, and smaller 12 pt bold name
      centred beside it, wrapped before ``clear_of``.
    - ``stacked``: logo on top and full-size ``size`` pt bold name underneath,
      wrapped before ``clear_of``.
    - ``compact_name``: only the larger logo stands at the top-left (ideal for
      wordmark logos that already include the company name), while the full
      legal name is printed in a quiet footer at the bottom of the page.

    Every variant prints the full legal seller name (never truncated), because
    bokføringsforskriften § 5-1-1 nr. 2 requires it.
    """
    top = PAGE_HEIGHT - MARGIN
    active_logo = _pdf_logo(logo)
    if active_logo is None:
        page.text(MARGIN, top - 4, name, size=size, bold=True, rgb=ink_rgb)
        return top - 22

    if active_logo.layout is LogoLayout.STACKED:
        draw_w, draw_h = _logo_box(active_logo)
        page.image(MARGIN, top - draw_h, draw_w, draw_h)
        limit = max(120.0, clear_of - _MASTHEAD_CLEARANCE - MARGIN)
        lines = wrap(name, size, limit, bold=True, serif=serif) or [name]
        # Give ~9 pt of air below the logo box before the capital letters start.
        baseline = top - draw_h - 20
        leading = size + 3
        for line in lines:
            page.text(MARGIN, baseline, line, size=size, bold=True, rgb=ink_rgb)
            baseline -= leading
        return baseline

    if active_logo.layout is LogoLayout.COMPACT_NAME:
        max_w = min(
            _LOGO_COMPACT_MAX_WIDTH,
            max(_LOGO_MAX_WIDTH, clear_of - _MASTHEAD_CLEARANCE - MARGIN),
        )
        draw_w, draw_h = _logo_box(
            active_logo, max_width=max_w, max_height=_LOGO_COMPACT_MAX_HEIGHT
        )
        page.image(MARGIN, top - draw_h, draw_w, draw_h)
        footer_lines = wrap(name, _COMPACT_FOOTER_SIZE, PAGE_WIDTH - 2 * MARGIN, serif=serif) or [
            name
        ]
        footer_top = _COMPACT_FOOTER_BASE + (len(footer_lines) - 1) * _COMPACT_FOOTER_LEADING
        page.line(MARGIN, footer_top + 10, PAGE_WIDTH - MARGIN, width=0.4, grey=0.82, rgb=rule_rgb)
        footer_y = footer_top
        for line in footer_lines:
            page.text(MARGIN, footer_y, line, size=_COMPACT_FOOTER_SIZE, grey=0.35)
            footer_y -= _COMPACT_FOOTER_LEADING
        return top - draw_h - 16

    draw_w, draw_h = _logo_box(active_logo)
    rule_x = MARGIN + draw_w + _MASTHEAD_GAP
    name_x = rule_x + _MASTHEAD_RULE_WIDTH + _MASTHEAD_GAP
    limit = clear_of - _MASTHEAD_CLEARANCE - name_x
    lines = wrap(name, _MASTHEAD_NAME_SIZE, limit, bold=True, serif=serif) or [name]
    cap = _CAP_HEIGHT * _MASTHEAD_NAME_SIZE
    name_h = cap + (len(lines) - 1) * _MASTHEAD_LEADING
    # A short wide logo and a two-line name: the row is as tall as the taller
    # of the two, and the other is centred on it.
    row_h = max(draw_h, name_h)

    page.image(MARGIN, top - (row_h + draw_h) / 2, draw_w, draw_h)
    page.vline(
        rule_x + _MASTHEAD_RULE_WIDTH / 2,
        top,
        top - row_h,
        width=_MASTHEAD_RULE_WIDTH,
        grey=_MASTHEAD_RULE_GREY,
        rgb=rule_rgb,
    )
    baseline = top - (row_h - name_h) / 2 - cap
    for line in lines:
        page.text(name_x, baseline, line, size=_MASTHEAD_NAME_SIZE, bold=True, rgb=ink_rgb)
        baseline -= _MASTHEAD_LEADING
    return top - row_h - 18


def _build_pdf(pages: list[_Page], *, logo: LogoImage | None = None, serif: bool = False) -> bytes:
    """Assemble pages (and optional logo Image XObject) into a PDF file.

    Object numbering is fixed: 1 catalog, 2 page tree, 3 and 4 the two fonts,
    optionally 5 for the logo Image XObject, then a (page, contents) pair per
    page. Fixing it keeps xref construction a single pass.
    """
    logo = _pdf_logo(logo)
    objects: dict[int, bytes] = {}
    first_page_id = 6 if logo is not None else 5
    page_ids = [first_page_id + index * 2 for index in range(len(pages))]

    regular_font = b"/Times-Roman" if serif else b"/Helvetica"
    bold_font = b"/Times-Bold" if serif else b"/Helvetica-Bold"

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = b" ".join(b"%d 0 R" % page_id for page_id in page_ids)
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))
    objects[3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont %s /Encoding /WinAnsiEncoding >>" % regular_font
    )
    objects[4] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont %s /Encoding /WinAnsiEncoding >>" % bold_font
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


def _effective_kid(document: SalesDocument, labels: dict[str, str]) -> str | None:
    """Return the KID to print on the PDF, using ``utkast``/``draft`` for auto-KID drafts."""
    if document.is_credit_note:
        return None
    if document.payment_reference:
        return document.payment_reference
    if not document.is_issued and bool(getattr(document, "payment_reference_auto", False)):
        return labels["draft"]
    return None


def _display_title(raw: str, spec: _StyleSpec) -> str:
    if spec.title_spaced:
        return " ".join(raw)
    return raw


def _draw_rule(
    page: _Page,
    x1: float,
    y: float,
    x2: float,
    spec: _StyleSpec,
    *,
    width: float | None = None,
    rgb: _Rgb | None = None,
) -> None:
    page.line(
        x1,
        y,
        x2,
        width=spec.rule_width if width is None else width,
        grey=spec.rule_grey,
        rgb=spec.rule_rgb if rgb is None else rgb,
    )


def _header(
    page: _Page,
    document: SalesDocument,
    *,
    page_no: int,
    page_count: int,
    logo: LogoImage | None = None,
    spec: _StyleSpec | None = None,
) -> float:
    """The seller block, optional logo, title block and buyer block. Returns the next y."""
    active = spec or _style_of(document)
    serif = active.serif
    labels = _labels(document)
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    if active.top_bar_height > 0 and active.top_bar_rgb is not None:
        page.rect(
            0,
            PAGE_HEIGHT - active.top_bar_height,
            PAGE_WIDTH,
            active.top_bar_height,
            fill_rgb=active.top_bar_rgb,
        )

    raw_title = labels["credit_note"] if document.is_credit_note else labels["invoice"]
    title = _display_title(raw_title, active)
    page.right(
        right,
        top - 4,
        title,
        size=active.title_size,
        bold=True,
        rgb=active.title_rgb,
        serif=serif,
    )

    # The title block, right-aligned against the seller block. Built before the
    # seller block is drawn, because the name beside a logo must stop short of it.
    number_label = labels["credit_number"] if document.is_credit_note else labels["number"]
    meta: list[tuple[str, str]] = [(number_label, document.document_number or labels["draft"])]
    bold_meta_labels: set[str] = {number_label}

    if document.issue_date is not None:
        meta.append((labels["issue_date"], document.issue_date.isoformat()))
    elif not document.is_issued:
        meta.append((labels["issue_date"], labels["draft"]))
        bold_meta_labels.add(labels["issue_date"])

    if document.delivery_date is not None:
        meta.append((labels["delivery_date"], document.delivery_date.isoformat()))
    if document.due_date is not None and not document.is_credit_note:
        meta.append((labels["due_date"], document.due_date.isoformat()))

    kid_value = _effective_kid(document, labels)
    if kid_value is not None:
        meta.append((labels["kid"], kid_value))
        bold_meta_labels.add(labels["kid"])

    currency = _currency(document)
    if currency != "NOK":
        meta.append((labels["currency"], currency))
        rate = effective_exchange_rate(document)
        if rate is not None and rate > ZERO:
            meta.append((labels["exchange_rate"], _format_rate(rate)))
        elif not document.is_issued:
            meta.append((labels["exchange_rate"], labels["draft"]))
            bold_meta_labels.add(labels["exchange_rate"])
        rate_date = getattr(document, "exchange_rate_date", None)
        if rate_date is not None:
            meta.append((labels["rate_date"], rate_date.isoformat()))
    if page_count > 1:
        meta.append((labels["page"], f"{page_no} {labels['page_sep']} {page_count}"))

    clear_of = right_column_left(
        title=title,
        title_size=active.title_size,
        label_right=right - 90,
        labels=(m[0] for m in meta),
        serif=serif,
    )
    if active.meta_box_fill is not None:
        clear_of -= 10.0

    # Annotated: page geometry constants are ints, while text spacing yields floats.
    y: float = masthead(
        page,
        document.seller_name,
        logo=logo,
        size=15,
        clear_of=clear_of,
        serif=serif,
        ink_rgb=active.ink_rgb,
        rule_rgb=active.rule_rgb,
    )
    for value in (
        document.seller_address_line,
        " ".join(filter(None, (document.seller_postal_code, document.seller_city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5, rgb=active.ink_rgb)
            y -= 11

    # § 5-1-2: the orgnr, with "MVA" after it when the seller is registered.
    # Kept in Norwegian legal form regardless of document language. Omitted
    # cleanly for private individuals without an organisasjonsnummer.
    if document.seller_orgnr:
        suffix = " MVA" if document.seller_vat_registered else ""
        page.text(
            MARGIN, y, f"Org.nr. {document.seller_orgnr}{suffix}", size=8.5, rgb=active.ink_rgb
        )
        y -= 11
    for marking in describe_markings(document):
        if marking != "Kreditnota":
            page.text(MARGIN, y, marking, size=8.5, bold=True, rgb=active.ink_rgb)
            y -= 11

    meta_y: float = top - 24
    if active.meta_box_fill is not None and meta:
        widest_meta_label = max((text_width(lbl, 8.5, serif=serif) for lbl, _ in meta), default=0.0)
        box_left = right - 90 - widest_meta_label - 10.0
        box_top = meta_y + 9.5
        box_bottom = meta_y - (len(meta) - 1) * 12.0 - 7.0
        page.rect(
            box_left,
            box_bottom,
            (right + 6.0) - box_left,
            box_top - box_bottom,
            fill_rgb=active.meta_box_fill,
            stroke_rgb=active.meta_box_stroke,
            line_width=0.5,
        )
    for label, value in meta:
        page.right(right - 90, meta_y, label, size=8.5, rgb=active.muted_rgb, serif=serif)
        page.right(
            right,
            meta_y,
            value,
            size=8.5,
            bold=label in bold_meta_labels,
            rgb=active.ink_rgb,
            serif=serif,
        )
        meta_y -= 12

    if active.header_divider == "double":
        y = min(y, meta_y) - 8
        page.line(MARGIN, y, right, width=1.1, rgb=active.accent_rgb)
        page.line(MARGIN, y - 2.6, right, width=0.4, rgb=active.rule_rgb)
        y -= 16
    elif active.header_divider == "accent":
        y = min(y, meta_y) - 8
        page.line(MARGIN, y, right, width=1.4, rgb=active.accent_rgb)
        y -= 16
    elif active.header_divider == "hairline":
        y = min(y, meta_y) - 8
        _draw_rule(page, MARGIN, y, right, active, width=0.45)
        y -= 15
    else:
        y = min(y, meta_y) - 14

    bill_to_rgb = active.accent_rgb if active.preset is PdfStyle.MODERNE else active.muted_rgb
    bill_to_text = (
        labels["bill_to"].upper()
        if active.preset in {PdfStyle.MODERNE, PdfStyle.KONTRAST}
        else labels["bill_to"]
    )
    page.text(
        MARGIN,
        y,
        bill_to_text,
        size=7.5,
        bold=active.preset in {PdfStyle.MODERNE, PdfStyle.KONTRAST},
        rgb=bill_to_rgb,
    )
    y -= 13
    buyer_y = y
    page.text(MARGIN, y, document.buyer_name, size=10, bold=True, rgb=active.ink_rgb)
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
            page.text(MARGIN, y, value, size=8.5, rgb=active.ink_rgb)
            y -= 11

    details = []
    if document.buyer_reference:
        details.append((labels["buyer_ref"], document.buyer_reference))
    if document.order_reference:
        details.append((labels["order_ref"], document.order_reference))
    if document.sales_order_reference:
        details.append((labels["sales_order_ref"], document.sales_order_reference))
    if document.project_reference:
        details.append((labels["project_ref"], document.project_reference))
    if document.delivery_place:
        details.append((labels["delivery_place"], document.delivery_place))
    # Top-aligned with the buyer block so wrapped values grow downwards.
    detail_y = buyer_y
    for label, value in details:
        wrapped = wrap(value, 8.5, 130, serif=serif)
        if not wrapped:
            continue
        page.text(right - 200, detail_y, label, size=7.5, rgb=active.muted_rgb)
        for index, line in enumerate(wrapped):
            if index:
                detail_y -= 10.5
            page.right(right, detail_y, line, size=8.5, rgb=active.ink_rgb, serif=serif)
        detail_y -= 13

    bottom_gap = 20 if active.preset is PdfStyle.MINIMALISTISK else 16
    return min(y, detail_y) - bottom_gap


def _table_head(
    page: _Page, document: SalesDocument, y: float, *, spec: _StyleSpec | None = None
) -> float:
    active = spec or _style_of(document)
    serif = active.serif
    labels = _labels(document)
    currency = _currency(document)
    show_vat = not document.seller_is_private
    right = PAGE_WIDTH - MARGIN

    if active.table_head_fill is not None:
        band_bottom = y - 6.0
        band_height = 20.0
        page.rect(
            MARGIN - 4.0,
            band_bottom,
            (right + 4.0) - (MARGIN - 4.0),
            band_height,
            fill_rgb=active.table_head_fill,
        )
        text_y = band_bottom + 7.0
        text_rgb = active.table_head_text_rgb
        page.text(
            COLUMNS["description"], text_y, labels["col_desc"], size=7.5, bold=True, rgb=text_rgb
        )
        page.right(
            COLUMNS["quantity"],
            text_y,
            labels["col_qty"],
            size=7.5,
            bold=True,
            rgb=text_rgb,
            serif=serif,
        )
        page.text(COLUMNS["unit"], text_y, labels["col_unit"], size=7.5, bold=True, rgb=text_rgb)
        page.right(
            COLUMNS["price"],
            text_y,
            labels["col_price"],
            size=7.5,
            bold=True,
            rgb=text_rgb,
            serif=serif,
        )
        if show_vat:
            page.right(
                COLUMNS["vat"],
                text_y,
                labels["col_vat"],
                size=7.5,
                bold=True,
                rgb=text_rgb,
                serif=serif,
            )
        page.right(
            COLUMNS["amount"],
            text_y,
            f"{labels['col_amount_prefix']} {currency}",
            size=7.5,
            bold=True,
            rgb=text_rgb,
            serif=serif,
        )
        if active.table_head_bottom_rgb is not None and active.preset is PdfStyle.MODERNE:
            page.line(
                MARGIN - 4.0,
                band_bottom,
                right + 4.0,
                width=active.table_head_bottom_width,
                rgb=active.table_head_bottom_rgb,
            )
        return band_bottom - 15.0

    if active.table_head_top_rule:
        page.line(
            MARGIN,
            y + 11.0,
            right,
            width=active.table_head_bottom_width,
            rgb=active.table_head_bottom_rgb,
        )

    head_rgb = (
        active.table_head_text_rgb if active.table_head_text_rgb is not None else active.ink_rgb
    )
    page.text(COLUMNS["description"], y, labels["col_desc"], size=7.5, bold=True, rgb=head_rgb)
    page.right(
        COLUMNS["quantity"], y, labels["col_qty"], size=7.5, bold=True, rgb=head_rgb, serif=serif
    )
    page.text(COLUMNS["unit"], y, labels["col_unit"], size=7.5, bold=True, rgb=head_rgb)
    page.right(
        COLUMNS["price"], y, labels["col_price"], size=7.5, bold=True, rgb=head_rgb, serif=serif
    )
    if show_vat:
        page.right(
            COLUMNS["vat"], y, labels["col_vat"], size=7.5, bold=True, rgb=head_rgb, serif=serif
        )
    page.right(
        COLUMNS["amount"],
        y,
        f"{labels['col_amount_prefix']} {currency}",
        size=7.5,
        bold=True,
        rgb=head_rgb,
        serif=serif,
    )
    _draw_rule(
        page,
        MARGIN,
        y - 5,
        right,
        active,
        width=active.table_head_bottom_width,
        rgb=active.table_head_bottom_rgb,
    )
    if active.preset is PdfStyle.MINIMALISTISK:
        return y - 20
    return y - 17


def _draw_payment_block(
    page: _Page,
    document: SalesDocument,
    y: float,
    *,
    labels: dict[str, str],
    spec: _StyleSpec,
) -> float:
    """Render account number, KID (or draft placeholder), due date, and optional IBAN/BIC."""
    if document.is_credit_note:
        return y
    right = PAGE_WIDTH - MARGIN
    kid_value = _effective_kid(document, labels)
    seller_iban = getattr(document, "seller_iban", None)
    seller_bic = getattr(document, "seller_bic", None)

    columns: list[tuple[str, str]] = []
    if document.seller_bank_account:
        columns.append((labels["account"], document.seller_bank_account))
    if kid_value is not None:
        columns.append((labels["kid"], kid_value))
    if document.due_date is not None:
        columns.append((labels["due"], document.due_date.isoformat()))

    intl_columns: list[tuple[str, str]] = []
    if seller_iban:
        intl_columns.append((labels["iban"], format_iban(seller_iban)))
    if seller_bic:
        intl_columns.append((labels["bic"], seller_bic))

    if not columns and not intl_columns:
        return y

    if spec.payment_style in {"card", "framed_card"}:
        y -= 8
        card_height = 38.0 + (22.0 if intl_columns else 0.0)
        card_left = MARGIN - 4.0
        card_width = (right + 4.0) - card_left
        card_bottom = y - card_height + 10.0
        page.rect(
            card_left,
            card_bottom,
            card_width,
            card_height,
            fill_rgb=spec.payment_card_fill,
            stroke_rgb=spec.payment_card_stroke,
            line_width=0.6,
        )
        if spec.payment_style == "framed_card" and spec.payment_card_top_rgb is not None:
            page.rect(
                card_left,
                card_bottom + card_height - 2.5,
                card_width,
                2.5,
                fill_rgb=spec.payment_card_top_rgb,
            )
        inner_top = card_bottom + card_height - 13.0
        col_x_start = MARGIN + 6.0
        col_span = (right - MARGIN - 12.0) / max(len(columns), 1)
        for idx, (col_label, col_val) in enumerate(columns):
            cx = col_x_start + idx * col_span
            page.text(cx, inner_top, col_label.upper(), size=6.8, bold=True, rgb=spec.muted_rgb)
            page.text(cx, inner_top - 12.5, col_val, size=9.2, bold=True, rgb=spec.ink_rgb)
        if intl_columns:
            row2_y = inner_top - 26.0
            intl_span = (right - MARGIN - 12.0) / max(len(intl_columns), 1)
            for idx, (col_label, col_val) in enumerate(intl_columns):
                cx = col_x_start + idx * intl_span
                page.text(cx, row2_y, col_label.upper(), size=6.5, bold=True, rgb=spec.muted_rgb)
                page.text(cx, row2_y - 10.5, col_val, size=8.5, bold=True, rgb=spec.ink_rgb)
        return card_bottom - 10.0

    if spec.payment_style == "minimal":
        y -= 6
        _draw_rule(page, MARGIN, y + 6.0, right, spec, width=0.4)
        y -= 6
        col_span = (right - MARGIN) / max(len(columns), 1)
        for idx, (col_label, col_val) in enumerate(columns):
            cx = MARGIN + idx * col_span
            page.text(cx, y, col_label, size=7.2, rgb=spec.muted_rgb)
            page.text(cx, y - 11.5, col_val, size=9.0, bold=True, rgb=spec.ink_rgb)
        y -= 24
        if intl_columns:
            intl_parts = [f"{lbl} {val}" for lbl, val in intl_columns]
            page.text(MARGIN, y, "   ".join(intl_parts), size=8.2, rgb=spec.muted_rgb)
            y -= 12
        return y

    # Default inline payment strip ("standard" and "klassisk").
    if spec.preset is PdfStyle.KLASSISK:
        y -= 3
        _draw_rule(page, MARGIN, y + 3.0, right, spec, width=0.45)
        y -= 5
    if columns:
        y -= 6
        page.text(
            MARGIN,
            y,
            "   ".join(f"{lbl} {val}" for lbl, val in columns),
            size=9,
            bold=True,
            rgb=spec.ink_rgb,
        )
        y -= 13
    if intl_columns:
        page.text(
            MARGIN,
            y,
            "   ".join(f"{lbl} {val}" for lbl, val in intl_columns),
            size=8.5,
            bold=True,
            rgb=spec.ink_rgb,
        )
        y -= 12
    return y


def _foot(
    page: _Page,
    document: SalesDocument,
    computed: DocumentTotals,
    y: float,
    *,
    attachment_names: Sequence[str] = (),
    note_lines: Sequence[str] | None = None,
    spec: _StyleSpec | None = None,
) -> None:
    """The § 5-1-5 breakdown, optional document discount, totals, and payment line."""
    active = spec or _style_of(document)
    serif = active.serif
    labels = _labels(document)
    lang = _lang(document)
    right = PAGE_WIDTH - MARGIN
    _draw_rule(page, MARGIN, y + 10, right, active)
    y -= 2

    show_vat = not document.seller_is_private or computed.tax_total > ZERO
    if show_vat:
        # § 5-1-5: avgiftspliktig, avgiftsfritt and unntatt omsetning each shown and
        # summed for itself, and each rate separately.
        page.right(
            COLUMNS["price"], y, labels["basis"], size=7.5, rgb=active.muted_rgb, serif=serif
        )
        page.right(right, y, labels["vat"], size=7.5, rgb=active.muted_rgb, serif=serif)
        y -= 13
        for subtotal in computed.subtotals:
            page.text(
                MARGIN,
                y,
                _subtotal_label(subtotal.category, subtotal.percent, lang=lang),
                size=8.5,
                rgb=active.ink_rgb,
            )
            page.right(
                COLUMNS["price"],
                y,
                _kroner(subtotal.taxable_amount),
                size=8.5,
                rgb=active.ink_rgb,
                serif=serif,
            )
            page.right(
                right, y, _kroner(subtotal.tax_amount), size=8.5, rgb=active.ink_rgb, serif=serif
            )
            y -= 12

        y -= 4
        _draw_rule(page, MARGIN + 300, y + 8, right, active)
    cursor_y = y - 4
    if computed.allowance_total > ZERO:
        subtotal_lbl = (
            labels["subtotal_lines"] if show_vat else ("Sum" if lang == "nb" else "Subtotal")
        )
        page.text(MARGIN + 300, cursor_y, subtotal_lbl, size=9, rgb=active.muted_rgb)
        page.right(
            right, cursor_y, _kroner(computed.line_total), size=9, rgb=active.ink_rgb, serif=serif
        )
        cursor_y -= 14
        doc_rate = getattr(document, "document_discount_rate", None) or ZERO
        discount_label = (
            f"{labels['doc_discount']} ({percent(doc_rate)} %)"
            if doc_rate > ZERO
            else labels["doc_discount"]
        )
        page.text(MARGIN + 300, cursor_y, discount_label, size=9, rgb=active.muted_rgb)
        page.right(
            right,
            cursor_y,
            f"-{_kroner(computed.allowance_total)}",
            size=9,
            rgb=active.ink_rgb,
            serif=serif,
        )
        cursor_y -= 14

    if show_vat:
        page.text(MARGIN + 300, cursor_y, labels["net_total"], size=9, rgb=active.muted_rgb)
        page.right(
            right,
            cursor_y,
            _kroner(computed.tax_exclusive),
            size=9,
            rgb=active.ink_rgb,
            serif=serif,
        )
        cursor_y -= 14
        page.text(MARGIN + 300, cursor_y, labels["vat"], size=9, rgb=active.muted_rgb)
        page.right(
            right, cursor_y, _kroner(computed.tax_total), size=9, rgb=active.ink_rgb, serif=serif
        )
        if active.total_box_fill is None:
            _draw_rule(page, MARGIN + 300, cursor_y - 6, right, active)
            cursor_y -= 20
        else:
            cursor_y -= 24
    else:
        cursor_y -= 10 if active.total_box_fill is not None else 6

    total_label = labels["payable"] if not document.is_credit_note else labels["credited"]
    currency = _currency(document)
    formatted_total = (
        f"{_kroner(computed.payable)} {labels['currency_suffix']}"
        if currency == "NOK"
        else f"{currency} {_kroner(computed.payable)}"
    )
    if active.total_box_fill is not None:
        box_left = MARGIN + 292.0
        box_right = right + 4.0
        box_bottom = cursor_y - 7.0
        box_height = 24.0
        page.rect(
            box_left,
            box_bottom,
            box_right - box_left,
            box_height,
            fill_rgb=active.total_box_fill,
            stroke_rgb=active.total_box_stroke,
            line_width=0.75,
        )
        page.text(
            MARGIN + 300, cursor_y + 1.0, total_label, size=11, bold=True, rgb=active.total_text_rgb
        )
        page.right(
            right,
            cursor_y + 1.0,
            formatted_total,
            size=11,
            bold=True,
            rgb=active.total_text_rgb,
            serif=serif,
        )
        y = box_bottom - 18.0
    else:
        page.text(MARGIN + 300, cursor_y, total_label, size=11, bold=True, rgb=active.ink_rgb)
        page.right(
            right,
            cursor_y,
            formatted_total,
            size=11,
            bold=True,
            rgb=active.ink_rgb,
            serif=serif,
        )
        if active.total_double_underline:
            page.line(MARGIN + 300, cursor_y - 4.5, right, width=0.5, rgb=active.accent_rgb)
            page.line(MARGIN + 300, cursor_y - 7.0, right, width=0.9, rgb=active.accent_rgb)
            y = cursor_y - 26
        else:
            y = cursor_y - 24

    # Bokføringsforskriften § 5-1-1 nr. 6: when billing in foreign currency,
    # output VAT must be explicitly restated in NOK alongside the rate used.
    if currency != "NOK":
        nok = nok_restatement(document, computed)
        if nok is not None:
            page.line(MARGIN, y + 10, right, width=0.4, grey=0.8, rgb=active.rule_rgb)
            page.text(MARGIN, y, labels["nok_vat_heading"], size=8.5, bold=True, rgb=active.ink_rgb)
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
                rgb=active.muted_rgb,
            )
            y -= 12
            for sub_fx, sub_nok in zip(computed.subtotals, nok.subtotals, strict=True):
                page.text(
                    MARGIN,
                    y,
                    _subtotal_label(sub_fx.category, sub_fx.percent, lang=lang),
                    size=8,
                    rgb=active.ink_rgb,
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
                page.right(COLUMNS["price"], y, basis_text, size=8, rgb=active.ink_rgb, serif=serif)
                page.right(right, y, vat_text, size=8, rgb=active.ink_rgb, serif=serif)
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
            page.text(MARGIN, y, labels["nok_vat_total"], size=8.5, bold=True, rgb=active.ink_rgb)
            page.right(
                COLUMNS["price"],
                y,
                nok_vat_str,
                size=8.5,
                bold=True,
                rgb=active.ink_rgb,
                serif=serif,
            )
            page.right(
                right,
                y,
                f"{labels['nok_gross_total']}: {nok_gross_str}",
                size=8.5,
                rgb=active.ink_rgb,
                serif=serif,
            )
            y -= 18

    if show_vat:
        for reason in _exemption_reasons(computed):
            page.text(MARGIN, y, reason, size=7.5, rgb=active.muted_rgb)
            y -= 10

    display_note_lines = (
        _note_lines(document, serif=serif) if note_lines is None else list(note_lines)
    )
    if display_note_lines:
        y -= 6
        for index, line in enumerate(display_note_lines):
            if index:
                y -= 11
            if line:
                page.text(MARGIN, y, line, size=8.5, rgb=active.ink_rgb)
        y -= 12

    y = _draw_payment_block(page, document, y, labels=labels, spec=active)

    att_lines = _attachment_lines(document, attachment_names, serif=serif)
    if att_lines:
        y -= 4
        for index, line in enumerate(att_lines):
            if index:
                y -= 10
            page.text(MARGIN, y, line, size=8.0, rgb=active.muted_rgb)


def _attachment_lines(
    document: SalesDocument, attachment_names: Sequence[str], *, serif: bool = False
) -> list[str]:
    names = [name.strip() for name in attachment_names if name and name.strip()]
    if not names:
        return []
    labels = _labels(document)
    return wrap(
        f"{labels['attachments']}: {', '.join(names)}",
        8.0,
        PAGE_WIDTH - 2 * MARGIN,
        serif=serif,
    )


def _note_lines(document: SalesDocument, *, serif: bool = False) -> list[str]:
    if not document.note:
        return []
    return wrap(
        document.note,
        8.5,
        PAGE_WIDTH - 2 * MARGIN,
        preserve_blank_lines=True,
        serif=serif,
    )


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
    spec: _StyleSpec | None = None,
) -> float:
    """How much vertical room the foot needs so lines never collide with totals."""
    active = spec or _style_of(document)
    serif = active.serif
    note_count = (
        len(_note_lines(document, serif=serif))
        if inline_note_line_count is None
        else inline_note_line_count
    )
    extra_note_lines = max(0, note_count - 1)
    discount_rows = 28 if computed.allowance_total > ZERO else 0
    nok_block = 0
    if _currency(document) != "NOK" and nok_restatement(document, computed) is not None:
        nok_block = 52 + 11 * len(computed.subtotals)
    has_intl = not document.is_credit_note and bool(
        getattr(document, "seller_iban", None) or getattr(document, "seller_bic", None)
    )
    intl_payment = (
        (24 if active.payment_style in {"card", "framed_card"} else 16) if has_intl else 0
    )
    style_extra = 0
    if active.total_box_fill is not None:
        style_extra += 10
    if not document.is_credit_note:
        if active.payment_style in {"card", "framed_card"}:
            style_extra += 30
        elif active.payment_style == "minimal":
            style_extra += 18
        elif active.preset is PdfStyle.KLASSISK:
            style_extra += 8
    att_lines = _attachment_lines(document, attachment_names, serif=serif)
    att_block = (14 + 10 * len(att_lines)) if att_lines else 0
    return (
        150
        + style_extra
        + discount_rows
        + nok_block
        + intl_payment
        + att_block
        + 12 * len(computed.subtotals)
        + 10 * len(_exemption_reasons(computed))
        + 11 * extra_note_lines
    )


def _row_height(line: SalesDocumentLine, *, spec: _StyleSpec | None = None) -> float:
    """How much vertical room one line needs, discount note included."""
    base = spec.row_step if spec is not None else 14.0
    return base + (10 if line.discount_rate > ZERO else 0)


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
    spec: _StyleSpec | None = None,
) -> float:
    """Compact header for overflow note pages so maximum vertical space stays available."""
    active = spec or _style_of(document)
    serif = active.serif
    labels = _labels(document)
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN

    if active.top_bar_height > 0 and active.top_bar_rgb is not None:
        page.rect(
            0,
            PAGE_HEIGHT - active.top_bar_height,
            PAGE_WIDTH,
            active.top_bar_height,
            fill_rgb=active.top_bar_rgb,
        )

    raw_title = labels["credit_note"] if document.is_credit_note else labels["invoice"]
    title = _display_title(raw_title, active)
    page.text(MARGIN, top - 4, document.seller_name, size=12, bold=True, rgb=active.ink_rgb)
    if document.seller_orgnr:
        suffix = " MVA" if document.seller_vat_registered else ""
        page.text(
            MARGIN,
            top - 18,
            f"Org.nr. {document.seller_orgnr}{suffix}",
            size=8,
            rgb=active.muted_rgb,
        )

    page.right(right, top - 4, title, size=13, bold=True, rgb=active.title_rgb, serif=serif)
    number_label = labels["credit_number"] if document.is_credit_note else labels["number"]
    number_value = document.document_number or labels["draft"]
    page.right(right - 90, top - 19, number_label, size=8.5, rgb=active.muted_rgb, serif=serif)
    page.right(right, top - 19, number_value, size=8.5, bold=True, rgb=active.ink_rgb, serif=serif)
    page.right(right - 90, top - 30, labels["page"], size=8.5, rgb=active.muted_rgb, serif=serif)
    page.right(
        right,
        top - 30,
        f"{page_no} {labels['page_sep']} {page_count}",
        size=8.5,
        rgb=active.ink_rgb,
        serif=serif,
    )

    _draw_rule(page, MARGIN, top - 42, right, active)
    heading = labels["notes_heading"] if is_first_notes_page else labels["notes_continued_heading"]
    page.text(
        MARGIN, top - 62, heading, size=10.5, bold=True, rgb=active.accent_rgb or active.ink_rgb
    )
    page.line(MARGIN, top - 68, right, width=0.4, grey=0.82, rgb=active.rule_rgb)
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
    spec: _StyleSpec | None = None,
) -> _LayoutPlan:
    """Paginate line items and decide whether notes stay inline or flow onto page 2+.

    Totals and payment details stay anchored on the final line-item page. If the
    wrapped note fits in the remaining vertical space above the bottom margin,
    it renders inline above the payment line; otherwise the final line-item page
    carries a short 'see page N' pointer and the full notes flow across dedicated
    continuation pages without ever pushing payment info off page 1 or clipping.
    """
    active = spec or _style_of(document)
    probe = _Page()
    start = _table_head(
        probe,
        document,
        _header(probe, document, page_no=1, page_count=2, logo=logo, spec=active),
        spec=active,
    )
    all_note_lines = _note_lines(document, serif=active.serif)
    base_foot_height = _foot_height(
        document,
        computed,
        attachment_names=attachment_names,
        inline_note_line_count=1 if all_note_lines else 0,
        spec=active,
    )
    full_foot_height = _foot_height(
        document,
        computed,
        attachment_names=attachment_names,
        inline_note_line_count=len(all_note_lines),
        spec=active,
    )
    line_floor = MARGIN + 24
    foot_floor = MARGIN + base_foot_height

    line_chunks: list[list[SalesDocumentLine]] = [[]]
    y = start
    remaining = list(document.lines)
    while remaining:
        line = remaining[0]
        height = _row_height(line, spec=active)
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
    spec: _StyleSpec | None = None,
) -> list[list[SalesDocumentLine]]:
    """Split lines across pages so total page count is known before drawing page 1."""
    return _plan_layout(
        document, computed, logo=logo, attachment_names=attachment_names, spec=spec
    ).line_chunks


def render(
    document: SalesDocument,
    *,
    logo: LogoImage | None = None,
    attachment_names: Sequence[str] = (),
    style: PdfStyle | str | None = None,
) -> bytes:
    """``document`` as PDF bytes, optionally with an embedded company logo.

    Works on a draft as well as an issued document: a draft prints ``utkast``
    (or ``draft`` in English) wherever issue-time fields (number, auto-KID,
    or unset issue date / foreign exchange rate) will be assigned.
    """
    active = _style_of(document, style=style)
    serif = active.serif
    computed = totals(document)
    lang = _lang(document)
    labels = _labels(document)
    plan = _plan_layout(
        document, computed, logo=logo, attachment_names=attachment_names, spec=active
    )
    total_pages = len(plan.line_chunks) + len(plan.note_pages)
    pages: list[_Page] = []
    right = PAGE_WIDTH - MARGIN

    for index, chunk in enumerate(plan.line_chunks):
        page = _Page()
        pages.append(page)
        y = _table_head(
            page,
            document,
            _header(
                page, document, page_no=index + 1, page_count=total_pages, logo=logo, spec=active
            ),
            spec=active,
        )
        for row_idx, line in enumerate(chunk):
            row_h = _row_height(line, spec=active)
            if active.row_zebra_fill is not None and row_idx % 2 == 1:
                page.rect(
                    MARGIN - 4.0,
                    y - (row_h - 11.5),
                    (right + 4.0) - (MARGIN - 4.0),
                    row_h,
                    fill_rgb=active.row_zebra_fill,
                )
            description = truncate(
                line.description, 9, COLUMNS["quantity"] - MARGIN - 34, serif=serif
            )
            unit_text = truncate(
                unit_label(line.unit_code, lang=lang, compact=True), 9, 48, serif=serif
            )
            page.text(COLUMNS["description"], y, description, size=9, rgb=active.ink_rgb)
            page.right(
                COLUMNS["quantity"],
                y,
                _quantity(line.quantity),
                size=9,
                rgb=active.ink_rgb,
                serif=serif,
            )
            page.text(COLUMNS["unit"], y, unit_text, size=9, rgb=active.ink_rgb)
            page.right(
                COLUMNS["price"],
                y,
                _kroner(line.unit_price),
                size=9,
                rgb=active.ink_rgb,
                serif=serif,
            )
            if not document.seller_is_private:
                page.right(
                    COLUMNS["vat"],
                    y,
                    _vat_label(document, line.tax_rate),
                    size=9,
                    rgb=active.ink_rgb,
                    serif=serif,
                )
            page.right(
                COLUMNS["amount"],
                y,
                _kroner(line.net_amount),
                size=9,
                rgb=active.ink_rgb,
                serif=serif,
            )
            y -= active.row_step
            if line.discount_rate > ZERO:
                page.text(
                    COLUMNS["description"] + 8,
                    y + (active.row_step - 11.0),
                    f"{labels['line_discount']} {percent(line.discount_rate)} %",
                    size=7.5,
                    rgb=active.muted_rgb,
                )
                y -= 10
            if active.row_hairline_rgb is not None and row_idx < len(chunk) - 1:
                page.line(
                    MARGIN - 4.0,
                    y + (active.row_step - 4.5),
                    right + 4.0,
                    width=0.35,
                    rgb=active.row_hairline_rgb,
                )
        if index == len(plan.line_chunks) - 1:
            foot_note_lines = (
                [labels["notes_see_page"].format(page=len(plan.line_chunks) + 1)]
                if plan.overflow_notes
                else _note_lines(document, serif=serif)
            )
            _foot(
                page,
                document,
                computed,
                min(y, MARGIN + plan.foot_height),
                attachment_names=attachment_names,
                note_lines=foot_note_lines,
                spec=active,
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
            spec=active,
        )
        for note_line in note_chunk:
            if note_line:
                page.text(MARGIN, y, note_line, size=8.5, rgb=active.ink_rgb)
                y -= _NOTE_PAGE_LINE_STEP
            else:
                y -= _NOTE_PAGE_BLANK_STEP

    return _build_pdf(pages, logo=logo, serif=serif)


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


def build_sample_document(
    company: Company,
    *,
    style: PdfStyle | str = DEFAULT_PDF_STYLE,
    language: str = DEFAULT_LANGUAGE,
    issue_date: date,
    document_number: str | None = None,
) -> SalesDocument:
    """Construct an unsaved sample invoice for previewing a PDF visual style.

    Uses the company's real seller identity, VAT registration, primary bank
    account, and OCR/KID rule (when enabled) paired with realistic sample lines
    (including a line discount) so the preview shows header layout, table
    styling, VAT breakdown, totals, and payment details exactly as real
    invoices render. Never persisted to the database.
    """
    lang = "en" if str(language).strip().lower() == "en" else "nb"
    en = lang == "en"
    primary_account = company.primary_bank_account
    seller_account = primary_account.account if primary_account is not None else "12345678903"
    seller_iban = primary_account.iban if primary_account is not None else None
    seller_bic = primary_account.bic if primary_account is not None else None

    doc_no = (document_number or "").strip() or f"{issue_date.year}-0042"
    payment_ref: str | None = None
    if primary_account is not None and bool(getattr(primary_account, "ocr_enabled", False)):
        payment_ref = faktura_kid.preview_for_next(
            doc_no,
            issue_date=issue_date,
            config=faktura_kid.config_from_bank_account(primary_account),
        )

    vat_registered = bool(company.vat_registered) and not company.is_private
    tax_code = "3" if vat_registered else "0"
    tax_rate = Decimal("0.250000") if vat_registered else Decimal("0.000000")

    raw_lines = (
        (
            "Advisory and project follow-up" if en else "Rådgivning og prosjektoppfølging",
            Decimal("8"),
            "HUR",
            Decimal("1250.00"),
            Decimal("0.000000"),
        ),
        (
            "Setup and configuration" if en else "Oppsett og konfigurasjon",
            Decimal("1"),
            "EA",
            Decimal("4500.00"),
            Decimal("0.100000"),
        ),
        (
            "Monthly operations and maintenance" if en else "Månedlig drift og vedlikehold",
            Decimal("1"),
            "EA",
            Decimal("1950.00"),
            Decimal("0.000000"),
        ),
    )

    lines: list[SalesDocumentLine] = []
    for idx, (desc, qty, unit_code, unit_price, discount_rate) in enumerate(raw_lines, start=1):
        net = line_net(quantity=qty, unit_price=unit_price, discount_rate=discount_rate)
        vat = quantize_money(net * tax_rate)
        lines.append(
            SalesDocumentLine(
                line_no=idx,
                description=desc,
                quantity=qty,
                unit_code=unit_code,
                unit_price=unit_price,
                discount_rate=discount_rate,
                tax_code=tax_code,
                tax_rate=tax_rate,
                income_account_number="3000",
                net_amount=net,
                vat_amount=vat,
            )
        )

    style_value = style.value if isinstance(style, PdfStyle) else str(style)
    return SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number=doc_no,
        buyer_name="Sample Customer AS" if en else "Eksempelkunde AS",
        buyer_orgnr="987654321",
        buyer_address_line="Storgata 12",
        buyer_postal_code="0155",
        buyer_city="Oslo",
        buyer_country="NO",
        buyer_is_business=True,
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        seller_address_line=company.address_line,
        seller_postal_code=company.postal_code,
        seller_city=company.city,
        seller_country=company.country or "NO",
        seller_vat_registered=vat_registered,
        seller_in_foretaksregisteret=bool(company.in_foretaksregisteret),
        seller_organisation_form=company.organisation_form,
        seller_bank_account=seller_account,
        seller_iban=seller_iban,
        seller_bic=seller_bic,
        issue_date=issue_date,
        delivery_date=issue_date,
        due_date=issue_date + timedelta(days=14),
        currency_code="NOK",
        payment_reference=payment_ref,
        payment_reference_auto=False,
        buyer_reference="Ola Nordmann",
        note=(
            "Sample invoice for previewing invoice PDF styles in Myntos."
            if en
            else "Eksempelfaktura for forhåndsvisning av fakturautseende i Myntos."
        ),
        reverse_charge=False,
        document_discount_rate=Decimal("0.000000"),
        document_discount_amount=Decimal("0.00"),
        language=lang,
        pdf_style=style_value,
        lines=lines,
    )
