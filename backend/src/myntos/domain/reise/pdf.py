"""Printable Norwegian Reiseregning, Utleggsrapport, and ENK Kjørebok PDF.

Pure Python, WinAnsi (cp1252) Helvetica, exact byte-offset xref table: the same
zero-dependency construction as :mod:`myntos.domain.faktura.pdf` so every PDF
is small, deterministic, and readable in any standard PDF viewer for the full
five-year retention period (bokføringsloven § 13).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind
from myntos.domain.reise.rates import FOREIGN_DIETT_BY_CODE, RATES_2026, RateScheme
from myntos.domain.reise.service import ClaimItemView, ClaimView

PAGE_WIDTH = 595
PAGE_HEIGHT = 842
MARGIN = 48
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN

REGULAR = "F1"
BOLD = "F2"
_OSLO = ZoneInfo("Europe/Oslo")

# Helvetica advance widths in 1/1000 em for printable ASCII (32..126).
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
    "\u2013": 556,
}
# fmt: on
_FALLBACK_WIDTH = 556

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


def _char_width(ch: str) -> int:
    code = ord(ch)
    if 32 <= code <= 126:
        return _ASCII_WIDTHS[code - 32]
    return _EXTRA_WIDTHS.get(ch, _FALLBACK_WIDTH)


def _text_width(text: str, size: float) -> float:
    return sum(_char_width(ch) for ch in text) * size / 1000


def _truncate(text: str, size: float, limit: float) -> str:
    if _text_width(text, size) <= limit:
        return text
    ellipsis = "..."
    while text and _text_width(text + ellipsis, size) > limit:
        text = text[:-1]
    return text.rstrip() + ellipsis


def _wrap(text: str, size: float, limit: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines():
        words = paragraph.split()
        if not words:
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if _text_width(candidate, size) <= limit:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = _truncate(word, size, limit)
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


def _num(value: float) -> bytes:
    text = f"{value:.2f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return (text or "0").encode("ascii")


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


def _format_dt(value: datetime | None) -> str:
    if value is None:
        return "-"
    local = value.astimezone(_OSLO) if value.tzinfo is not None else value
    return local.strftime("%d.%m.%Y %H:%M")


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
                _num(size),
                _num(x),
                _num(y),
                _pdf_string(value),
            )
        )

    def right(self, x: float, y: float, value: str, *, size: float = 9, bold: bool = False) -> None:
        self.text(x - _text_width(value, size), y, value, size=size, bold=bold)

    def line(
        self, x1: float, y: float, x2: float, *, width: float = 0.5, grey: float = 0.72
    ) -> None:
        self.operators.append(
            b"q %s G %s w %s %s m %s %s l S Q"
            % (_num(grey), _num(width), _num(x1), _num(y), _num(x2), _num(y))
        )

    def render(self) -> bytes:
        return b"\n".join(self.operators)


def _build_pdf(pages: list[_Page]) -> bytes:
    objects: dict[int, bytes] = {}
    first_page_id = 5
    page_ids = [first_page_id + idx * 2 for idx in range(len(pages))]
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = b" ".join(b"%d 0 R" % pid for pid in page_ids)
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))
    objects[3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects[4] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )
    for idx, page in enumerate(pages):
        pid = page_ids[idx]
        cid = pid + 1
        objects[pid] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << /%s 3 0 R /%s 4 0 R >> >> /Contents %d 0 R >>"
            % (
                PAGE_WIDTH,
                PAGE_HEIGHT,
                REGULAR.encode("ascii"),
                BOLD.encode("ascii"),
                cid,
            )
        )
        stream = page.render()
        objects[cid] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, objects[number])
    xref_offset = len(out)
    count = len(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % count
    for number in sorted(objects):
        out += b"%010d 00000 n \n" % offsets[number]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref_offset)
    return bytes(out)


_TITLES = {
    ClaimType.REISEREGNING: "REISEREGNING",
    ClaimType.UTLEGG: "UTLEGGSRAPPORT",
    ClaimType.KJOREBOK: "KJØREBOK (ENK)",
}

_STATUS_LABELS = {
    ClaimStatus.UTKAST: "Utkast",
    ClaimStatus.GODKJENT: "Godkjent",
    ClaimStatus.BOKFORT: "Bokført",
    ClaimStatus.UTBETALT: "Utbetalt",
    ClaimStatus.REVERSERT: "Reversert",
}

_SCHEME_LABELS = {
    RateScheme.SKATTEETATEN_TREKKFRI: "Skatteetatens trekkfrie satser",
    RateScheme.STATENS_SATS: "Statens reiseregulativ",
}

_KIND_LABELS = {
    ItemKind.KJORING: "Kjøring",
    ItemKind.DIETT: "Diett",
    ItemKind.NATTILLEGG: "Nattillegg",
    ItemKind.UTLEGG: "Utlegg",
}

_COLS = {
    "date": float(MARGIN),
    "kind": 102.0,
    "desc": 152.0,
    "account": 362.0,
    "tax_free": 428.0,
    "taxable": 484.0,
    "total": float(PAGE_WIDTH - MARGIN),
}


def _item_detail(item: ClaimItemView) -> str:
    if item.item_kind is ItemKind.KJORING:
        bits: list[str] = []
        if item.from_place or item.to_place:
            bits.append(f"{item.from_place or ''} -> {item.to_place or ''}".strip())
        if item.km is not None:
            bits.append(f"{item.km:.1f} km".replace(".", ","))
        if item.vehicle_reg:
            bits.append(item.vehicle_reg)
        supps: list[str] = []
        if item.passengers:
            supps.append(f"{item.passengers} pass.")
        if item.trailer:
            supps.append("tilhenger")
        if item.off_road:
            supps.append("skogsvei")
        if supps:
            bits.append("+ " + ", ".join(supps))
        if item.description:
            bits.append(item.description)
        return " | ".join(bits)
    if item.item_kind is ItemKind.DIETT:
        base = (
            RATES_2026.diett[item.diett_type].label
            if item.diett_type is not None and item.diett_type in RATES_2026.diett
            else item.description
        )
        if item.country_code and item.country_code in FOREIGN_DIETT_BY_CODE:
            dest_label = FOREIGN_DIETT_BY_CODE[item.country_code].label
            base = f"{dest_label} - {base}"
        meals: list[str] = []
        if item.breakfast_covered:
            meals.append("frokost -20 %")
        if item.lunch_covered:
            meals.append("lunsj -30 %")
        if item.dinner_covered:
            meals.append("middag -50 %")
        meal_part = f" ({', '.join(meals)})" if meals else ""
        qty_part = f" x {item.quantity}" if item.quantity > 1 else ""
        return f"{base}{qty_part}{meal_part}"
    if item.item_kind is ItemKind.NATTILLEGG:
        qty_part = f" ({item.quantity} netter)" if item.quantity > 1 else " (1 natt)"
        return f"{item.description}{qty_part}"
    fx_part = ""
    if item.currency != "NOK" and item.foreign_amount is not None:
        rate_str = (
            f" @ {format(item.exchange_rate.normalize(), 'f').replace('.', ',')}"
            if item.exchange_rate is not None
            else ""
        )
        fx_part = f" ({_kroner(item.foreign_amount)} {item.currency}{rate_str})"
    vat_part = f" (mva-kode {item.tax_code})" if item.tax_code and item.tax_code != "0" else ""
    return f"{item.description}{fx_part}{vat_part}"


def _draw_header(
    page: _Page, company: Company, claim: ClaimView, *, page_no: int, page_count: int
) -> float:
    top = float(PAGE_HEIGHT - MARGIN)
    right = float(PAGE_WIDTH - MARGIN)

    page.text(MARGIN, top - 4, company.name, size=14, bold=True)
    page.right(right, top - 4, _TITLES[claim.claim_type], size=14, bold=True)

    y = top - 20
    page.text(MARGIN, y, f"Org.nr. {company.orgnr}", size=8.5)
    page.right(
        right, y, f"Nr. {claim.claim_number}  |  {_STATUS_LABELS[claim.status]}", size=9, bold=True
    )
    y -= 12
    addr = ", ".join(
        filter(
            None,
            (
                company.address_line,
                " ".join(filter(None, (company.postal_code, company.city))),
            ),
        )
    )
    if addr:
        page.text(MARGIN, y, addr, size=8.5)
    if page_count > 1:
        page.right(right, y, f"Side {page_no} av {page_count}", size=8.5)
    y -= 14
    page.line(MARGIN, y, right, width=0.8, grey=0.4)
    y -= 16

    # Metadata block
    meta_left = [
        ("Tittel", claim.title),
        ("Innsender", claim.claimant_name),
        ("Satsgrunnlag", _SCHEME_LABELS[claim.rate_scheme]),
    ]
    if claim.destination:
        meta_left.append(("Reisemål", claim.destination))
    if claim.purpose:
        meta_left.append(("Formål", claim.purpose))

    meta_right: list[tuple[str, str]] = []
    if claim.departure_at:
        meta_right.append(("Avreise", _format_dt(claim.departure_at)))
    if claim.return_at:
        meta_right.append(("Hjemkomst", _format_dt(claim.return_at)))
    if claim.voucher_no:
        meta_right.append(("Bilag (REISE)", claim.voucher_no))
    if claim.payout_voucher_no:
        meta_right.append(("Utbetalingsbilag", claim.payout_voucher_no))
    if claim.reversal_voucher_no:
        meta_right.append(("Reverseringsbilag", claim.reversal_voucher_no))

    left_y = y
    for label, value in meta_left:
        page.text(MARGIN, left_y, f"{label}:", size=8, bold=True)
        for idx, line in enumerate(_wrap(value, 8.5, 250)):
            if idx:
                left_y -= 10.5
            page.text(MARGIN + 68, left_y, line, size=8.5)
        left_y -= 12

    right_y = y
    for label, value in meta_right:
        page.right(right - 102, right_y, f"{label}:", size=8, bold=True)
        page.right(right, right_y, value, size=8.5)
        right_y -= 12

    y = min(left_y, right_y) - 10
    return y


def _draw_table_header(page: _Page, y: float) -> float:
    page.text(_COLS["date"], y, "Dato", size=7.5, bold=True)
    page.text(_COLS["kind"], y, "Type", size=7.5, bold=True)
    page.text(_COLS["desc"], y, "Beskrivelse / rute / grunnlag", size=7.5, bold=True)
    page.text(_COLS["account"], y, "Konto", size=7.5, bold=True)
    page.right(_COLS["tax_free"], y, "Trekkfritt", size=7.5, bold=True)
    page.right(_COLS["taxable"], y, "Trekkpl.", size=7.5, bold=True)
    page.right(_COLS["total"], y, "Beløp NOK", size=7.5, bold=True)
    page.line(MARGIN, y - 4, PAGE_WIDTH - MARGIN, width=0.6, grey=0.5)
    return y - 16


def _draw_footer(page: _Page, claim: ClaimView, y: float) -> None:
    right = float(PAGE_WIDTH - MARGIN)
    page.line(MARGIN, y + 6, right, width=0.6, grey=0.5)
    y -= 6

    summary_x = MARGIN + 250
    page.text(summary_x, y, "Trekkfri del (skattefri / utlegg)", size=8.5)
    page.right(right, y, f"{_kroner(claim.tax_free_amount)} kr", size=8.5)
    y -= 13
    page.text(summary_x, y, "Trekkpliktig del (overskudd / AGA-grunnlag)", size=8.5)
    page.right(right, y, f"{_kroner(claim.taxable_amount)} kr", size=8.5)
    y -= 6
    page.line(summary_x, y, right, width=0.6, grey=0.5)
    y -= 15
    page.text(summary_x, y, "Totalt beløp", size=10.5, bold=True)
    page.right(right, y, f"{_kroner(claim.total_amount)} kr", size=10.5, bold=True)
    y -= 18

    if claim.claim_type is ClaimType.KJOREBOK:
        total_km = sum((item.km or ZERO for item in claim.items), start=ZERO)
        page.text(
            MARGIN,
            y,
            f"ENK kjørebok: totalt {total_km:.2f} km etter 3,50 kr/km "
            "(grense < 6 000 km/år per bil, bokføres konto 7080 mot 2060 Privatkonto).",
            size=7.5,
        )
        y -= 12
    elif claim.taxable_amount > ZERO:
        page.text(
            MARGIN,
            y,
            "Merknad: Trekkpliktig overskudd over Skatteetatens satser er skatte- og "
            "arbeidsgiveravgiftspliktig og skal innrapporteres i a-meldingen.",
            size=7.5,
        )
        y -= 12

    if claim.attachments:
        names = ", ".join(att.filename for att in claim.attachments[:5])
        extra = f" (+{len(claim.attachments) - 5} til)" if len(claim.attachments) > 5 else ""
        page.text(
            MARGIN, y, _truncate(f"Vedlagte bilag: {names}{extra}", 7.5, CONTENT_WIDTH), size=7.5
        )
        y -= 14

    # Signature / approval block
    y -= 14
    mid = MARGIN + 245
    page.line(MARGIN, y, MARGIN + 215, width=0.5, grey=0.5)
    page.line(mid, y, right, width=0.5, grey=0.5)
    y -= 11
    page.text(MARGIN, y, f"Innsender: {claim.claimant_name}", size=8)
    if claim.approved_by_name and claim.approved_at:
        page.text(
            mid,
            y,
            f"Godkjent av: {claim.approved_by_name} ({_format_dt(claim.approved_at)})",
            size=8,
        )
    else:
        page.text(mid, y, "Attestering / godkjenning (dato og signatur)", size=8)


def _row_lines(item: ClaimItemView) -> list[str]:
    return _wrap(_item_detail(item), 8, 200) or [item.description]


def _row_height(item: ClaimItemView) -> float:
    return 6 + 10.5 * len(_row_lines(item))


def render(company: Company, claim: ClaimView) -> bytes:
    """Render ``claim`` as a multi-page A4 PDF document."""
    footer_height = 148.0
    probe = _Page()
    start_y = _draw_table_header(
        probe, _draw_header(probe, company, claim, page_no=1, page_count=2)
    )
    line_floor = MARGIN + 20.0
    foot_floor = MARGIN + footer_height

    chunks: list[list[ClaimItemView]] = [[]]
    y = start_y
    remaining = list(claim.items)
    while remaining:
        item = remaining[0]
        height = _row_height(item)
        floor = foot_floor if len(remaining) == 1 else line_floor
        if y - height < floor and chunks[-1]:
            chunks.append([])
            y = start_y
            continue
        chunks[-1].append(item)
        remaining.pop(0)
        y -= height
    if y - footer_height < MARGIN and chunks[-1]:
        chunks.append([])

    pages: list[_Page] = []
    for index, chunk in enumerate(chunks):
        page = _Page()
        pages.append(page)
        cursor_y = _draw_table_header(
            page,
            _draw_header(page, company, claim, page_no=index + 1, page_count=len(chunks)),
        )
        for item in chunk:
            wrapped = _row_lines(item)
            page.text(_COLS["date"], cursor_y, item.occurred_on.strftime("%d.%m.%Y"), size=8)
            page.text(_COLS["kind"], cursor_y, _KIND_LABELS[item.item_kind], size=8)
            page.text(_COLS["account"], cursor_y, item.account_number, size=8)
            page.right(_COLS["tax_free"], cursor_y, _kroner(item.tax_free_amount), size=8)
            page.right(_COLS["taxable"], cursor_y, _kroner(item.taxable_amount), size=8)
            page.right(_COLS["total"], cursor_y, _kroner(item.gross_amount), size=8)
            line_y = cursor_y
            for desc_line in wrapped:
                page.text(_COLS["desc"], line_y, desc_line, size=8)
                line_y -= 10.5
            cursor_y -= _row_height(item)
            page.line(MARGIN, cursor_y + 4, PAGE_WIDTH - MARGIN, width=0.25, grey=0.88)

        if index == len(chunks) - 1:
            _draw_footer(page, claim, min(cursor_y - 6, MARGIN + footer_height))

    return _build_pdf(pages)


def filename_for(claim: ClaimView) -> str:
    prefix = {
        ClaimType.REISEREGNING: "reiseregning",
        ClaimType.UTLEGG: "utlegg",
        ClaimType.KJOREBOK: "kjorebok",
    }[claim.claim_type]
    return f"{prefix}-{claim.claim_number}.pdf"
