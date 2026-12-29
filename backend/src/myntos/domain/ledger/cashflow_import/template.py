"""Company-tailored Excel (``.xlsx``) import template builder for In and out."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.core.clock import oslo_today, utc_now
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.i18n import Language
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from myntos.domain.mva.codes import CodeKind, kind_of

from .catalogue import _company_active_catalogue
from .constants import (
    _DATA_VALIDATION_LAST_ROW,
    _EN_TAX_DESCRIPTIONS,
    _STYLE_BANNER,
    _STYLE_EXAMPLE,
    _STYLE_EXAMPLE_MONEY,
    _STYLE_HEADER,
    _STYLE_MONEY,
    _STYLE_NOTE,
    _STYLE_TIP,
    category_label_for_language,
    category_note_for_language,
)
from .xlsx_xml import (
    _build_worksheet_xml,
    _Cell,
    _content_types_xml,
    _DataValidation,
    _root_rels_xml,
    _styles_xml,
    _workbook_rels_xml,
    _workbook_xml,
)


def _vat_side_label(kind: CodeKind | None, lang: Language) -> str:
    if lang == "en":
        if kind is CodeKind.UTGAAENDE:
            return "Sales (In)"
        if kind is CodeKind.INNGAAENDE:
            return "Purchases (Out)"
        if kind is CodeKind.OMVENDT:
            return "Reverse charge (Out)"
        return "Both (In / Out)"
    if kind is CodeKind.UTGAAENDE:
        return "Salg (Inn)"
    if kind is CodeKind.INNGAAENDE:
        return "Kjøp (Ut)"
    if kind is CodeKind.OMVENDT:
        return "Omvendt avgiftsplikt (Ut)"
    return "Begge (Inn / Ut)"


async def build_cashflow_template_xlsx(
    db: AsyncSession,
    *,
    company: Company,
    lang: Language = "nb",
    today: date | None = None,
) -> bytes:
    """Build a company-tailored OOXML ``.xlsx`` import template for In and out."""
    on_date = today or oslo_today()
    (
        registered,
        _active_by_number,
        _acct_types,
        active_types,
        allowed_seeds,
    ) = await _company_active_catalogue(db, company=company, on_date=on_date)
    year = on_date.year
    is_en = lang == "en"

    # Put everyday (non-refund) categories first, then refunds/credit notes.
    ordered_types = sorted(
        active_types,
        key=lambda t: (
            1 if t.is_refund else 0,
            0 if t.direction is CashFlowDirection.UT else 1,
            t.account_number,
            t.code,
        ),
    )

    sheet1_name = "In and out" if is_en else "Inn og ut"
    sheet2_name = "Categories" if is_en else "Kategorier"
    sheet3_name = "VAT codes" if is_en else "MVA-koder"

    # Pick realistic example rows that exist in this company's active catalogue.
    by_code = {t.code: t for t in ordered_types}
    ex_out = (
        by_code.get("datakostnad")
        or by_code.get("annen_kostnad")
        or next((t for t in ordered_types if t.direction is CashFlowDirection.UT), None)
    )
    ex_in = (
        by_code.get("salg_hoy_sats" if registered else "salg_utenfor_loven")
        or by_code.get("salg_utenfor_loven")
        or by_code.get("annen_inntekt")
        or next((t for t in ordered_types if t.direction is CashFlowDirection.INN), None)
    )

    brand = brand_name()
    if is_en:
        banner = (
            f"{brand} In and out import template. Do not rename, reorder, or delete the column "
            "headers in row 3, or the import may fail. Replace or delete the example rows below."
        )
        tip = (
            "Date: YYYY-MM-DD (or DD.MM.YYYY). Direction: In or Out. Amount: incl. VAT "
            "(positive number). Leave VAT amount blank to calculate automatically, or enter "
            "the exact VAT from the invoice (for mixed VAT, invoice rounding, or VAT-free "
            "deductions). Payment method: Bank, Credit card (2385), or Cash."
        )
        headers = [
            "Date",
            "Direction",
            "Category",
            "Description",
            "Amount incl. VAT",
            "VAT code",
            "VAT amount",
            "Counterparty",
            "Payment method",
        ]
    else:
        banner = (
            f"{brand} importmal for Inn og ut. Ikke endre, flytt eller slett kolonneoverskriftene "
            "i rad 3, ellers kan importen feile. Slett eller skriv over eksempelradene under."
        )
        tip = (
            "Dato: ÅÅÅÅ-MM-DD (eller DD.MM.ÅÅÅÅ). Retning: Inn eller Ut. Beløp: inkl. mva "
            "(positivt tall). La MVA-beløp stå tomt for automatisk beregning, eller skriv inn "
            "faktisk mva fra fakturaen (ved delvis mva, øresavrunding eller avgiftsfrie fradrag). "
            "Betalt via: Bankkonto, Kredittkort (2385) eller Kontant."
        )
        headers = [
            "Dato",
            "Retning",
            "Kategori",
            "Beskrivelse",
            "Beløp inkl. mva",
            "MVA-kode",
            "MVA-beløp",
            "Motpart",
            "Betalt via",
        ]

    sheet1_rows: list[list[_Cell]] = [
        [_Cell(banner, _STYLE_BANNER)] + [_Cell("", _STYLE_BANNER)] * 8,
        [_Cell(tip, _STYLE_TIP)] + [_Cell("", _STYLE_TIP)] * 8,
        [_Cell(h, _STYLE_HEADER) for h in headers],
    ]

    if ex_out is not None:
        out_vat = vatstatus.default_tax_code(ex_out.default_tax_code, registered)
        sheet1_rows.append(
            [
                _Cell(f"{year}-01-15", _STYLE_EXAMPLE),
                _Cell("Out" if is_en else "Ut", _STYLE_EXAMPLE),
                _Cell(category_label_for_language(ex_out, lang), _STYLE_EXAMPLE),
                _Cell(
                    "Monthly software subscription" if is_en else "Månedlig programvareabonnement",
                    _STYLE_EXAMPLE,
                ),
                _Cell(Decimal("1250.00"), _STYLE_EXAMPLE_MONEY),
                _Cell(out_vat, _STYLE_EXAMPLE),
                _Cell(None, _STYLE_EXAMPLE_MONEY),
                _Cell("Skyhost AS", _STYLE_EXAMPLE),
                _Cell("Bank" if is_en else "Bankkonto", _STYLE_EXAMPLE),
            ]
        )
    if ex_in is not None:
        in_vat = vatstatus.default_tax_code(ex_in.default_tax_code, registered)
        sheet1_rows.append(
            [
                _Cell(f"{year}-01-20", _STYLE_EXAMPLE),
                _Cell("In" if is_en else "Inn", _STYLE_EXAMPLE),
                _Cell(category_label_for_language(ex_in, lang), _STYLE_EXAMPLE),
                _Cell(
                    "Consulting services January" if is_en else "Konsulenttjenester januar",
                    _STYLE_EXAMPLE,
                ),
                _Cell(Decimal("12500.00"), _STYLE_EXAMPLE_MONEY),
                _Cell(in_vat, _STYLE_EXAMPLE),
                _Cell(None, _STYLE_EXAMPLE_MONEY),
                _Cell("Example Customer AS" if is_en else "Eksempel Kunde AS", _STYLE_EXAMPLE),
                _Cell("Bank" if is_en else "Bankkonto", _STYLE_EXAMPLE),
            ]
        )

    # Sheet 2: active company categories
    cat_headers = (
        ["Direction", "Category", "Code", "Account", "Default VAT", "Notes"]
        if is_en
        else ["Retning", "Kategori", "Kode", "Konto", "Standard MVA", "Forklaring"]
    )
    sheet2_rows: list[list[_Cell]] = [[_Cell(h, _STYLE_HEADER) for h in cat_headers]]
    for entry in ordered_types:
        dir_label = (
            ("In" if entry.direction is CashFlowDirection.INN else "Out")
            if is_en
            else ("Inn" if entry.direction is CashFlowDirection.INN else "Ut")
        )
        default_vat = vatstatus.default_tax_code(entry.default_tax_code, registered)
        sheet2_rows.append(
            [
                _Cell(dir_label),
                _Cell(category_label_for_language(entry, lang)),
                _Cell(entry.code),
                _Cell(entry.account_number),
                _Cell(default_vat),
                _Cell(category_note_for_language(entry, lang), _STYLE_NOTE),
            ]
        )

    # Sheet 3: allowed VAT codes
    vat_headers = (
        ["VAT code", "Rate (%)", "Applies to", "Description"]
        if is_en
        else ["MVA-kode", "Sats (%)", "Gjelder", "Beskrivelse"]
    )
    sheet3_rows: list[list[_Cell]] = [[_Cell(h, _STYLE_HEADER) for h in vat_headers]]
    for seed in allowed_seeds:
        rate_pct = (seed.rate * Decimal("100")).quantize(Decimal("0.01"))
        desc = _EN_TAX_DESCRIPTIONS.get(seed.code, seed.description) if is_en else seed.description
        sheet3_rows.append(
            [
                _Cell(seed.code),
                _Cell(rate_pct, _STYLE_MONEY),
                _Cell(_vat_side_label(kind_of(seed.code), lang)),
                _Cell(desc, _STYLE_NOTE),
            ]
        )

    # Dropdown validations for rows 4..503 on Sheet 1
    validations: list[_DataValidation] = [
        _DataValidation(
            sqref=f"B4:B{_DATA_VALIDATION_LAST_ROW}",
            formula1='"In,Out"' if is_en else '"Inn,Ut"',
            prompt_title="Direction" if is_en else "Retning",
            prompt="Choose In or Out." if is_en else "Velg Inn eller Ut.",
        ),
        _DataValidation(
            sqref=f"I4:I{_DATA_VALIDATION_LAST_ROW}",
            formula1='"Bank,Credit card,Cash"' if is_en else '"Bankkonto,Kredittkort,Kontant"',
            prompt_title="Payment method" if is_en else "Betalt via",
            prompt=(
                "Choose Bank, Credit card, or Cash."
                if is_en
                else "Velg Bankkonto, Kredittkort eller Kontant."
            ),
        ),
    ]
    if len(sheet2_rows) > 1:
        validations.append(
            _DataValidation(
                sqref=f"C4:C{_DATA_VALIDATION_LAST_ROW}",
                formula1=f"'{sheet2_name}'!$B$2:$B${len(sheet2_rows)}",
                prompt_title="Category" if is_en else "Kategori",
                prompt=(
                    "Pick a category from the list (or enter a 4-digit account number)."
                    if is_en
                    else "Velg en kategori fra listen (eller skriv et 4-sifret kontonummer)."
                ),
            )
        )
    if len(sheet3_rows) > 1:
        validations.append(
            _DataValidation(
                sqref=f"F4:F{_DATA_VALIDATION_LAST_ROW}",
                formula1=f"'{sheet3_name}'!$A$2:$A${len(sheet3_rows)}",
                prompt_title="VAT code" if is_en else "MVA-kode",
                prompt=(
                    "Pick a VAT code or leave blank for the category default."
                    if is_en
                    else "Velg mva-kode eller la feltet stå tomt for standard."
                ),
            )
        )

    sheet1_xml = _build_worksheet_xml(
        sheet1_rows,
        col_widths=(14.0, 12.0, 34.0, 38.0, 18.0, 12.0, 16.0, 26.0, 16.0),
        freeze_rows=3,
        row_heights={1: 28.0, 2: 36.0, 3: 24.0},
        merges=("A1:I1", "A2:I2"),
        validations=validations,
        tab_selected=True,
    )
    sheet2_xml = _build_worksheet_xml(
        sheet2_rows,
        col_widths=(12.0, 38.0, 28.0, 10.0, 14.0, 56.0),
        freeze_rows=1,
        row_heights={1: 24.0},
    )
    sheet3_xml = _build_worksheet_xml(
        sheet3_rows,
        col_widths=(12.0, 12.0, 24.0, 52.0),
        freeze_rows=1,
        row_heights={1: 24.0},
    )

    buf = io.BytesIO()
    ts = _zip_datetime(utc_now())

    def _write_member(zf: zipfile.ZipFile, name: str, data: bytes) -> None:
        info = zipfile.ZipInfo(name, date_time=ts)
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, data)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _write_member(zf, "[Content_Types].xml", _content_types_xml(3))
        _write_member(zf, "_rels/.rels", _root_rels_xml())
        _write_member(zf, "xl/workbook.xml", _workbook_xml((sheet1_name, sheet2_name, sheet3_name)))
        _write_member(zf, "xl/_rels/workbook.xml.rels", _workbook_rels_xml(3))
        _write_member(zf, "xl/styles.xml", _styles_xml())
        _write_member(zf, "xl/worksheets/sheet1.xml", sheet1_xml)
        _write_member(zf, "xl/worksheets/sheet2.xml", sheet2_xml)
        _write_member(zf, "xl/worksheets/sheet3.xml", sheet3_xml)

    return buf.getvalue()
