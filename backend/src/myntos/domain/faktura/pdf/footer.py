"""Invoice PDF footer: VAT breakdown, totals, NOK restatement, notes, payment block, and sizing."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from myntos.core.formatting import format_decimal, format_document_date
from myntos.domain.faktura.models import PdfStyle, SalesDocument, SalesDocumentLine
from myntos.domain.faktura.totals import DocumentTotals, nok_restatement
from myntos.domain.faktura.vat import VatCategory, percent
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import is_test_document_number

from .canvas import _Page
from .header import (
    COLUMNS,
    _currency,
    _draw_rule,
    _effective_kid,
    _format_rate,
    _kroner,
)
from .metrics import MARGIN, PAGE_WIDTH, wrap
from .styles import _labels, _lang, _style_of, _StyleSpec


def _draw_payment_block(
    page: _Page,
    document: SalesDocument,
    y: float,
    *,
    labels: dict[str, str],
    spec: _StyleSpec,
    is_test: bool = False,
) -> float:
    """Render account number, KID (or draft placeholder), due date, and optional IBAN/BIC."""
    if document.is_credit_note:
        return y
    right = PAGE_WIDTH - MARGIN
    is_test_doc = is_test or is_test_document_number(document.document_number)
    kid_value = None if is_test_doc else _effective_kid(document, labels)
    seller_iban = getattr(document, "seller_iban", None)
    seller_bic = getattr(document, "seller_bic", None)

    columns: list[tuple[str, str]] = []
    if document.seller_bank_account:
        columns.append((labels["account"], document.seller_bank_account))
    if kid_value is not None:
        columns.append((labels["kid"], kid_value))
    if document.due_date is not None:
        columns.append((labels["due"], format_document_date(document.due_date, _lang(document))))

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
    is_test: bool = False,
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
                f" ({labels['rate_date'].lower()} {format_document_date(rate_date, lang)})"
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
        for reason_line in _exemption_reason_lines(computed, serif=serif):
            page.text(MARGIN, y, reason_line, size=7.5, rgb=active.muted_rgb)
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

    y = _draw_payment_block(page, document, y, labels=labels, spec=active, is_test=is_test)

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
    rate_str = format_decimal(rate_percent, decimal_sep="." if lang == "en" else ",")
    if lang == "en":
        if category is VatCategory.STANDARD:
            return f"Standard VAT, {rate_str} %"
        return {
            VatCategory.ZERO_RATED: "Zero-rated (0 %)",
            VatCategory.EXEMPT: "VAT exempt",
            VatCategory.EXPORT: "Export (0 %)",
            VatCategory.REVERSE_CHARGE: "Reverse charge",
            VatCategory.OUT_OF_SCOPE: "Outside VAT scope",
            VatCategory.EEA_SUPPLY: "Intra-EEA supply",
        }[category]
    if category is VatCategory.STANDARD:
        return f"Avgiftspliktig omsetning, {rate_str} %"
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


def _exemption_reason_lines(computed: DocumentTotals, *, serif: bool = False) -> list[str]:
    """Wrap exemption reasons to page content width so combined reasons never clip."""
    lines: list[str] = []
    for reason in _exemption_reasons(computed):
        lines.extend(wrap(reason, 7.5, PAGE_WIDTH - 2 * MARGIN, serif=serif))
    return lines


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
        + 10 * len(_exemption_reason_lines(computed, serif=serif))
        + 11 * extra_note_lines
    )


def _row_height(line: SalesDocumentLine, *, spec: _StyleSpec | None = None) -> float:
    """How much vertical room one line needs, discount note included."""
    base = spec.row_step if spec is not None else 14.0
    return base + (10 if line.discount_rate > ZERO else 0)
