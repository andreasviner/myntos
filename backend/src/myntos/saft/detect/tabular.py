"""Tabular CSV and Excel (.xlsx) classification for export auto-detection."""

from __future__ import annotations

import re
from typing import Any, BinaryIO, Literal

from myntos.domain.arsoppgjor import saldobalanse
from myntos.domain.arsoppgjor.errors import InvalidSaldobalanseError
from myntos.saft import formats
from myntos.saft.detect.types import (
    _EXPENSE_META_HEADERS,
    _EXPENSE_SUPPLIER_HEADERS,
    _EXPORT_LABELS,
    _GL_ACCOUNT_HEADERS,
    _GL_DEBIT_CREDIT_HEADERS,
    _INVOICE_CUSTOMER_HEADERS,
    _INVOICE_META_HEADERS,
    _MAX_XLSX_SNIFF_BYTES,
    _PARTY_ADDRESS_HEADERS,
    _PARTY_NAME_HEADERS,
    _PARTY_STRONG_HEADERS,
    _PRODUCT_PRICE_OR_UNIT_HEADERS,
    _PRODUCT_STRONG_HEADERS,
    _SHEET_AMOUNT_HEADERS,
    _SHEET_DATE_HEADERS,
    DetectedFile,
    _infer_program_from_banner,
    _years_label,
)
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import identify_program, normalize_header, parse_date
from myntos.saft.xlsx_reader import read_xlsx


def _sniff_years_from_journal_rows(
    rows: list[list[str]], date_col: int, header_idx: int
) -> list[int]:
    years: set[int] = set()
    for row in rows[header_idx + 1 : header_idx + 200]:
        if date_col < len(row):
            d = parse_date(row[date_col])
            if d is not None and 2000 <= d.year <= 2100:
                years.add(d.year)
    return sorted(years)


