"""Pure-Python, DTD-safe OOXML (.xlsx) workbook reader.

Accounting programs across Norway and abroad (Fiken, PowerOffice Go, Luca
Regnskap, Conta, Visma, Uni Economy / DNB / SpareBank 1, Xero, QuickBooks)
export trial balances, general ledgers, customer/supplier lists, and product
catalogues as ``.xlsx`` spreadsheets.

Myntos keeps its dependency surface small and parses every external XML
document with Expat refusing DTDs and external entities (as
:mod:`myntos.saft.reader` and :mod:`myntos.domain.bank.camt` do). This module
reads ``.xlsx`` workbooks using only the Python standard library (``zipfile``
and ``xml.parsers.expat``), with strict bounds on uncompressed XML size, sheet
count, and row count.

Money stays ``Decimal``-clean: numeric cells are read as strings from ``<v>``
and never converted through float arithmetic. Excel date serial cells (detected
from ``xl/styles.xml`` built-in and custom number formats, supporting both the
1900 and 1904 date systems) are converted to ISO ``YYYY-MM-DD`` dates.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET
from xml.parsers import expat

from myntos.saft.errors import InvalidSaftFileError

#: Safety ceiling on total uncompressed XML bytes read from a single workbook.
MAX_XLSX_XML_BYTES = 100 * 1024 * 1024
#: Maximum worksheets read from one workbook.
MAX_XLSX_SHEETS = 50
#: Maximum rows read across a worksheet.
MAX_XLSX_ROWS = 300_000
#: Maximum columns per row (guards against sparse cell reference bombs like XFD1).
MAX_XLSX_COLS = 256
#: Maximum characters kept from a single cell or shared string.
MAX_XLSX_CELL_CHARS = 32_768
#: Maximum cumulative characters materialized across a workbook (stops shared-string bombs).
MAX_XLSX_MATERIALIZED_CHARS = 50_000_000

_ZIP_MAGIC = b"PK\x03\x04"
_CHUNK = 1024 * 1024

# Built-in OOXML date/datetime numFmtIds (ECMA-376 § 18.8.30).
_BUILTIN_DATE_FMT_IDS = frozenset(
    {
        14,
        15,
        16,
        17,
        18,
        19,
        20,
        21,
        22,
        27,
        28,
        29,
        30,
        31,
        32,
        33,
        34,
        35,
        36,
        45,
        46,
        47,
        50,
        51,
        52,
        53,
        54,
        55,
        56,
        57,
        58,
    }
)
_CELL_REF_RE = re.compile(r"^([A-Za-z]+)\d+$")
_DATE_FMT_TOKEN_RE = re.compile(r"(?:yy|dd|mm|d[./-]m|m[./-]d)", re.IGNORECASE)
_QUOTED_OR_BRACKETED_RE = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')


@dataclass(frozen=True)
class XlsxSheet:
    """One worksheet in an OOXML workbook, as plain text rows."""

    name: str
    rows: tuple[tuple[str, ...], ...]


class _DtdRefusedError(Exception):
    pass


def _refuse_dtd(*_: object) -> None:
    raise _DtdRefusedError


def _refuse_external(*_: object) -> int:
    raise _DtdRefusedError


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_xml(raw: bytes) -> ET.Element:
    """Parse XML bytes with Expat while refusing all DTDs and entity declarations."""
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _refuse_dtd
    parser.EntityDeclHandler = _refuse_dtd
    parser.UnparsedEntityDeclHandler = _refuse_dtd
    parser.NotationDeclHandler = _refuse_dtd
    parser.ExternalEntityRefHandler = _refuse_external
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(raw, True)
        return builder.close()
    except _DtdRefusedError as error:
        raise InvalidSaftFileError(
            "Excel-filen inneholder en DTD-deklarasjon og blir ikke lest"
        ) from error
    except expat.ExpatError as error:
        raise InvalidSaftFileError("Excel-filen inneholder ugyldig XML") from error


def _read_member_bounded(archive: zipfile.ZipFile, name: str, budget: list[int]) -> bytes:
    """Read one ZIP member without exceeding ``budget[0]`` remaining bytes."""
    try:
        info = archive.getinfo(name)
    except KeyError as error:
        raise InvalidSaftFileError(f"Excel-filen mangler {name}") from error
    if info.flag_bits & 0x1:
        raise InvalidSaftFileError("Excel-filen er passordbeskyttet og kan ikke leses")
    pieces: list[bytes] = []
    try:
        with archive.open(info) as member:
            while chunk := member.read(_CHUNK):
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    raise InvalidSaftFileError(
                        "Excel-filen pakker ut for mye XML og kan ikke leses"
                    )
                pieces.append(chunk)
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error, NotImplementedError) as error:
        raise InvalidSaftFileError("Excel-filen er skadet og kan ikke pakkes ut") from error
    return b"".join(pieces)


def is_xlsx(content: bytes) -> bool:
    """Whether ``content`` is an OOXML ``.xlsx`` spreadsheet archive."""
    if not content.startswith(_ZIP_MAGIC):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = {info.filename.lower() for info in archive.infolist()}
            return "xl/workbook.xml" in names
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error, NotImplementedError):
        return False


def _col_index(cell_ref: str) -> int | None:
    match = _CELL_REF_RE.match(cell_ref)
    if match is None:
        return None
    col = 0
    for ch in match.group(1).upper():
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return col - 1


def _is_date_format_code(code: str) -> bool:
    stripped = _QUOTED_OR_BRACKETED_RE.sub("", code)
    # Exclude numeric/currency/percentage formats that happen to have text.
    if "#" in stripped or "%" in stripped or "0.0" in stripped or "0,0" in stripped:
        return False
    return _DATE_FMT_TOKEN_RE.search(stripped) is not None


def _read_date_style_indices(archive: zipfile.ZipFile, budget: list[int]) -> set[int]:
    """Return 0-based ``cellXfs`` indices whose format code represents a date."""
    names = {info.filename for info in archive.infolist()}
    if "xl/styles.xml" not in names:
        return set()
    root = _parse_xml(_read_member_bounded(archive, "xl/styles.xml", budget))
    custom_date_ids: set[int] = set()
    for elem in root.iter():
        if _local(elem.tag) == "numFmt":
            fmt_id_raw = elem.attrib.get("numFmtId", "")
            fmt_code = elem.attrib.get("formatCode", "")
            if fmt_id_raw.isdigit() and _is_date_format_code(fmt_code):
                custom_date_ids.add(int(fmt_id_raw))
    date_xf_indices: set[int] = set()
    for elem in root.iter():
        if _local(elem.tag) == "cellXfs":
            idx = 0
            for child in elem:
                if _local(child.tag) != "xf":
                    continue
                fmt_id_raw = child.attrib.get("numFmtId", "")
                if fmt_id_raw.isdigit():
                    fmt_id = int(fmt_id_raw)
                    if fmt_id in _BUILTIN_DATE_FMT_IDS or fmt_id in custom_date_ids:
                        date_xf_indices.add(idx)
                idx += 1
            break
    return date_xf_indices


def _read_shared_strings(archive: zipfile.ZipFile, budget: list[int]) -> list[str]:
    names = {info.filename for info in archive.infolist()}
    if "xl/sharedStrings.xml" not in names:
        return []
    root = _parse_xml(_read_member_bounded(archive, "xl/sharedStrings.xml", budget))
    strings: list[str] = []
    for child in root:
        if _local(child.tag) != "si":
            continue
        parts: list[str] = []
        total = 0
        for elem in child.iter():
            if _local(elem.tag) == "t" and elem.text:
                remaining = MAX_XLSX_CELL_CHARS - total
                if remaining <= 0:
                    break
                piece = elem.text[:remaining]
                parts.append(piece)
                total += len(piece)
        # Strip once up front so repeated shared-string references share the
        # same Python str object instead of allocating fresh stripped copies.
        strings.append("".join(parts).strip())
    return strings


def _excel_serial_to_iso(raw: str, *, date1904: bool) -> str | None:
    try:
        serial = Decimal(raw.strip())
    except InvalidOperation:
        return None
    if not serial.is_finite():
        return None
    days = int(serial)
    # Reject implausible serials (e.g., an account number styled with a date xf by mistake).
    if days < 1 or days > 100_000:
        return None
    epoch = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
    try:
        return (epoch + timedelta(days=days)).isoformat()
    except OverflowError:
        return None


def _clean_numeric_text(raw: str) -> str:
    """Clean Excel float artifacts (e.g. ``1234.5000000000002`` or ``1.25E+03``) via Decimal."""
    text = raw.strip()
    if not text:
        return ""
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return text
    if not dec.is_finite():
        return text
    # Excel frequently serializes binary float noise like 149.99999999999997 or
    # 1234.5600000000002 for sums; rounding at 10 significant fractional digits
    # removes IEEE-754 representation dust while preserving exact øre & FX rates.
    if abs(dec.adjusted()) > 30:
        return text
    if ("e" in text.lower()) or ("." in text and len(text.split(".", 1)[1]) > 8):
        try:
            rounded = round(dec, 6)
            normalized = format(rounded.normalize(), "f")
        except InvalidOperation:
            return text
        if normalized == "-0":
            return "0"
        return normalized
    return text


def _resolve_target(target: str) -> str:
    cleaned = target.lstrip("/")
    if cleaned.startswith("xl/"):
        return cleaned
    if cleaned.startswith("../"):
        cleaned = cleaned[3:]
        return cleaned if cleaned.startswith("xl/") else f"xl/{cleaned}"
    return f"xl/{cleaned}"


def _workbook_sheets(
    archive: zipfile.ZipFile, budget: list[int]
) -> tuple[bool, list[tuple[str, str]]]:
    """Return ``(date1904, [(sheet_name, member_path), ...])``."""
    wb_root = _parse_xml(_read_member_bounded(archive, "xl/workbook.xml", budget))
    date1904 = False
    for elem in wb_root.iter():
        if _local(elem.tag) == "workbookPr":
            if elem.attrib.get("date1904") in {"1", "true", "True"}:
                date1904 = True
            break

    rels_by_id: dict[str, str] = {}
    names = {info.filename for info in archive.infolist()}
    if "xl/_rels/workbook.xml.rels" in names:
        rels_root = _parse_xml(_read_member_bounded(archive, "xl/_rels/workbook.xml.rels", budget))
        for child in rels_root:
            if _local(child.tag) == "Relationship":
                rid = child.attrib.get("Id")
                target = child.attrib.get("Target")
                if rid and target:
                    rels_by_id[rid] = _resolve_target(target)

    sheets: list[tuple[str, str]] = []
    for elem in wb_root.iter():
        if _local(elem.tag) != "sheet":
            continue
        name = elem.attrib.get("name") or f"Ark {len(sheets) + 1}"
        rid = next(
            (val for key, val in elem.attrib.items() if _local(key) == "id"),
            None,
        )
        path = rels_by_id.get(rid or "") if rid else None
        if path is None:
            sheet_id = elem.attrib.get("sheetId") or str(len(sheets) + 1)
            candidate = f"xl/worksheets/sheet{sheet_id}.xml"
            if candidate in names:
                path = candidate
        if path is not None and path in names:
            sheets.append((name, path))
        if len(sheets) >= MAX_XLSX_SHEETS:
            break
    return date1904, sheets


def _parse_sheet_rows(
    raw: bytes,
    *,
    shared_strings: list[str],
    date_styles: set[int],
    date1904: bool,
    char_budget: list[int],
) -> tuple[tuple[str, ...], ...]:
    """Parse one worksheet's ``sheetData`` into rectangular-enough string rows."""
    root = _parse_xml(raw)
    rows: list[tuple[str, ...]] = []
    for elem in root.iter():
        if _local(elem.tag) != "sheetData":
            continue
        for row_el in elem:
            if _local(row_el.tag) != "row":
                continue
            if len(rows) >= MAX_XLSX_ROWS:
                raise InvalidSaftFileError(
                    f"Excel-arket har mer enn {MAX_XLSX_ROWS} rader og kan ikke leses her"
                )
            cells: list[str] = []
            for cell_el in row_el:
                if _local(cell_el.tag) != "c":
                    continue
                ref = cell_el.attrib.get("r", "")
                idx = _col_index(ref) if ref else len(cells)
                if idx is None:
                    idx = len(cells)
                if idx >= MAX_XLSX_COLS:
                    continue
                while len(cells) <= idx:
                    cells.append("")
                cell_type = cell_el.attrib.get("t", "")
                style_raw = cell_el.attrib.get("s", "")
                style_idx = int(style_raw) if style_raw.isdigit() else None

                value = ""
                already_stripped = False
                if cell_type == "inlineStr":
                    parts = [
                        sub.text for sub in cell_el.iter() if _local(sub.tag) == "t" and sub.text
                    ]
                    value = "".join(parts)[:MAX_XLSX_CELL_CHARS]
                else:
                    v_el = next((c for c in cell_el if _local(c.tag) == "v"), None)
                    raw_val = (v_el.text or "") if v_el is not None else ""
                    if cell_type == "s":
                        if raw_val.isdigit():
                            s_idx = int(raw_val)
                            if 0 <= s_idx < len(shared_strings):
                                value = shared_strings[s_idx]
                                already_stripped = True
                    elif cell_type == "b":
                        value = "TRUE" if raw_val == "1" else "FALSE"
                        already_stripped = True
                    elif cell_type in {"str", "e"}:
                        value = raw_val[:MAX_XLSX_CELL_CHARS]
                    else:
                        if style_idx is not None and style_idx in date_styles and raw_val.strip():
                            iso = _excel_serial_to_iso(raw_val, date1904=date1904)
                            value = iso if iso is not None else _clean_numeric_text(raw_val)
                        else:
                            value = _clean_numeric_text(raw_val)
                cleaned_val = value if already_stripped else value.strip()
                char_budget[0] -= len(cleaned_val)
                if char_budget[0] < 0:
                    raise InvalidSaftFileError(
                        "Excel-filen inneholder for mye tekstdata og kan ikke leses"
                    )
                cells[idx] = cleaned_val
            # Trim trailing empty cells and skip completely blank rows.
            while cells and cells[-1] == "":
                cells.pop()
            if any(cells):
                rows.append(tuple(cells))
        break
    return tuple(rows)


