"""Pure-Python OOXML (.xlsx) workbook export for one financial year.

Built solely with Python's standard library (``zipfile`` +
``xml.etree.ElementTree``), with zero third-party GPL dependencies. Every
monetary figure is serialized directly from :class:`decimal.Decimal` (no
floating-point round-trips) and every string cell is neutralized against
spreadsheet formula injection (cells beginning with ``=``, ``+``, ``-``,
``@``, ``\\t`` or ``\\r`` are prefixed with an apostrophe).

Sheets (in order):

1. ``Oversikt``: company metadata, year totals and key figures.
2. ``Saldobalanse``: trial balance per GL account (opening, movements, closing).
3. ``Resultatregnskap``: profit & loss accounts (NS 4102 classes 3 to 8).
4. ``Balanse``: balance sheet accounts (NS 4102 classes 1 to 2).
5. ``Hovedbok``: chronological posted general-ledger lines.
6. ``Kunder``: customer sub-ledger balances.
7. ``Leverandoerer``: supplier sub-ledger balances.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import as_utc
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.formatting import filename_orgnr
from myntos.core.xml_safe import serialize_xml_bytes, strip_illegal_xml_chars
from myntos.saft.export import ZERO, AuditFile, PartyKind

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

SHEET_NAMES: tuple[str, ...] = (
    "Oversikt",
    "Saldobalanse",
    "Resultatregnskap",
    "Balanse",
    "Hovedbok",
    "Kunder",
    "Leverandoerer",
)

_CENT = Decimal("0.01")

_NS_CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_DOC_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_OFFICE_DOC = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_REL_WORKSHEET = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_REL_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Style indices matching _styles_xml().
_STYLE_TEXT = 0
_STYLE_HEADER = 1
_STYLE_MONEY = 2
_STYLE_MONEY_BOLD = 3
_STYLE_TEXT_BOLD = 4
_STYLE_INT = 5


@dataclass(frozen=True)
class _Cell:
    value: str | Decimal | int | None
    style: int = _STYLE_TEXT


def sanitize_cell_text(value: str) -> str:
    """Strip illegal XML 1.0 chars (including surrogates/nonchars) and formula triggers."""
    cleaned = strip_illegal_xml_chars(value)
    if not cleaned:
        return ""
    stripped = cleaned.lstrip()
    if cleaned.startswith(_FORMULA_PREFIXES) or stripped.startswith(_FORMULA_PREFIXES):
        return f"'{cleaned}"
    return cleaned


def col_letters(index: int) -> str:
    """1-based column index to Excel column letters (1 -> 'A', 27 -> 'AA')."""
    chars: list[str] = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


_col_letters = col_letters


def _format_decimal(value: Decimal) -> str:
    quantized = value.quantize(_CENT)
    text = format(quantized, "f")
    return "0.00" if text == "-0.00" else text


def _build_sheet_xml(rows: Sequence[Sequence[_Cell]], col_widths: Sequence[float]) -> bytes:
    ws = ET.Element(f"{{{_NS_MAIN}}}worksheet")

    if col_widths:
        cols = ET.SubElement(ws, f"{{{_NS_MAIN}}}cols")
        for idx, width in enumerate(col_widths, start=1):
            ET.SubElement(
                cols,
                f"{{{_NS_MAIN}}}col",
                {
                    "min": str(idx),
                    "max": str(idx),
                    "width": f"{width:.1f}",
                    "customWidth": "1",
                },
            )

    sheet_data = ET.SubElement(ws, f"{{{_NS_MAIN}}}sheetData")
    for row_idx, row in enumerate(rows, start=1):
        row_el = ET.SubElement(sheet_data, f"{{{_NS_MAIN}}}row", {"r": str(row_idx)})
        for col_idx, cell in enumerate(row, start=1):
            if cell.value is None:
                continue
            ref = f"{_col_letters(col_idx)}{row_idx}"
            attrs: dict[str, str] = {"r": ref}
            if cell.style != _STYLE_TEXT:
                attrs["s"] = str(cell.style)
            if isinstance(cell.value, Decimal):
                cell_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                val_el = ET.SubElement(cell_el, f"{{{_NS_MAIN}}}v")
                val_el.text = _format_decimal(cell.value)
            elif isinstance(cell.value, int) and not isinstance(cell.value, bool):
                cell_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                val_el = ET.SubElement(cell_el, f"{{{_NS_MAIN}}}v")
                val_el.text = str(cell.value)
            else:
                attrs["t"] = "inlineStr"
                cell_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                is_el = ET.SubElement(cell_el, f"{{{_NS_MAIN}}}is")
                t_el = ET.SubElement(is_el, f"{{{_NS_MAIN}}}t")
                safe = sanitize_cell_text(str(cell.value))
                if safe and (safe[0].isspace() or safe[-1].isspace()):
                    t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                t_el.text = safe

    return serialize_xml_bytes(ws, default_namespace=_NS_MAIN, xml_declaration=True)


def _content_types_xml(sheet_count: int) -> bytes:
    types = ET.Element(f"{{{_NS_CONTENT_TYPES}}}Types")
    ET.SubElement(
        types,
        f"{{{_NS_CONTENT_TYPES}}}Default",
        {
            "Extension": "rels",
            "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
        },
    )
    ET.SubElement(
        types,
        f"{{{_NS_CONTENT_TYPES}}}Default",
        {"Extension": "xml", "ContentType": "application/xml"},
    )
    ET.SubElement(
        types,
        f"{{{_NS_CONTENT_TYPES}}}Override",
        {
            "PartName": "/xl/workbook.xml",
            "ContentType": (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
            ),
        },
    )
    ET.SubElement(
        types,
        f"{{{_NS_CONTENT_TYPES}}}Override",
        {
            "PartName": "/xl/styles.xml",
            "ContentType": (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
            ),
        },
    )
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            types,
            f"{{{_NS_CONTENT_TYPES}}}Override",
            {
                "PartName": f"/xl/worksheets/sheet{idx}.xml",
                "ContentType": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
                ),
            },
        )
    return serialize_xml_bytes(types, default_namespace=_NS_CONTENT_TYPES, xml_declaration=True)


def _root_rels_xml() -> bytes:
    rels = ET.Element(f"{{{_NS_RELS}}}Relationships")
    ET.SubElement(
        rels,
        f"{{{_NS_RELS}}}Relationship",
        {"Id": "rId1", "Type": _REL_OFFICE_DOC, "Target": "xl/workbook.xml"},
    )
    return serialize_xml_bytes(rels, default_namespace=_NS_RELS, xml_declaration=True)


def _workbook_xml(names: Sequence[str]) -> bytes:
    wb = ET.Element(f"{{{_NS_MAIN}}}workbook")
    sheets = ET.SubElement(wb, f"{{{_NS_MAIN}}}sheets")
    for idx, name in enumerate(names, start=1):
        ET.SubElement(
            sheets,
            f"{{{_NS_MAIN}}}sheet",
            {"name": name, "sheetId": str(idx), f"{{{_NS_DOC_RELS}}}id": f"rId{idx}"},
        )
    return serialize_xml_bytes(
        wb,
        default_namespace=_NS_MAIN,
        namespaces={"r": _NS_DOC_RELS},
        xml_declaration=True,
    )


def _workbook_rels_xml(sheet_count: int) -> bytes:
    rels = ET.Element(f"{{{_NS_RELS}}}Relationships")
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            rels,
            f"{{{_NS_RELS}}}Relationship",
            {
                "Id": f"rId{idx}",
                "Type": _REL_WORKSHEET,
                "Target": f"worksheets/sheet{idx}.xml",
            },
        )
    ET.SubElement(
        rels,
        f"{{{_NS_RELS}}}Relationship",
        {
            "Id": f"rId{sheet_count + 1}",
            "Type": _REL_STYLES,
            "Target": "styles.xml",
        },
    )
    return serialize_xml_bytes(rels, default_namespace=_NS_RELS, xml_declaration=True)


def _styles_xml() -> bytes:
    ss = ET.Element(f"{{{_NS_MAIN}}}styleSheet")

    fonts = ET.SubElement(ss, f"{{{_NS_MAIN}}}fonts", {"count": "2"})
    f0 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f0, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f0, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    f1 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f1, f"{{{_NS_MAIN}}}b")
    ET.SubElement(f1, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f1, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})

    # OOXML requires fills[0]=none and fills[1]=gray125 before custom fills.
    fills = ET.SubElement(ss, f"{{{_NS_MAIN}}}fills", {"count": "3"})
    fl0 = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
    ET.SubElement(fl0, f"{{{_NS_MAIN}}}patternFill", {"patternType": "none"})
    fl1 = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
    ET.SubElement(fl1, f"{{{_NS_MAIN}}}patternFill", {"patternType": "gray125"})
    fl2 = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
    pf2 = ET.SubElement(fl2, f"{{{_NS_MAIN}}}patternFill", {"patternType": "solid"})
    ET.SubElement(pf2, f"{{{_NS_MAIN}}}fgColor", {"rgb": "FFEAEAEA"})
    ET.SubElement(pf2, f"{{{_NS_MAIN}}}bgColor", {"indexed": "64"})

    borders = ET.SubElement(ss, f"{{{_NS_MAIN}}}borders", {"count": "1"})
    b0 = ET.SubElement(borders, f"{{{_NS_MAIN}}}border")
    for side in ("left", "right", "top", "bottom", "diagonal"):
        ET.SubElement(b0, f"{{{_NS_MAIN}}}{side}")

    cs_xfs = ET.SubElement(ss, f"{{{_NS_MAIN}}}cellStyleXfs", {"count": "1"})
    ET.SubElement(
        cs_xfs,
        f"{{{_NS_MAIN}}}xf",
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"},
    )

    # Indices 0..5 matching _STYLE_* constants.
    xfs = ET.SubElement(ss, f"{{{_NS_MAIN}}}cellXfs", {"count": "6"})
    ET.SubElement(
        xfs,
        f"{{{_NS_MAIN}}}xf",
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0", "xfId": "0"},
    )
    ET.SubElement(
        xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "1",
            "fillId": "2",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
        },
    )
    ET.SubElement(
        xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "4",
            "fontId": "0",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyNumberFormat": "1",
        },
    )
    ET.SubElement(
        xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "4",
            "fontId": "1",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyNumberFormat": "1",
        },
    )
    ET.SubElement(
        xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "1",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
        },
    )
    ET.SubElement(
        xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "3",
            "fontId": "0",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyNumberFormat": "1",
        },
    )
    return serialize_xml_bytes(ss, default_namespace=_NS_MAIN, xml_declaration=True)


def _header_row(titles: Sequence[str]) -> list[_Cell]:
    return [_Cell(title, _STYLE_HEADER) for title in titles]


def workbook_filename(orgnr: str | None, year: int, *, company_id: int | None = None) -> str:
    """Download filename for the single-year Excel workbook."""
    digits = filename_orgnr(orgnr, company_id=company_id)
    return f"regnskap_{digits}_{year}.xlsx"


def build_workbook(audit: AuditFile) -> bytes:
    """Build a standards-compliant OOXML ``.xlsx`` workbook from an :class:`AuditFile`."""
    account_desc = {acc.account_id: acc.description for acc in audit.accounts}
    party_names = {(p.kind, p.party_id): p.name for p in audit.parties}

    # Per-account period movements from entries.
    period_debit: dict[str, Decimal] = defaultdict(lambda: ZERO)
    period_credit: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for entry in audit.entries:
        for line in entry.lines:
            period_debit[line.account_id] += line.debit
            period_credit[line.account_id] += line.credit

    # --- Sheet 2: Saldobalanse ------------------------------------------------------
    saldobalanse_rows: list[list[_Cell]] = [
        _header_row(
            (
                "Kontonr",
                "Kontonavn",
                "Gruppering",
                "Næringskode",
                "IB Debet",
                "IB Kredit",
                "Periode Debet",
                "Periode Kredit",
                "UB Debet",
                "UB Kredit",
                "UB Netto",
            )
        )
    ]
    tot_ib_d = ZERO
    tot_ib_c = ZERO
    tot_p_d = ZERO
    tot_p_c = ZERO
    tot_ub_d = ZERO
    tot_ub_c = ZERO

    for acc in audit.accounts:
        ib_net = acc.opening.net
        ib_d = max(ZERO, ib_net)
        ib_c = -ib_net if ib_net < ZERO else ZERO
        p_d = period_debit[acc.account_id]
        p_c = period_credit[acc.account_id]
        ub_net = acc.closing.net
        ub_d = max(ZERO, ub_net)
        ub_c = -ub_net if ub_net < ZERO else ZERO
        if ib_d == ZERO and ib_c == ZERO and p_d == ZERO and p_c == ZERO and ub_net == ZERO:
            continue
        tot_ib_d += ib_d
        tot_ib_c += ib_c
        tot_p_d += p_d
        tot_p_c += p_c
        tot_ub_d += ub_d
        tot_ub_c += ub_c
        saldobalanse_rows.append(
            [
                _Cell(acc.account_id),
                _Cell(acc.description),
                _Cell(acc.grouping_category or ""),
                _Cell(acc.grouping_code or ""),
                _Cell(ib_d, _STYLE_MONEY),
                _Cell(ib_c, _STYLE_MONEY),
                _Cell(p_d, _STYLE_MONEY),
                _Cell(p_c, _STYLE_MONEY),
                _Cell(ub_d, _STYLE_MONEY),
                _Cell(ub_c, _STYLE_MONEY),
                _Cell(ub_net, _STYLE_MONEY),
            ]
        )
    saldobalanse_rows.append(
        [
            _Cell("Sum", _STYLE_TEXT_BOLD),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(tot_ib_d, _STYLE_MONEY_BOLD),
            _Cell(tot_ib_c, _STYLE_MONEY_BOLD),
            _Cell(tot_p_d, _STYLE_MONEY_BOLD),
            _Cell(tot_p_c, _STYLE_MONEY_BOLD),
            _Cell(tot_ub_d, _STYLE_MONEY_BOLD),
            _Cell(tot_ub_c, _STYLE_MONEY_BOLD),
            _Cell(tot_ub_d - tot_ub_c, _STYLE_MONEY_BOLD),
        ]
    )

    # --- Sheet 3: Resultatregnskap (NS 4102 classes 3-8, excluding 88xx/89xx AVS) ---
    resultat_rows: list[list[_Cell]] = [
        _header_row(("Kontonr", "Kontonavn", "Klasse", "Beløp (NOK)"))
    ]
    total_income = ZERO
    total_expense = ZERO
    total_result = ZERO
    for acc in audit.accounts:
        if not acc.account_id or acc.account_id[0] not in {"3", "4", "5", "6", "7", "8"}:
            continue
        # Year-end profit/loss dispositions (AVS on 88xx/89xx: 8800, 8920, 8960, 8990)
        # transfer the year's net result into equity and are not operating/financial
        # expenses; counting them here would cancel a closed year's profit to 0.00.
        if acc.account_id.startswith(("88", "89")):
            continue
        # Credit minus debit: positive = income, negative = cost.
        amount = period_credit[acc.account_id] - period_debit[acc.account_id]
        if amount == ZERO:
            continue
        cls_char = acc.account_id[0]
        if cls_char == "3" or (cls_char == "8" and acc.account_id.startswith("80")):
            total_income += amount
            cls_label = "Inntekt"
        else:
            total_expense += -amount
            cls_label = "Kostnad / finans"
        total_result += amount
        resultat_rows.append(
            [
                _Cell(acc.account_id),
                _Cell(acc.description),
                _Cell(cls_label),
                _Cell(amount, _STYLE_MONEY),
            ]
        )
    resultat_rows.append(
        [
            _Cell("Sum", _STYLE_TEXT_BOLD),
            _Cell("Netto resultat (inntekt minus kostnad)", _STYLE_TEXT_BOLD),
            _Cell(""),
            _Cell(total_result, _STYLE_MONEY_BOLD),
        ]
    )

    # --- Sheet 4: Balanse (NS 4102 classes 1-2) -------------------------------------
    balanse_rows: list[list[_Cell]] = [
        _header_row(("Kontonr", "Kontonavn", "Gruppe", "IB (NOK)", "UB (NOK)"))
    ]
    total_assets = ZERO
    total_eq_liab = ZERO
    for acc in audit.accounts:
        if not acc.account_id or acc.account_id[0] not in {"1", "2"}:
            continue
        ib_val = acc.opening.net
        ub_val = acc.closing.net
        if ib_val == ZERO and ub_val == ZERO:
            continue
        if acc.account_id[0] == "1":
            group = "Eiendeler"
            total_assets += ub_val
        elif acc.account_id.startswith("20"):
            group = "Egenkapital"
            total_eq_liab += -ub_val
        else:
            group = "Gjeld"
            total_eq_liab += -ub_val
        balanse_rows.append(
            [
                _Cell(acc.account_id),
                _Cell(acc.description),
                _Cell(group),
                _Cell(ib_val, _STYLE_MONEY),
                _Cell(ub_val, _STYLE_MONEY),
            ]
        )
    balanse_rows.append(
        [
            _Cell("Sum", _STYLE_TEXT_BOLD),
            _Cell("Sum eiendeler (UB)", _STYLE_TEXT_BOLD),
            _Cell(""),
            _Cell(None),
            _Cell(total_assets, _STYLE_MONEY_BOLD),
        ]
    )
    balanse_rows.append(
        [
            _Cell("Sum", _STYLE_TEXT_BOLD),
            _Cell("Sum egenkapital og gjeld (UB)", _STYLE_TEXT_BOLD),
            _Cell(""),
            _Cell(None),
            _Cell(total_eq_liab, _STYLE_MONEY_BOLD),
        ]
    )

    # --- Sheet 5: Hovedbok ----------------------------------------------------------
    hovedbok_rows: list[list[_Cell]] = [
        _header_row(
            (
                "Dato",
                "Bilagsnr",
                "Journal",
                "Linje",
                "Kontonr",
                "Kontonavn",
                "Beskrivelse",
                "Part",
                "Mva-kode",
                "Debet",
                "Kredit",
            )
        )
    ]
    flat_entries = sorted(
        (
            (entry.gl_posting_date, journal.journal_id, entry.transaction_id, entry)
            for journal in audit.journals
            for entry in journal.entries
        ),
        key=lambda item: (item[0], item[1], item[2]),
    )
    for _, journal_id, _, entry in flat_entries:
        for line in entry.lines:
            if line.customer_id:
                party_ref: str | None = line.customer_id
                party_name = party_names.get((PartyKind.CUSTOMER, line.customer_id), "")
            elif line.supplier_id:
                party_ref = line.supplier_id
                party_name = party_names.get((PartyKind.SUPPLIER, line.supplier_id), "")
            else:
                party_ref = None
                party_name = ""
            party_label = f"{party_ref} {party_name}".strip() if party_ref else ""
            hovedbok_rows.append(
                [
                    _Cell(entry.gl_posting_date.isoformat()),
                    _Cell(entry.transaction_id),
                    _Cell(journal_id),
                    _Cell(line.record_id),
                    _Cell(line.account_id),
                    _Cell(account_desc.get(line.account_id, "")),
                    _Cell(line.description or entry.description),
                    _Cell(party_label),
                    _Cell(line.tax.code if line.tax is not None else ""),
                    _Cell(line.debit, _STYLE_MONEY),
                    _Cell(line.credit, _STYLE_MONEY),
                ]
            )
    hovedbok_rows.append(
        [
            _Cell("Sum", _STYLE_TEXT_BOLD),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(""),
            _Cell(audit.total_debit, _STYLE_MONEY_BOLD),
            _Cell(audit.total_credit, _STYLE_MONEY_BOLD),
        ]
    )

    # --- Sheets 6 & 7: Kunder & Leverandoerer ---------------------------------------
    def _party_sheet(kind: PartyKind) -> list[list[_Cell]]:
        rows: list[list[_Cell]] = [
            _header_row(
                (
                    "Nr",
                    "Navn",
                    "Org.nr.",
                    "Poststed",
                    "Reskontrokonto",
                    "IB Debet",
                    "IB Kredit",
                    "UB Debet",
                    "UB Kredit",
                    "UB Netto",
                )
            )
        ]
        sum_ib_d = ZERO
        sum_ib_c = ZERO
        sum_ub_d = ZERO
        sum_ub_c = ZERO
        for party in audit.parties:
            if party.kind is not kind:
                continue
            for bal in party.all_balance_accounts:
                ib_net = bal.opening.net
                ub_net = bal.closing.net
                ib_d = max(ZERO, ib_net)
                ib_c = -ib_net if ib_net < ZERO else ZERO
                ub_d = max(ZERO, ub_net)
                ub_c = -ub_net if ub_net < ZERO else ZERO
                sum_ib_d += ib_d
                sum_ib_c += ib_c
                sum_ub_d += ub_d
                sum_ub_c += ub_c
                rows.append(
                    [
                        _Cell(party.party_id),
                        _Cell(party.name),
                        _Cell(party.orgnr or ""),
                        _Cell(party.address.city or ""),
                        _Cell(bal.account_id),
                        _Cell(ib_d, _STYLE_MONEY),
                        _Cell(ib_c, _STYLE_MONEY),
                        _Cell(ub_d, _STYLE_MONEY),
                        _Cell(ub_c, _STYLE_MONEY),
                        _Cell(ub_net, _STYLE_MONEY),
                    ]
                )
        rows.append(
            [
                _Cell("Sum", _STYLE_TEXT_BOLD),
                _Cell(""),
                _Cell(""),
                _Cell(""),
                _Cell(""),
                _Cell(sum_ib_d, _STYLE_MONEY_BOLD),
                _Cell(sum_ib_c, _STYLE_MONEY_BOLD),
                _Cell(sum_ub_d, _STYLE_MONEY_BOLD),
                _Cell(sum_ub_c, _STYLE_MONEY_BOLD),
                _Cell(sum_ub_d - sum_ub_c, _STYLE_MONEY_BOLD),
            ]
        )
        return rows

    kunder_rows = _party_sheet(PartyKind.CUSTOMER)
    leverandorer_rows = _party_sheet(PartyKind.SUPPLIER)

    # --- Sheet 1: Oversikt ----------------------------------------------------------
    customer_count = sum(1 for p in audit.parties if p.kind is PartyKind.CUSTOMER)
    supplier_count = sum(1 for p in audit.parties if p.kind is PartyKind.SUPPLIER)
    created_local = as_utc(audit.created_at).astimezone(_OSLO)

    oversikt_rows: list[list[_Cell]] = [
        _header_row(("Felt", "Verdi")),
        [
            _Cell("Selskap" if audit.company.orgnr else "Navn", _STYLE_TEXT_BOLD),
            _Cell(audit.company.name),
        ],
        *(
            [[_Cell("Organisasjonsnummer", _STYLE_TEXT_BOLD), _Cell(audit.company.orgnr)]]
            if audit.company.orgnr
            else [[_Cell("Type", _STYLE_TEXT_BOLD), _Cell("Privatperson uten org.nr.")]]
        ),
        [_Cell("Regnskapsår", _STYLE_TEXT_BOLD), _Cell(audit.year, _STYLE_INT)],
        [_Cell("Periode fra", _STYLE_TEXT_BOLD), _Cell(audit.start.isoformat())],
        [_Cell("Periode til", _STYLE_TEXT_BOLD), _Cell(audit.end.isoformat())],
        [_Cell("Eksportert", _STYLE_TEXT_BOLD), _Cell(created_local.strftime("%Y-%m-%d %H:%M:%S"))],
        [_Cell("Programvare", _STYLE_TEXT_BOLD), _Cell(f"Myntos {audit.software_version}")],
        [_Cell("Antall bilag", _STYLE_TEXT_BOLD), _Cell(len(audit.entries), _STYLE_INT)],
        [_Cell("Antall kontoer", _STYLE_TEXT_BOLD), _Cell(len(audit.accounts), _STYLE_INT)],
        [_Cell("Antall kunder", _STYLE_TEXT_BOLD), _Cell(customer_count, _STYLE_INT)],
        [_Cell("Antall leverandører", _STYLE_TEXT_BOLD), _Cell(supplier_count, _STYLE_INT)],
        [
            _Cell("Sum debet i hovedbok (NOK)", _STYLE_TEXT_BOLD),
            _Cell(audit.total_debit, _STYLE_MONEY),
        ],
        [
            _Cell("Sum kredit i hovedbok (NOK)", _STYLE_TEXT_BOLD),
            _Cell(audit.total_credit, _STYLE_MONEY),
        ],
        [
            _Cell("Drifts- og finansinntekter (NOK)", _STYLE_TEXT_BOLD),
            _Cell(total_income, _STYLE_MONEY),
        ],
        [
            _Cell("Kostnader og finansposter (NOK)", _STYLE_TEXT_BOLD),
            _Cell(total_expense, _STYLE_MONEY),
        ],
        [_Cell("Netto resultat (NOK)", _STYLE_TEXT_BOLD), _Cell(total_result, _STYLE_MONEY_BOLD)],
        [_Cell("Sum eiendeler UB (NOK)", _STYLE_TEXT_BOLD), _Cell(total_assets, _STYLE_MONEY)],
        [
            _Cell("Sum egenkapital og gjeld UB (NOK)", _STYLE_TEXT_BOLD),
            _Cell(total_eq_liab, _STYLE_MONEY),
        ],
    ]

    sheets_payloads = (
        _build_sheet_xml(oversikt_rows, (34.0, 42.0)),
        _build_sheet_xml(
            saldobalanse_rows, (10.0, 36.0, 26.0, 14.0, 14.0, 14.0, 14.0, 14.0, 14.0, 14.0, 14.0)
        ),
        _build_sheet_xml(resultat_rows, (10.0, 38.0, 18.0, 16.0)),
        _build_sheet_xml(balanse_rows, (10.0, 38.0, 18.0, 16.0, 16.0)),
        _build_sheet_xml(
            hovedbok_rows, (12.0, 14.0, 10.0, 8.0, 10.0, 28.0, 38.0, 26.0, 10.0, 14.0, 14.0)
        ),
        _build_sheet_xml(kunder_rows, (14.0, 32.0, 14.0, 18.0, 14.0, 14.0, 14.0, 14.0, 14.0, 14.0)),
        _build_sheet_xml(
            leverandorer_rows, (14.0, 32.0, 14.0, 18.0, 14.0, 14.0, 14.0, 14.0, 14.0, 14.0)
        ),
    )

    zip_time = _zip_datetime(audit.created_at)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:

        def _put(path: str, data: bytes) -> None:
            info = zipfile.ZipInfo(filename=path, date_time=zip_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)

        _put("[Content_Types].xml", _content_types_xml(len(SHEET_NAMES)))
        _put("_rels/.rels", _root_rels_xml())
        _put("xl/workbook.xml", _workbook_xml(SHEET_NAMES))
        _put("xl/_rels/workbook.xml.rels", _workbook_rels_xml(len(SHEET_NAMES)))
        _put("xl/styles.xml", _styles_xml())
        for idx, sheet_xml in enumerate(sheets_payloads, start=1):
            _put(f"xl/worksheets/sheet{idx}.xml", sheet_xml)

    return buf.getvalue()