def _looks_like_saldobalanse(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return False
    for idx, row in enumerate(rows[:20]):
        try:
            acct_col, _, _, _, _ = saldobalanse._find_columns(row)
        except InvalidSaldobalanseError:
            continue
        # Require at least one plausible account-number row below the header so
        # we don't misclassify empty or unrelated tables.
        for data_row in rows[idx + 1 : idx + 40]:
            if acct_col < len(data_row):
                token = data_row[acct_col].strip().split(" ", 1)[0]
                if re.match(r"^[1-8]\d{3}(?:\.\d+)?$", token):
                    return True
    return False


def _detect_invoices_or_expenses(
    rows: list[list[str]],
) -> tuple[Literal["invoices", "expenses"] | None, list[int], dict[str, Any]]:
    """Detect plain-language sales invoice or expense spreadsheets without GL debit/credit."""
    for idx, row in enumerate(rows[:10]):
        norm_cells = [normalize_header(c) for c in row]
        headers = {h for h in norm_cells if h}
        if len(headers) < 3 or idx + 1 >= len(rows):
            continue
        # Never hijack double-entry general ledger / journal sheets.
        if (headers & _GL_ACCOUNT_HEADERS) and (headers & _GL_DEBIT_CREDIT_HEADERS):
            continue
        if not (headers & _SHEET_AMOUNT_HEADERS):
            continue
        date_cols = [col_i for col_i, h in enumerate(norm_cells) if h in _SHEET_DATE_HEADERS]
        if not date_cols:
            continue
        years_set: set[int] = set()
        for data_row in rows[idx + 1 : idx + 200]:
            for col_i in date_cols:
                if col_i < len(data_row) and data_row[col_i].strip():
                    parsed = parse_date(data_row[col_i])
                    if parsed is not None and 2000 <= parsed.year <= 2100:
                        years_set.add(parsed.year)
        if not years_set:
            continue

        has_customer = bool(headers & _INVOICE_CUSTOMER_HEADERS)
        has_invoice_meta = bool(headers & _INVOICE_META_HEADERS)
        has_supplier = bool(headers & _EXPENSE_SUPPLIER_HEADERS)
        has_expense_meta = bool(headers & _EXPENSE_META_HEADERS)

        invoice_score = (3 if has_customer else 0) + (2 if has_invoice_meta else 0)
        expense_score = (3 if has_supplier else 0) + (2 if has_expense_meta else 0)
        sample_rows = len(rows) - idx - 1
        years_sorted = sorted(years_set)

        if expense_score >= 2 and expense_score > invoice_score:
            return "expenses", years_sorted, {"row_count_sample": sample_rows}
        if invoice_score >= 2 and not has_supplier and invoice_score >= expense_score:
            return "invoices", years_sorted, {"row_count_sample": sample_rows}
    return None, [], {}


def _detect_parties_or_products(
    rows: list[list[str]],
) -> tuple[Literal["parties", "products"] | None, dict[str, Any]]:
    """Inspect headers (scanning up to 10 banner rows) for customer/supplier or product lists."""
    for idx, row in enumerate(rows[:10]):
        headers = {normalize_header(c) for c in row if c.strip()}
        if len(headers) < 2 or idx + 1 >= len(rows):
            continue
        # Products: distinct SKU/product number or price + name columns
        has_prod_strong = bool(headers & _PRODUCT_STRONG_HEADERS)
        has_prod_price = bool(headers & _PRODUCT_PRICE_OR_UNIT_HEADERS)
        has_name = (
            bool(headers & _PARTY_NAME_HEADERS)
            or "produktnavn" in headers
            or "varenavn" in headers
            or "itemname" in headers
        )
        # Parties: distinct customer/supplier/orgnr/contact columns
        has_party_strong = bool(headers & _PARTY_STRONG_HEADERS)
        has_party_addr = bool(headers & _PARTY_ADDRESS_HEADERS)

        prod_score = (2 if has_prod_strong else 0) + (1 if has_prod_price else 0)
        party_score = (2 if has_party_strong else 0) + (1 if has_party_addr else 0)

        if party_score >= 2 and party_score >= prod_score and has_name:
            has_sup = bool(
                headers
                & {
                    "leverandornr",
                    "leverandornummer",
                    "leverandornavn",
                    "vendor",
                    "vendor_name",
                    "supplier_name",
                }
            )
            has_cust = bool(
                headers & {"kundenr", "kundenummer", "kundenavn", "customer", "customer_name"}
            )
            if has_sup and not has_cust:
                suggested = "leverandor"
            elif has_cust and not has_sup:
                suggested = "kunde"
            elif has_sup and has_cust:
                suggested = "blandet"
            else:
                suggested = "kunde"
            return "parties", {
                "suggested_party_type": suggested,
                "row_count_sample": len(rows) - idx - 1,
            }
        if prod_score >= 2 and has_name:
            return "products", {"row_count_sample": len(rows) - idx - 1}
    return None, {}


def _detect_xlsx(filename: str, stream: BinaryIO, size: int) -> DetectedFile:
    if size > _MAX_XLSX_SNIFF_BYTES:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="Excel-filen er større enn 50 MB. Eksporter ett år om gangen eller bruk SAF-T.",
        )
    stream.seek(0)
    raw = stream.read(_MAX_XLSX_SNIFF_BYTES + 1)
    if len(raw) > _MAX_XLSX_SNIFF_BYTES:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="Excel-filen er større enn 50 MB. Eksporter ett år om gangen eller bruk SAF-T.",
        )
    try:
        sheets = read_xlsx(raw)
    except InvalidSaftFileError as error:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary=f"Excel-filen kunne ikke leses: {error}.",
        )
    if not sheets:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="medium",
            summary="Regnearket har ingen regnskapsdata som Myntos gjenkjenner.",
        )

    sheet_names = [sheet.name for sheet in sheets]
    # 1. Hovedbok / Bilagsjournal workbook (e.g. Fiken Excel, PowerOffice, Xero, QuickBooks)
    picked = formats.pick_journal_sheet(sheets)
    if picked is not None:
        sheet, col_map = picked
        sheet_name = sheet.name
        rows = [list(r) for r in sheet.rows]
        years = _sniff_years_from_journal_rows(rows, col_map.date, col_map.header_row_index)
        prog_slug, prog_name = _infer_program_from_banner(rows, filename)
        if prog_slug is None and col_map.vendor_hint:
            found_vendor = identify_program(software=col_map.vendor_hint)
            if found_vendor is not None:
                prog_slug, prog_name = found_vendor.slug, found_vendor.name
            else:
                prog_name = col_map.vendor_hint
        if prog_slug is None and filename.lower().startswith("fiken"):
            prog_slug, prog_name = "fiken", "Fiken"
        who = f" fra {prog_name}" if prog_name else ""
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="journal_xlsx",
            export_type_label=_EXPORT_LABELS["journal_xlsx"],
            target_route="ledger_import",
            ledger_format="journal_xlsx",
            confidence="high",
            program_slug=prog_slug,
            program_name=prog_name,
            years=years,
            summary=(
                f"Hovedbok / bilagsjournal i Excel{who} (ark «{sheet_name}»)"
                f"{_years_label(years)}. Klar for gjennomgang og import til regnskapet."
            ),
            details={"sheet": sheet_name, "sheets": sheet_names},
        )

    # 2. Saldobalanse workbook
    for sheet in sheets:
        non_empty = [list(r) for r in sheet.rows if any(c.strip() for c in r)]
        if _looks_like_saldobalanse(non_empty):
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            who = f" fra {prog_name}" if prog_name else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="saldobalanse_xlsx",
                export_type_label=_EXPORT_LABELS["saldobalanse_xlsx"],
                target_route="saldobalanse",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    f"Saldobalanse i Excel{who} (ark «{sheet.name}»). "
                    "Kan brukes til å opprette inngående balanse."
                ),
                details={"sheet": sheet.name, "sheets": sheet_names},
            )

    # 3. Plain-language sales invoices or expenses workbook
    for sheet in sheets:
        non_empty = [list(r) for r in sheet.rows if any(c.strip() for c in r)]
        sheet_kind, sheet_years, sheet_meta = _detect_invoices_or_expenses(non_empty)
        if sheet_kind == "invoices":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="invoices_xlsx",
                export_type_label=_EXPORT_LABELS["invoices_xlsx"],
                target_route="invoices_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years,
                summary=(
                    f"Salgsfakturaer i Excel (ark «{sheet.name}»){_years_label(sheet_years)}. "
                    "Kan forhåndsvises og importeres som fakturautkast eller utstedte fakturaer."
                ),
                details={"sheet": sheet.name, **sheet_meta},
            )
        if sheet_kind == "expenses":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="expenses_xlsx",
                export_type_label=_EXPORT_LABELS["expenses_xlsx"],
                target_route="expenses_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years,
                summary=(
                    f"Utgifter eller leverandørfakturaer i Excel (ark «{sheet.name}»)"
                    f"{_years_label(sheet_years)}. "
                    "Kan forhåndsvises og importeres som betalte utgifter eller ubetalte fakturaer."
                ),
                details={"sheet": sheet.name, **sheet_meta},
            )

    # 4. Customers / Suppliers or Products workbook
    for sheet in sheets:
        non_empty = [list(r) for r in sheet.rows if any(c.strip() for c in r)]
        kind, meta = _detect_parties_or_products(non_empty)
        if kind == "parties":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="parties_xlsx",
                export_type_label=_EXPORT_LABELS["parties_xlsx"],
                target_route="parties",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    f"Kunde- eller leverandørliste i Excel (ark «{sheet.name}»). "
                    "Kan importeres direkte til kontaktregisteret."
                ),
                details={"sheet": sheet.name, **meta},
            )
        if kind == "products":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="products_xlsx",
                export_type_label=_EXPORT_LABELS["products_xlsx"],
                target_route="products",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    f"Produktliste i Excel (ark «{sheet.name}»). "
                    "Kan importeres direkte til produktregisteret."
                ),
                details={"sheet": sheet.name, **meta},
            )

    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="medium",
        summary=(
            "Regnearket inneholder verken hovedbok, saldobalanse, fakturaer, utgifter, "
            "kunder/leverandører eller produkter som Myntos gjenkjenner."
        ),
        details={"sheets": sheet_names},
    )
