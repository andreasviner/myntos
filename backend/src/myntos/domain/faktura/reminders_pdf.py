"""Pure-Python printable Norwegian PDF for payment reminders and inkassovarsel.

Reuses the base-14 Helvetica WinAnsi builder from :mod:`myntos.domain.faktura.pdf`
so Myntos keeps zero external PDF dependencies and every archived notice stays
readable for the five-year retention period (bokføringsloven § 13).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from myntos.domain.faktura.compliance import describe_markings
from myntos.domain.faktura.models import ReminderKind, SalesDocument
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _kroner,
    _Page,
    wrap,
)
from myntos.domain.faktura.vat import percent
from myntos.domain.ledger.posting import ZERO

# Mandatory statutory notice under inkassoloven § 9 (inkassovarsel).
INKASSOVARSEL_STATUTORY_TEXT = (
    "Dersom beløpet ikke betales innen fristen, kan kravet bli sendt til inkasso, "
    "noe som vil medføre ytterligere kostnader."
)

_TITLES: dict[ReminderKind, str] = {
    ReminderKind.BETALINGSPAMINNELSE: "BETALINGSPÅMINNELSE",
    ReminderKind.PURRING: "PURRING",
    ReminderKind.INKASSOVARSEL: "INKASSOVARSEL",
}


def filename_for_reminder(document: SalesDocument, kind: ReminderKind, sequence_no: int) -> str:
    """Deterministic archived filename for one issued reminder PDF."""
    number = document.document_number or str(document.id)
    return f"{kind.value}-faktura-{number}-{sequence_no}.pdf"


def _intro_text(document: SalesDocument, kind: ReminderKind) -> str:
    number = document.document_number or str(document.id)
    due = document.due_date.isoformat() if document.due_date is not None else "forfallsdato"
    if kind is ReminderKind.BETALINGSPAMINNELSE:
        return (
            f"Vi kan ikke se å ha mottatt betaling for faktura {number}, som forfalt {due}. "
            "Dersom betalingen allerede er utført, kan du se bort fra denne påminnelsen."
        )
    if kind is ReminderKind.PURRING:
        return (
            f"Faktura {number} med forfallsdato {due} er fortsatt ikke registrert betalt. "
            "Vi ber om at utestående beløp betales innen ny forfallsdato."
        )
    return (
        f"Faktura {number} med forfallsdato {due} er fortsatt ikke registrert betalt. "
        "Dette er et inkassovarsel i henhold til inkassoloven § 9."
    )


def _format_rate_pct(rate: Decimal) -> str:
    """Format an annual interest fraction (e.g. 0.122500) as Norwegian percentage text."""
    return str(percent(rate)).replace(".", ",")


def render_reminder(
    *,
    document: SalesDocument,
    kind: ReminderKind,
    sequence_no: int,
    sent_date: date,
    new_due_date: date,
    invoice_total: Decimal,
    previously_paid: Decimal,
    prior_charges: Decimal,
    principal_amount: Decimal,
    fee_amount: Decimal,
    interest_amount: Decimal,
    interest_rate: Decimal,
    interest_days: int,
    total_amount: Decimal,
    note: str | None = None,
) -> bytes:
    """Render one Norwegian payment reminder, purring, or inkassovarsel as A4 PDF."""
    page = _Page()
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN
    content_width = PAGE_WIDTH - 2 * MARGIN

    # Seller block (left) and document title (right).
    title = _TITLES[kind]
    page.text(MARGIN, top - 4, document.seller_name, size=14, bold=True)
    page.right(right, top - 4, title, size=14, bold=True)

    y: float = top - 22
    for value in (
        document.seller_address_line,
        " ".join(filter(None, (document.seller_postal_code, document.seller_city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    suffix = " MVA" if document.seller_vat_registered else ""
    page.text(MARGIN, y, f"Org.nr. {document.seller_orgnr}{suffix}", size=8.5)
    y -= 11
    for marking in describe_markings(document):
        if marking != "Kreditnota":
            page.text(MARGIN, y, marking, size=8.5, bold=True)
            y -= 11

    # Right metadata block referencing the original invoice and new deadline.
    meta: list[tuple[str, str, bool]] = [
        ("Oppr. faktura", document.document_number or str(document.id), True),
        ("Varsel nr.", str(sequence_no), False),
    ]
    if document.issue_date is not None:
        meta.append(("Fakturadato", document.issue_date.isoformat(), False))
    if document.due_date is not None:
        meta.append(("Oppr. forfall", document.due_date.isoformat(), False))
    meta.append(("Utstedt", sent_date.isoformat(), False))
    meta.append(("Ny forfallsdato", new_due_date.isoformat(), True))

    meta_y: float = top - 24
    for label, value, is_bold in meta:
        page.right(right - 95, meta_y, label, size=8.5)
        page.right(right, meta_y, value, size=8.5, bold=is_bold)
        meta_y -= 12

    # Buyer block.
    y = min(y, meta_y) - 14
    page.text(MARGIN, y, "Til", size=7.5)
    y -= 13
    buyer_y = y
    page.text(MARGIN, y, document.buyer_name, size=10, bold=True)
    y -= 12
    for value in (
        document.buyer_address_line,
        " ".join(filter(None, (document.buyer_postal_code, document.buyer_city))),
        f"Org.nr. {document.buyer_orgnr}" if document.buyer_orgnr else None,
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    details = []
    if document.buyer_reference:
        details.append(("Deres referanse", document.buyer_reference))
    if document.order_reference:
        details.append(("Ordrenummer", document.order_reference))
    detail_y = buyer_y
    for label, value in details:
        wrapped = wrap(value, 8.5, 130)
        if not wrapped:
            continue
        page.text(right - 205, detail_y, label, size=7.5)
        for index, line in enumerate(wrapped):
            if index:
                detail_y -= 10.5
            page.right(right, detail_y, line, size=8.5)
        detail_y -= 13

    # Intro text.
    y = min(y, detail_y) - 18
    for line in wrap(_intro_text(document, kind), 9, content_width):
        page.text(MARGIN, y, line, size=9)
        y -= 13

    # Breakdown table.
    y -= 10
    vat_col_x = right - 95
    page.text(MARGIN, y, "Spesifikasjon", size=8, bold=True)
    page.right(vat_col_x, y, "Mva", size=8, bold=True)
    page.right(right, y, "Beløp NOK", size=8, bold=True)
    page.line(MARGIN, y - 5, right)
    y -= 18

    doc_no = document.document_number or str(document.id)
    rows: list[tuple[str, str, Decimal, bool]] = [
        (f"Opprinnelig fakturabeløp (faktura {doc_no})", "", invoice_total, False),
    ]
    if previously_paid > ZERO:
        rows.append(("Tidligere innbetalt", "", -previously_paid, False))
    if prior_charges > ZERO:
        rows.append(("Tidligere påløpte purregebyr og renter", "0 %", prior_charges, False))
    if previously_paid > ZERO or prior_charges > ZERO:
        rows.append(("Gjenstående hovedstol", "", principal_amount, False))
    if fee_amount > ZERO:
        rows.append(("Purregebyr (inkassoforskriften § 1-2)", "0 %", fee_amount, False))
    if interest_amount > ZERO:
        rate_text = _format_rate_pct(interest_rate)
        day_word = "dag" if interest_days == 1 else "dager"
        rows.append(
            (
                f"Forsinkelsesrente ({interest_days} {day_word}, {rate_text} % p.a.)",
                "0 %",
                interest_amount,
                False,
            )
        )

    for label, vat_label, amount, is_bold in rows:
        page.text(MARGIN, y, label, size=9, bold=is_bold)
        if vat_label:
            page.right(vat_col_x, y, vat_label, size=9)
        page.right(right, y, _kroner(amount), size=9, bold=is_bold)
        y -= 15

    # Total line.
    y -= 4
    page.line(MARGIN, y + 10, right, width=0.75, grey=0.4)
    page.text(MARGIN, y - 5, "Totalt å betale", size=11, bold=True)
    page.right(right, y - 5, f"{_kroner(total_amount)} kr", size=11, bold=True)
    y -= 28

    if fee_amount > ZERO or interest_amount > ZERO or prior_charges > ZERO:
        page.text(
            MARGIN,
            y,
            "Purregebyr og forsinkelsesrente er unntatt merverdiavgift (mval. § 3-6).",
            size=8,
        )
        y -= 18

    # Mandatory statutory inkassovarsel notice (inkassoloven § 9).
    if kind is ReminderKind.INKASSOVARSEL:
        page.line(MARGIN, y + 6, right, width=0.75, grey=0.5)
        y -= 8
        page.text(MARGIN, y, "Inkassovarsel (inkassoloven § 9)", size=9.5, bold=True)
        y -= 14
        for line in wrap(INKASSOVARSEL_STATUTORY_TEXT, 9, content_width):
            page.text(MARGIN, y, line, size=9, bold=True)
            y -= 13
        y -= 4
        page.line(MARGIN, y + 6, right, width=0.75, grey=0.5)
        y -= 14

    if note and note.strip():
        for line in wrap(note.strip(), 8.5, content_width):
            page.text(MARGIN, y, line, size=8.5)
            y -= 12
        y -= 8

    # Payment details block.
    payment_parts = []
    if document.seller_bank_account:
        payment_parts.append(f"Kontonummer {document.seller_bank_account}")
    if document.payment_reference:
        payment_parts.append(f"KID {document.payment_reference}")
    payment_parts.append(f"Ny forfallsdato {new_due_date.isoformat()}")
    page.text(MARGIN, y, "   ".join(payment_parts), size=9.5, bold=True)

    return _build_pdf([page])
