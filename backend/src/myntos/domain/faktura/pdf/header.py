"""Invoice PDF header, table header, formatting helpers, and column geometry."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.core.formatting import format_document_date, format_kroner, format_orgnr
from myntos.domain.faktura.compliance import describe_markings
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    PdfStyle,
    SalesDocument,
)
from myntos.domain.faktura.totals import effective_exchange_rate
from myntos.domain.ledger.country import country_name
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import is_test_document_number

from .canvas import _Page, masthead, right_column_left
from .metrics import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _Rgb, text_width, wrap
from .styles import _labels, _style_of, _StyleSpec

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage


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
    is_test: bool = False,
) -> float:
    """The seller block, optional logo, title block and buyer block. Returns the next y."""
    active = spec or _style_of(document)
    serif = active.serif
    labels = _labels(document)
    is_test_doc = is_test or is_test_document_number(document.document_number)
    top = PAGE_HEIGHT - MARGIN - (10.0 if is_test_doc else 0.0)
    right = PAGE_WIDTH - MARGIN

    if not is_test_doc and active.top_bar_height > 0 and active.top_bar_rgb is not None:
        page.rect(
            0,
            PAGE_HEIGHT - active.top_bar_height,
            PAGE_WIDTH,
            active.top_bar_height,
            fill_rgb=active.top_bar_rgb,
        )

    if is_test_doc:
        en = (getattr(document, "language", DEFAULT_LANGUAGE) or DEFAULT_LANGUAGE) == "en"
        if document.is_credit_note:
            raw_title = "TEST CREDIT NOTE" if en else "TESTKREDITNOTA"
        else:
            raw_title = "TEST INVOICE" if en else "TESTFAKTURA"
    else:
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
    if is_test_doc:
        en = (getattr(document, "language", DEFAULT_LANGUAGE) or DEFAULT_LANGUAGE) == "en"
        # Fiken-style test company: never print a statutory invoice number on
        # a practice PDF so it cannot be mistaken for a valid § 5-1 invoice.
        status_label = "Status"
        status_value = "Test (no invoice no.)" if en else "Test (ikke fakturanr.)"
        meta: list[tuple[str, str]] = [(status_label, status_value)]
        bold_meta_labels: set[str] = {status_label}
    else:
        meta = [(number_label, document.document_number or labels["draft"])]
        bold_meta_labels = {number_label}

    raw_lang = getattr(document, "language", DEFAULT_LANGUAGE) or DEFAULT_LANGUAGE
    lang = "en" if raw_lang == "en" else "nb"

    if document.issue_date is not None:
        meta.append((labels["issue_date"], format_document_date(document.issue_date, lang)))
    elif not document.is_issued:
        meta.append((labels["issue_date"], labels["draft"]))
        bold_meta_labels.add(labels["issue_date"])

    if document.delivery_date is not None:
        meta.append((labels["delivery_date"], format_document_date(document.delivery_date, lang)))
    if document.due_date is not None and not document.is_credit_note:
        meta.append((labels["due_date"], format_document_date(document.due_date, lang)))

    kid_value = None if is_test_doc else _effective_kid(document, labels)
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
            meta.append((labels["rate_date"], format_document_date(rate_date, lang)))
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
            MARGIN,
            y,
            f"Org.nr. {format_orgnr(document.seller_orgnr)}{suffix}",
            size=8.5,
            rgb=active.ink_rgb,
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
        f"Org.nr. {format_orgnr(document.buyer_orgnr)}" if document.buyer_orgnr else None,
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
