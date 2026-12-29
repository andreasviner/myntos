"""Printable Norwegian Reiseregning, Utleggsrapport, and ENK Kjørebok PDF.

Pure Python, WinAnsi (cp1252) Helvetica, exact byte-offset xref table: the same
zero-dependency construction as :mod:`myntos.domain.faktura.pdf` so every PDF
is small, deterministic, and readable in any standard PDF viewer for the full
five-year retention period (bokføringsloven § 13).
"""

from __future__ import annotations

from datetime import datetime

from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import as_utc as _as_utc
from myntos.core.formatting import format_decimal as _fmt_dec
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
    _kroner,
    _Page,
)
from myntos.domain.faktura.pdf import (
    truncate as _truncate,
)
from myntos.domain.faktura.pdf import (
    wrap as _wrap,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.reise.errors import InvalidTravelClaimError
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TrackingSource
from myntos.domain.reise.rates import (
    FIRST_RATE_YEAR,
    LATEST_CONFIRMED_YEAR,
    RateScheme,
    foreign_diett_rate,
    rates_for_year,
)
from myntos.domain.reise.service import ClaimItemView, ClaimView

CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN


def _format_dt(value: datetime | None) -> str:
    if value is None:
        return "-"
    local = _as_utc(value).astimezone(_OSLO)
    return local.strftime("%d.%m.%Y %H:%M")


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


def _format_time_hm(value: datetime | None) -> str | None:
    if value is None:
        return None
    local = _as_utc(value).astimezone(_OSLO)
    return local.strftime("%H:%M")


def _item_detail(item: ClaimItemView) -> str:
    if item.item_kind is ItemKind.KJORING:
        bits: list[str] = []
        t_start = _format_time_hm(item.started_at)
        t_end = _format_time_hm(item.ended_at)
        if t_start and t_end:
            bits.append(f"{t_start}-{t_end}")
        elif t_start:
            bits.append(t_start)
        if item.from_place or item.to_place:
            bits.append(f"{item.from_place or ''} -> {item.to_place or ''}".strip())
        if item.km is not None:
            bits.append(f"{_fmt_dec(item.km, max_decimals=2)} km")
        if item.odometer_start is not None and item.odometer_end is not None:
            odo_start = _fmt_dec(item.odometer_start, max_decimals=1)
            odo_end = _fmt_dec(item.odometer_end, max_decimals=1)
            bits.append(f"km-stand {odo_start}-{odo_end}")
        if item.vehicle_reg:
            bits.append(item.vehicle_reg)
        if item.tracking_source is TrackingSource.GPS:
            bits.append("GPS")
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
        item_rates = rates_for_year(item.occurred_on.year)
        base = (
            item_rates.diett[item.diett_type].label
            if item.diett_type is not None and item.diett_type in item_rates.diett
            else item.description
        )
        if item.country_code:
            try:
                dest_label = foreign_diett_rate(item.country_code, year=item.occurred_on.year).label
            except InvalidTravelClaimError:
                dest_label = None
            if dest_label:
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
    if company.orgnr:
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

    return min(left_y, right_y) - 10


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
        dep_local = (
            _as_utc(claim.departure_at).astimezone(_OSLO)
            if claim.departure_at is not None
            else None
        )
        raw_year = (
            claim.items[0].occurred_on.year
            if claim.items
            else (dep_local.year if dep_local is not None else LATEST_CONFIRMED_YEAR)
        )
        claim_year = max(FIRST_RATE_YEAR, raw_year)
        claim_rates = rates_for_year(claim_year)
        km_rate_str = f"{claim_rates.km_tax_free:.2f}".replace(".", ",")
        cap_km_str = f"{int(claim_rates.enk_km_cap):,}".replace(",", " ")
        page.text(
            MARGIN,
            y,
            f"ENK kjørebok: totalt {_fmt_dec(total_km, max_decimals=2)} km etter "
            f"{km_rate_str} kr/km "
            f"(grense < {cap_km_str} km/år per bil, bokføres konto 7080 mot 2060 Privatkonto).",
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
