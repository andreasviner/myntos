"""Pure-Python A4 PDF renderers for Norwegian Innkjøpsordre and Plukkliste.

Zero external PDF dependencies: reuses Myntos's base-14 Helvetica WinAnsi
PDF 1.4 primitives from :mod:`myntos.domain.faktura.pdf` with exact xref
offsets and multi-page pagination.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.core.formatting import format_kroner
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _Page,
    truncate,
    wrap,
)
from myntos.domain.ledger.posting import quantize_money

RIGHT_X = PAGE_WIDTH - MARGIN
CONTENT_WIDTH = RIGHT_X - MARGIN
BOTTOM_LIMIT = MARGIN + 48

_PO_STATUS_LABELS: dict[str, str] = {
    "utkast": "Utkast",
    "sendt": "Sendt",
    "delvis_mottatt": "Delvis mottatt",
    "mottatt": "Mottatt",
    "kansellert": "Kansellert",
}


@dataclass(frozen=True)
class PurchaseOrderPdfLine:
    """One ordered line printed on an Innkjøpsordre PDF."""

    line_no: int
    product_number: str | None
    description: str
    ordered_qty: Decimal
    received_qty: Decimal
    unit_price: Decimal
    tax_code: str
    line_total: Decimal


@dataclass(frozen=True)
class PurchaseOrderPdfData:
    """All fields rendered on an A4 Norwegian Innkjøpsordre PDF."""

    po_number: int
    status: str
    order_date: date
    expected_date: date | None
    currency: str
    notes: str | None
    company_name: str
    company_orgnr: str | None
    company_address: str | None
    company_email: str | None
    company_phone: str | None
    supplier_name: str
    supplier_orgnr: str | None
    supplier_address: str | None
    warehouse_code: str
    warehouse_name: str
    warehouse_address: str | None
    lines: tuple[PurchaseOrderPdfLine, ...]
    net_total: Decimal


@dataclass(frozen=True)
class PickListPdfLine:
    """One warehouse item row printed on a Plukkliste PDF."""

    sku_location: str | None
    barcode: str | None
    product_number: str
    product_name: str
    unit: str
    on_hand_qty: Decimal
    pick_qty: Decimal | None


@dataclass(frozen=True)
class PickListPdfData:
    """All fields rendered on an A4 Norwegian Plukkliste PDF."""

    company_name: str
    company_orgnr: str | None
    warehouse_code: str
    warehouse_name: str
    warehouse_address: str | None
    generated_on: date
    reference: str | None
    lines: tuple[PickListPdfLine, ...]


def _fmt_kr(value: Decimal) -> str:
    return format_kroner(quantize_money(value))


def _fmt_qty(value: Decimal) -> str:
    normalised = value.normalize()
    text = format(normalised, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


# --- Innkjøpsordre PDF ---------------------------------------------------------------


def _po_header(page: _Page, data: PurchaseOrderPdfData, *, page_no: int, page_count: int) -> float:
    top = PAGE_HEIGHT - MARGIN
    page.text(MARGIN, top - 4, truncate(data.company_name, 14, 320), size=14, bold=True)
    page.right(RIGHT_X, top - 4, "INNKJØPSORDRE", size=15, bold=True)

    y = float(top - 20)
    if data.company_address:
        page.text(MARGIN, y, truncate(data.company_address, 8.5, 280), size=8.5)
        y -= 11
    if data.company_orgnr:
        page.text(MARGIN, y, f"Org.nr. {_fmt_orgnr(data.company_orgnr)}", size=8.5)
        y -= 11
    contact = " | ".join(filter(None, (data.company_email, data.company_phone)))
    if contact:
        page.text(MARGIN, y, truncate(contact, 8.0, 280), size=8.0)
        y -= 11

    meta: list[tuple[str, str]] = [
        ("Ordrenr.", f"IO-{data.po_number}"),
        ("Ordredato", _fmt_date(data.order_date)),
        ("Status", _PO_STATUS_LABELS.get(data.status, data.status)),
        ("Valuta", data.currency),
    ]
    if data.expected_date is not None:
        meta.insert(2, ("Forventet levering", _fmt_date(data.expected_date)))
    if page_count > 1:
        meta.append(("Side", f"{page_no} av {page_count}"))

    meta_y = float(top - 24)
    for label, value in meta:
        page.right(RIGHT_X - 96, meta_y, label, size=8.5)
        page.right(RIGHT_X, meta_y, value, size=8.5, bold=label == "Ordrenr.")
        meta_y -= 12

    y = min(y, meta_y) - 14
    page.line(MARGIN, y + 6, RIGHT_X)
    y -= 6

    left_y = y
    page.text(MARGIN, left_y, "LEVERANDØR", size=7.5, bold=True)
    left_y -= 12
    page.text(MARGIN, left_y, truncate(data.supplier_name, 10, 240), size=10, bold=True)
    left_y -= 12
    if data.supplier_orgnr:
        page.text(MARGIN, left_y, f"Org.nr. {_fmt_orgnr(data.supplier_orgnr)}", size=8.5)
        left_y -= 11
    if data.supplier_address:
        for line in wrap(data.supplier_address, 8.5, 230):
            page.text(MARGIN, left_y, line, size=8.5)
            left_y -= 11

    mid_x = MARGIN + 260.0
    right_y = y
    page.text(mid_x, right_y, "LEVERINGSADRESSE / LAGER", size=7.5, bold=True)
    right_y -= 12
    page.text(
        mid_x,
        right_y,
        truncate(f"{data.warehouse_name} ({data.warehouse_code})", 10, 235),
        size=10,
        bold=True,
    )
    right_y -= 12
    if data.warehouse_address:
        for line in wrap(data.warehouse_address, 8.5, 235):
            page.text(mid_x, right_y, line, size=8.5)
            right_y -= 11

    return min(left_y, right_y) - 14


def _po_table_head(page: _Page, y: float) -> float:
    page.text(MARGIN, y, "Varenr / Beskrivelse", size=8, bold=True)
    page.right(348.0, y, "Bestilt", size=8, bold=True)
    page.right(396.0, y, "Mottatt", size=8, bold=True)
    page.right(464.0, y, "Enhetspris", size=8, bold=True)
    page.right(496.0, y, "Mva", size=8, bold=True)
    page.right(RIGHT_X, y, "Beløp eks. mva", size=8, bold=True)
    page.line(MARGIN, y - 5, RIGHT_X)
    return y - 18


def render_purchase_order_pdf(data: PurchaseOrderPdfData) -> bytes:
    """Render an A4 Norwegian Innkjøpsordre PDF as bytes."""
    rows = list(data.lines)
    probe = _Page()
    start_y = _po_table_head(probe, _po_header(probe, data, page_no=1, page_count=2))
    note_lines = wrap(data.notes, 8.5, CONTENT_WIDTH)[:8] if data.notes else []
    footer_height = 40.0 + ((16.0 + 11.0 * len(note_lines)) if note_lines else 0.0)
    row_step = 15.0

    chunks: list[list[PurchaseOrderPdfLine]] = [[]]
    y = start_y
    for idx, line in enumerate(rows):
        is_last = idx == len(rows) - 1
        floor = (BOTTOM_LIMIT + footer_height) if is_last else BOTTOM_LIMIT
        if y - row_step < floor and chunks[-1]:
            chunks.append([])
            y = start_y
        chunks[-1].append(line)
        y -= row_step
    if y - footer_height < MARGIN and chunks[-1]:
        chunks.append([])

    pages: list[_Page] = []
    total_pages = len(chunks)
    for page_idx, chunk in enumerate(chunks):
        page = _Page()
        pages.append(page)
        y = _po_header(page, data, page_no=page_idx + 1, page_count=total_pages)
        y = _po_table_head(page, y)

        for line in chunk:
            label = (
                f"{line.product_number} - {line.description}"
                if line.product_number
                else line.description
            )
            page.text(MARGIN, y, truncate(label, 9, 250), size=9)
            page.right(348.0, y, _fmt_qty(line.ordered_qty), size=9)
            page.right(396.0, y, _fmt_qty(line.received_qty), size=9)
            page.right(464.0, y, _fmt_kr(line.unit_price), size=9)
            page.right(496.0, y, line.tax_code, size=9)
            page.right(RIGHT_X, y, _fmt_kr(line.line_total), size=9)
            y -= row_step

        if page_idx == total_pages - 1:
            y -= 6
            page.line(MARGIN + 290, y + 6, RIGHT_X)
            y -= 8
            page.text(MARGIN + 290, y, "Sum eks. mva", size=10, bold=True)
            page.right(RIGHT_X, y, f"{_fmt_kr(data.net_total)} {data.currency}", size=10, bold=True)
            y -= 20

            if note_lines:
                page.text(MARGIN, y, "Merknader", size=8.5, bold=True)
                y -= 12
                for note_line in note_lines:
                    if y < MARGIN:
                        break
                    page.text(MARGIN, y, note_line, size=8.5)
                    y -= 11

    return _build_pdf(pages)


def po_filename(po_number: int) -> str:
    """Suggested download filename for a purchase order PDF."""
    return f"innkjopsordre-IO-{po_number}.pdf"


# --- Plukkliste PDF ------------------------------------------------------------------


def _pick_header(page: _Page, data: PickListPdfData, *, page_no: int, page_count: int) -> float:
    top = PAGE_HEIGHT - MARGIN
    page.text(MARGIN, top - 4, truncate(data.company_name, 13, 340), size=13, bold=True)
    page.right(RIGHT_X, top - 4, "PLUKKLISTE", size=15, bold=True)

    y = float(top - 20)
    if data.company_orgnr:
        page.text(MARGIN, y, f"Org.nr. {_fmt_orgnr(data.company_orgnr)}", size=8.5)
        y -= 12
    page.text(
        MARGIN,
        y,
        f"Lager: {data.warehouse_name} ({data.warehouse_code})",
        size=9.5,
        bold=True,
    )
    y -= 11
    if data.warehouse_address:
        page.text(MARGIN, y, truncate(data.warehouse_address, 8.5, 300), size=8.5)
        y -= 11

    meta_y = float(top - 22)
    meta: list[tuple[str, str]] = [("Dato", _fmt_date(data.generated_on))]
    if data.reference:
        meta.append(("Referanse", truncate(data.reference, 8.5, 130)))
    if page_count > 1:
        meta.append(("Side", f"{page_no} av {page_count}"))
    for label, value in meta:
        page.right(RIGHT_X - 90, meta_y, label, size=8.5)
        page.right(RIGHT_X, meta_y, value, size=8.5, bold=label == "Referanse")
        meta_y -= 12

    y = min(y, meta_y) - 10
    page.line(MARGIN, y + 4, RIGHT_X)
    return y - 10


def _pick_table_head(page: _Page, y: float) -> float:
    page.text(MARGIN, y, "Lokasjon", size=8, bold=True)
    page.text(MARGIN + 64, y, "Strekkode", size=8, bold=True)
    page.text(MARGIN + 150, y, "Varenr", size=8, bold=True)
    page.text(MARGIN + 206, y, "Produkt", size=8, bold=True)
    page.right(448.0, y, "På lager", size=8, bold=True)
    page.right(506.0, y, "Plukk", size=8, bold=True)
    page.right(RIGHT_X, y, "OK", size=8, bold=True)
    page.line(MARGIN, y - 5, RIGHT_X)
    return y - 18


def render_pick_list_pdf(data: PickListPdfData) -> bytes:
    """Render an A4 Norwegian warehouse Plukkliste PDF as bytes."""
    rows = list(data.lines)
    chunks: list[list[PickListPdfLine]] = []
    if not rows:
        chunks.append([])
    else:
        idx = 0
        while idx < len(rows):
            cap = 32 if not chunks else 36
            chunks.append(rows[idx : idx + cap])
            idx += cap

    pages: list[_Page] = []
    total_pages = len(chunks)
    for page_idx, chunk in enumerate(chunks):
        page = _Page()
        pages.append(page)
        y = _pick_header(page, data, page_no=page_idx + 1, page_count=total_pages)
        y = _pick_table_head(page, y)

        if not chunk:
            page.text(MARGIN, y, "Ingen lagerførte varer å plukke på dette lagerstedet.", size=9)
            y -= 18
        else:
            for line in chunk:
                page.text(MARGIN, y, truncate(line.sku_location or "-", 8.5, 58), size=8.5)
                page.text(MARGIN + 64, y, truncate(line.barcode or "-", 8.5, 80), size=8.5)
                page.text(MARGIN + 150, y, truncate(line.product_number, 8.5, 50), size=8.5)
                page.text(MARGIN + 206, y, truncate(line.product_name, 8.5, 190), size=8.5)
                page.right(448.0, y, f"{_fmt_qty(line.on_hand_qty)} {line.unit}", size=8.5)
                pick_str = (
                    f"{_fmt_qty(line.pick_qty)} {line.unit}"
                    if line.pick_qty is not None
                    else "_____"
                )
                page.right(506.0, y, pick_str, size=8.5)
                page.right(RIGHT_X, y, "[  ]", size=8.5)
                y -= 16

        if page_idx == total_pages - 1:
            foot_y = min(y - 18, MARGIN + 40.0)
            foot_y = max(foot_y, MARGIN + 18.0)
            page.line(MARGIN, foot_y + 14, RIGHT_X)
            page.text(MARGIN, foot_y, "Plukket av: ______________________", size=8.5)
            page.text(MARGIN + 185, foot_y, "Kontrollert av: ______________________", size=8.5)
            page.right(RIGHT_X, foot_y, "Dato: ____________", size=8.5)

    return _build_pdf(pages)


def pick_list_filename(warehouse_code: str) -> str:
    """Suggested download filename for a warehouse pick list PDF (ASCII-safe, SEC-42)."""
    safe_code = "".join(
        ch if (ch.isascii() and ch.isalnum()) or ch in "-_" else "_" for ch in warehouse_code
    ).strip("_")
    return f"plukkliste-{safe_code or 'lager'}.pdf"