def read_xlsx(content: bytes) -> list[XlsxSheet]:
    """Read every worksheet from an OOXML ``.xlsx`` workbook."""
    if not content.startswith(_ZIP_MAGIC):
        raise InvalidSaftFileError("filen er ikke et gyldig Excel-regneark (.xlsx)")
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as error:
        raise InvalidSaftFileError("Excel-filen er skadet og kan ikke åpnes") from error

    budget = [MAX_XLSX_XML_BYTES]
    char_budget = [MAX_XLSX_MATERIALIZED_CHARS]
    with archive:
        date1904, sheet_specs = _workbook_sheets(archive, budget)
        if not sheet_specs:
            return []
        shared_strings = _read_shared_strings(archive, budget)
        date_styles = _read_date_style_indices(archive, budget)
        sheets: list[XlsxSheet] = []
        for name, path in sheet_specs:
            raw = _read_member_bounded(archive, path, budget)
            rows = _parse_sheet_rows(
                raw,
                shared_strings=shared_strings,
                date_styles=date_styles,
                date1904=date1904,
                char_budget=char_budget,
            )
            sheets.append(XlsxSheet(name=name, rows=rows))
        return sheets


def read_xlsx_sheet_names(content: bytes) -> list[str]:
    """Fast inspection of sheet names in an ``.xlsx`` workbook (for auto-detection)."""
    if not content.startswith(_ZIP_MAGIC):
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if "xl/workbook.xml" not in {info.filename for info in archive.infolist()}:
                return []
            budget = [4 * 1024 * 1024]
            _, specs = _workbook_sheets(archive, budget)
            return [name for name, _ in specs]
    except (zipfile.BadZipFile, InvalidSaftFileError):
        return []


__all__ = [
    "MAX_XLSX_COLS",
    "MAX_XLSX_ROWS",
    "MAX_XLSX_SHEETS",
    "MAX_XLSX_XML_BYTES",
    "XlsxSheet",
    "is_xlsx",
    "read_xlsx",
    "read_xlsx_sheet_names",
]
