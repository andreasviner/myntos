"""Pure-Python printable Norwegian PDF for payment reminders and inkassovarsel.

Reuses the base-14 Helvetica WinAnsi builder from :mod:`myntos.domain.faktura.pdf`
so Myntos keeps zero external PDF dependencies and every archived notice stays
readable for the five-year retention period (bokføringsloven § 13).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.core.formatting import format_document_date, format_orgnr
from myntos.core.i18n import Language, normalize_language
from myntos.domain.faktura.compliance import describe_markings
from myntos.domain.faktura.models import ReminderKind, SalesDocument
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _kroner,
    _Page,
    masthead,
    right_column_left,
    wrap,
)
from myntos.domain.faktura.portal_email import is_norwegian_bban
from myntos.domain.faktura.vat import percent
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import is_test_document_number

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage

# Mandatory statutory notice under inkassoloven § 9 (inkassovarsel).
INKASSOVARSEL_STATUTORY_TEXT = (
    "Dersom beløpet ikke betales innen fristen, kan kravet bli sendt til inkasso, "
    "noe som vil medføre ytterligere kostnader."
)
INKASSOVARSEL_STATUTORY_TEXT_EN = (
    "If the amount is not paid by the due date, the claim may be referred to debt collection, "
    "which will incur additional costs (Norwegian Debt Collection Act / inkassoloven § 9)."
)

_TITLES: dict[ReminderKind, str] = {
    ReminderKind.BETALINGSPAMINNELSE: "BETALINGSPÅMINNELSE",
    ReminderKind.PURRING: "PURRING",
    ReminderKind.INKASSOVARSEL: "INKASSOVARSEL",
}
_TITLES_EN: dict[ReminderKind, str] = {
    ReminderKind.BETALINGSPAMINNELSE: "PAYMENT REMINDER",
    ReminderKind.PURRING: "OVERDUE NOTICE",
    ReminderKind.INKASSOVARSEL: "DEBT COLLECTION NOTICE",
}


def filename_for_reminder(document: SalesDocument, kind: ReminderKind, sequence_no: int) -> str:
    """Deterministic archived filename for one issued reminder PDF."""
    number = document.document_number or str(document.id)
    return f"{kind.value}-faktura-{number}-{sequence_no}.pdf"


def _intro_text(document: SalesDocument, kind: ReminderKind, *, language: Language = "nb") -> str:
    number = document.document_number or str(document.id)
    if language == "en":
        due = (
            format_document_date(document.due_date, "en")
            if document.due_date is not None
            else "the due date"
        )
        if kind is ReminderKind.BETALINGSPAMINNELSE:
            return (
                f"We have not yet received payment for invoice {number}, which was due on {due}. "
                "If you have already made the payment, please disregard this reminder."
            )
        if kind is ReminderKind.PURRING:
            return (
                f"Invoice {number} with due date {due} remains unpaid. "
                "Please pay the outstanding amount by the new due date."
            )
        return (
            f"Invoice {number} with due date {due} remains unpaid. "
            "This is a statutory debt collection notice pursuant to the Norwegian Debt Collection "
            "Act (inkassoloven § 9)."
        )
    due = (
        format_document_date(document.due_date, "nb")
        if document.due_date is not None
        else "forfallsdato"
    )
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


def _format_rate_pct(rate: Decimal, *, language: Language = "nb") -> str:
    """Format an annual interest fraction (e.g. 0.122500) as percentage text."""
    raw = str(percent(rate))
    return raw if language == "en" else raw.replace(".", ",")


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
    language: Language | None = None,
    logo: LogoImage | None = None,
    is_test: bool = False,
    previously_credited: Decimal = ZERO,
) -> bytes:
    """Render one payment reminder, purring, or inkassovarsel as A4 PDF (nb or en)."""
    lang: Language = language or normalize_language(getattr(document, "language", "nb"))
    en = lang == "en"
    test_doc = is_test or is_test_document_number(document.document_number)
    page = _Page()
    if test_doc:
        page.diagonal_watermark("TEST")
        page.test_banner(
            "TEST DOCUMENT - NOT A VALID PAYMENT DEMAND (TEST COMPANY)"
            if en
            else "TESTDOKUMENT - IKKE ET GYLDIG BETALINGSKRAV (TESTFORETAK)"
        )
    top = PAGE_HEIGHT - MARGIN
    right = PAGE_WIDTH - MARGIN
    content_width = PAGE_WIDTH - 2 * MARGIN

    # Seller block with optional company logo (left) and document title (right).
    title = (_TITLES_EN if en else _TITLES)[kind]
    page.right(right, top - 4, title, size=14, bold=True)

    # Right metadata block referencing the original invoice and new deadline.
    # Built first: the seller's name beside a logo must stop short of it.
    meta: list[tuple[str, str, bool]] = [
        (
            "Orig. invoice" if en else "Oppr. faktura",
            document.document_number or str(document.id),
            True,
        ),
        ("Notice No." if en else "Varsel nr.", str(sequence_no), False),
    ]
    if document.issue_date is not None:
        meta.append(
            (
                "Invoice date" if en else "Fakturadato",
                format_document_date(document.issue_date, lang),
                False,
            )
        )
    if document.due_date is not None:
        meta.append(
            (
                "Orig. due date" if en else "Oppr. forfall",
                format_document_date(document.due_date, lang),
                False,
            )
        )
    meta.append(("Issued" if en else "Utstedt", format_document_date(sent_date, lang), False))
    meta.append(
        (
            "New due date" if en else "Ny forfallsdato",
            format_document_date(new_due_date, lang),
            True,
        )
    )

    y: float = masthead(
        page,
        document.seller_name,
        logo=logo,
        size=14,
        clear_of=right_column_left(
            title=title, title_size=14, label_right=right - 95, labels=(m[0] for m in meta)
        ),
    )
    for value in (
        document.seller_address_line,
        " ".join(filter(None, (document.seller_postal_code, document.seller_city))),
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    org_lbl = "Org. No." if en else "Org.nr."
    if document.seller_orgnr:
        suffix = " MVA" if document.seller_vat_registered else ""
        page.text(MARGIN, y, f"{org_lbl} {format_orgnr(document.seller_orgnr)}{suffix}", size=8.5)
        y -= 11
    for marking in describe_markings(document):
        if marking != "Kreditnota":
            page.text(MARGIN, y, marking, size=8.5, bold=True)
            y -= 11

    meta_y: float = top - 24
    for label, value, is_bold in meta:
        page.right(right - 95, meta_y, label, size=8.5)
        page.right(right, meta_y, value, size=8.5, bold=is_bold)
        meta_y -= 12

    # Buyer block.
    y = min(y, meta_y) - 14
    page.text(MARGIN, y, "To" if en else "Til", size=7.5)
    y -= 13
    buyer_y = y
    page.text(MARGIN, y, document.buyer_name, size=10, bold=True)
    y -= 12
    for value in (
        document.buyer_address_line,
        " ".join(filter(None, (document.buyer_postal_code, document.buyer_city))),
        f"{org_lbl} {format_orgnr(document.buyer_orgnr)}" if document.buyer_orgnr else None,
    ):
        if value:
            page.text(MARGIN, y, value, size=8.5)
            y -= 11

    details = []
    if document.buyer_reference:
        details.append(("Your reference" if en else "Deres referanse", document.buyer_reference))
    if document.order_reference:
        details.append(("Order number" if en else "Ordrenummer", document.order_reference))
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
    for line in wrap(_intro_text(document, kind, language=lang), 9, content_width):
        page.text(MARGIN, y, line, size=9)
        y -= 13

    # Breakdown table.
    y -= 10
    currency = (document.currency_code or "NOK").upper()
    vat_col_x = right - 95
    page.text(MARGIN, y, "Specification" if en else "Spesifikasjon", size=8, bold=True)
    page.right(vat_col_x, y, "VAT" if en else "Mva", size=8, bold=True)
    page.right(
        right,
        y,
        f"Amount {currency}" if en else f"Beløp {currency}",
        size=8,
        bold=True,
    )
    page.line(MARGIN, y - 5, right)
    y -= 18

    doc_no = document.document_number or str(document.id)
    rows: list[tuple[str, str, Decimal, bool]] = [
        (
            f"Original invoice amount (invoice {doc_no})"
            if en
            else f"Opprinnelig fakturabeløp (faktura {doc_no})",
            "",
            invoice_total,
            False,
        ),
    ]
    if previously_credited > ZERO:
        rows.append(
            (
                "Previously credited" if en else "Tidligere kreditert",
                "",
                -previously_credited,
                False,
            )
        )
    if previously_paid > ZERO:
        rows.append(
            ("Previously paid" if en else "Tidligere innbetalt", "", -previously_paid, False)
        )
    if prior_charges > ZERO:
        rows.append(
            (
                "Previously accrued reminder fees and interest"
                if en
                else "Tidligere påløpte purregebyr og renter",
                "0 %",
                prior_charges,
                False,
            )
        )
    if previously_credited > ZERO or previously_paid > ZERO or prior_charges > ZERO:
        rows.append(
            ("Remaining principal" if en else "Gjenstående hovedstol", "", principal_amount, False)
        )
    if fee_amount > ZERO:
        rows.append(
            (
                "Reminder fee (inkassoforskriften § 1-2)"
                if en
                else "Purregebyr (inkassoforskriften § 1-2)",
                "0 %",
                fee_amount,
                False,
            )
        )
    if interest_amount > ZERO:
        rate_text = _format_rate_pct(interest_rate, language=lang)
        if en:
            day_word = "day" if interest_days == 1 else "days"
            int_label = f"Late payment interest ({interest_days} {day_word}, {rate_text}% p.a.)"
        else:
            day_word = "dag" if interest_days == 1 else "dager"
            int_label = f"Forsinkelsesrente ({interest_days} {day_word}, {rate_text} % p.a.)"
        rows.append((int_label, "0 %", interest_amount, False))

    for label, vat_label, amount, is_bold in rows:
        page.text(MARGIN, y, label, size=9, bold=is_bold)
        if vat_label:
            page.right(vat_col_x, y, vat_label, size=9)
        page.right(right, y, _kroner(amount), size=9, bold=is_bold)
        y -= 15

    # Total line.
    y -= 4
    page.line(MARGIN, y + 10, right, width=0.75, grey=0.4)
    page.text(MARGIN, y - 5, "Total due" if en else "Totalt å betale", size=11, bold=True)
    if currency == "NOK":
        total_str = f"NOK {_kroner(total_amount)}" if en else f"{_kroner(total_amount)} kr"
    else:
        total_str = f"{currency} {_kroner(total_amount)}"
    page.right(right, y - 5, total_str, size=11, bold=True)
    y -= 28

    if fee_amount > ZERO or interest_amount > ZERO or prior_charges > ZERO:
        page.text(
            MARGIN,
            y,
            (
                "Reminder fees and late payment interest are exempt from VAT (mval. § 3-6)."
                if en
                else "Purregebyr og forsinkelsesrente er unntatt merverdiavgift (mval. § 3-6)."
            ),
            size=8,
        )
        y -= 18

    # Mandatory statutory inkassovarsel notice (inkassoloven § 9).
    if kind is ReminderKind.INKASSOVARSEL:
        page.line(MARGIN, y + 6, right, width=0.75, grey=0.5)
        y -= 8
        page.text(
            MARGIN,
            y,
            "Debt collection notice (inkassoloven § 9)"
            if en
            else "Inkassovarsel (inkassoloven § 9)",
            size=9.5,
            bold=True,
        )
        y -= 14
        statutory = INKASSOVARSEL_STATUTORY_TEXT_EN if en else INKASSOVARSEL_STATUTORY_TEXT
        for line in wrap(statutory, 9, content_width):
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
    has_norwegian_account = is_norwegian_bban(document.seller_bank_account)
    payment_parts = []
    if document.seller_bank_account and (has_norwegian_account or not document.seller_iban):
        acct_lbl = "Bank account" if en else "Kontonummer"
        payment_parts.append(f"{acct_lbl} {document.seller_bank_account}")
    if currency != "NOK" or en or not has_norwegian_account:
        if document.seller_iban:
            payment_parts.append(f"IBAN {format_iban(document.seller_iban)}")
        if document.seller_bic:
            payment_parts.append(f"BIC/SWIFT {document.seller_bic}")
    if document.payment_reference:
        payment_parts.append(f"KID {document.payment_reference}")
    due_lbl = "New due date" if en else "Ny forfallsdato"
    payment_parts.append(f"{due_lbl} {format_document_date(new_due_date, lang)}")
    for line in wrap("   ".join(payment_parts), 9.5, content_width):
        page.text(MARGIN, y, line, size=9.5, bold=True)
        y -= 13

    return _build_pdf([page], logo=logo)
