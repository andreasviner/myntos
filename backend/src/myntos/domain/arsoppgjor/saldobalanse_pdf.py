"""Pure-Python A4 PDF rendering for an archived opening-balance saldobalanse.

Bokføringsloven § 13 requires primary documentation for every posted voucher,
including the opening balance brought over from a previous accounting system.
Rendering the imported saldobalanse as a clean, multi-page A4 PDF (carrying the
source filename, SHA-256 digest of the source file, and every debit/credit
line) lets Myntos archive it directly in the append-only bilag store attached
to the posted ``IB`` voucher, compatible with every PDF viewer and thumbnailer.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, wrap
from myntos.domain.ledger.models import Company, Transaction

_OSLO = ZoneInfo("Europe/Oslo")
_RIGHT_X = PAGE_WIDTH - MARGIN
_ZERO = Decimal("0.00")


def _fmt_orgnr(orgnr: str) -> str:
    digits = "".join(ch for ch in orgnr if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return orgnr


def _fmt_money(amount: Decimal) -> str:
    whole, _, cents = f"{amount:,.2f}".partition(".")
    return f"{whole.replace(',', ' ')},{cents}"


def render_saldobalanse_pdf(
    *,
    company: Company,
    transaction: Transaction,
    year: int,
    source_kind: str,
    source_filename: str | None = None,
    source_sha256: str | None = None,
    archived_at: datetime | None = None,
) -> bytes:
    """Render a posted opening-balance voucher and its source metadata as an A4 PDF."""
    title = f"Saldobalanse / Inngående balanse {year}"
    subtitle = (
        f"{company.name}  |  Org.nr. {_fmt_orgnr(company.orgnr)}  |  "
        f"Bilag {transaction.transaction_id} ({transaction.transaction_date:%d.%m.%Y})"
    )
    pages: list[_Page] = []
    y = 0.0

    col_account = MARGIN
    col_name = MARGIN + 52
    col_debit_right = _RIGHT_X - 95
    col_credit_right = _RIGHT_X
    desc_width = col_debit_right - col_name - 78

    def draw_table_header(page: _Page) -> None:
        nonlocal y
        page.text(col_account, y, "Konto", size=9, bold=True)
        page.text(col_name, y, "Kontonavn / tekst", size=9, bold=True)
        page.right(col_debit_right, y, "Debet (NOK)", size=9, bold=True)
        page.right(col_credit_right, y, "Kredit (NOK)", size=9, bold=True)
        page.line(MARGIN, y - 4, _RIGHT_X, width=0.6, grey=0.45)
        y -= 16

    def new_page(*, first: bool = False) -> _Page:
        nonlocal y
        page = _Page()
        pages.append(page)
        top = PAGE_HEIGHT - MARGIN
        if first:
            page.text(MARGIN, top, title, size=13, bold=True)
            page.text(MARGIN, top - 17, subtitle, size=9)
            page.line(MARGIN, top - 26, _RIGHT_X, width=0.8, grey=0.35)
            y = top - 42
        else:
            page.text(MARGIN, top, title, size=9, bold=True)
            page.right(_RIGHT_X, top, f"Bilag {transaction.transaction_id}", size=8.5)
            page.line(MARGIN, top - 8, _RIGHT_X, width=0.5, grey=0.7)
            y = top - 24
            draw_table_header(page)
        return page

    def ensure(height: float) -> _Page:
        if y - height < MARGIN + 24:
            return new_page()
        return pages[-1]

    page = new_page(first=True)

    # Source metadata block (bokføringsloven § 13 traceability).
    kind_labels = {
        "saldobalanse": "Importert fra saldobalanse (CSV)",
        "saft": "Importert fra SAF-T Financial",
        "manuell": "Registrert inngående balanse",
    }
    meta_rows: list[tuple[str, str]] = [
        ("Kilde:", kind_labels.get(source_kind, source_kind)),
        ("Regnskapsår:", str(year)),
        ("Bilagsdato:", transaction.transaction_date.strftime("%d.%m.%Y")),
    ]
    if source_filename:
        meta_rows.append(("Opprinnelig fil:", source_filename))
    if source_sha256:
        meta_rows.append(("Kilde SHA-256:", source_sha256))
    if archived_at is not None:
        local = (
            archived_at.replace(tzinfo=ZoneInfo("UTC"))
            if archived_at.tzinfo is None
            else archived_at
        ).astimezone(_OSLO)
        meta_rows.append(("Arkivert:", local.strftime("%d.%m.%Y kl. %H:%M:%S")))

    for label, value in meta_rows:
        page.text(MARGIN, y, label, size=8.5, bold=True)
        for idx, wrapped_line in enumerate(wrap(value, 8.5, _RIGHT_X - (MARGIN + 92))):
            if idx > 0:
                y -= 11
                page = ensure(12)
            page.text(MARGIN + 92, y, wrapped_line, size=8.5)
        y -= 12.5

    y -= 8
    draw_table_header(page)

    ordered_lines = sorted(
        transaction.lines,
        key=lambda li: (int(li.record_id) if (li.record_id or "").isdigit() else 0, li.id),
    )
    total_debit = _ZERO
    total_credit = _ZERO

    for line in ordered_lines:
        account_number = line.account.account_number
        account_desc = line.account.description
        line_desc = (line.description or "").strip()
        party = line.party
        debit: Decimal = line.debit
        credit: Decimal = line.credit

        total_debit += debit
        total_credit += credit

        label = account_desc
        if party is not None:
            label = f"{account_desc} ({party.name})"
        elif line_desc and line_desc.lower() not in {
            account_desc.lower(),
            "inngående balanse",
        }:
            label = f"{account_desc} - {line_desc}"

        wrapped_desc = wrap(label, 8.5, max(desc_width, 120.0)) or [""]
        row_height = max(13.0, len(wrapped_desc) * 11.0 + 2.0)
        page = ensure(row_height)
        page.text(col_account, y, account_number, size=8.5)
        page.text(col_name, y, wrapped_desc[0], size=8.5)
        if debit > _ZERO:
            page.right(col_debit_right, y, _fmt_money(debit), size=8.5)
        if credit > _ZERO:
            page.right(col_credit_right, y, _fmt_money(credit), size=8.5)
        for extra in wrapped_desc[1:]:
            y -= 11.0
            page.text(col_name, y, extra, size=8.5)
        y -= 13.0

    # Totals row
    page = ensure(24)
    page.line(MARGIN, y + 6, _RIGHT_X, width=0.6, grey=0.35)
    y -= 4
    page.text(col_account, y, "Sum", size=9, bold=True)
    page.right(col_debit_right, y, _fmt_money(total_debit), size=9, bold=True)
    page.right(col_credit_right, y, _fmt_money(total_credit), size=9, bold=True)

    # Footer on every page
    total_pages = len(pages)
    footer_date = (
        archived_at.astimezone(_OSLO).date() if archived_at else datetime.now(_OSLO).date()
    ).strftime("%d.%m.%Y")
    for number, p in enumerate(pages, start=1):
        p.line(MARGIN, MARGIN + 12, _RIGHT_X, width=0.4, grey=0.75)
        p.text(
            MARGIN,
            MARGIN,
            f"Primærdokumentasjon inngående balanse (bokføringsloven § 13) - {footer_date}",
            size=7.5,
        )
        p.right(_RIGHT_X, MARGIN, f"Side {number} av {total_pages}", size=7.5)

    return _build_pdf(pages)
