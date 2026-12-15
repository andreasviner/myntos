"""Visual style presets and bilingual labels for invoice PDF rendering."""

from __future__ import annotations

from dataclasses import dataclass

from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PDF_STYLE,
    PdfStyle,
    SalesDocument,
)

from .metrics import _Rgb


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
