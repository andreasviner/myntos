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

from myntos.core.xml_safe import (
    DEFAULT_MAX_XML_DEPTH,
    DeclarationRefusedError,
    XmlDepthExceededError,
    make_safe_parser,
)
from myntos.core.xml_safe import (
    local_name as _local,
)
from myntos.saft.errors import InvalidSaftFileError

#: Safety ceiling on total uncompressed XML bytes read from a single workbook.
MAX_XLSX_XML_BYTES = 100 * 1024 * 1024
#: Maximum worksheets read from one workbook.
MAX_XLSX_SHEETS = 50
#: Maximum rows read across an entire workbook.
MAX_XLSX_ROWS = 300_000
#: Maximum columns per row (guards against sparse cell reference bombs like XFD1).
MAX_XLSX_COLS = 256
#: Maximum cell slots materialized across an entire workbook (stops sparse padding OOM).
MAX_XLSX_CELL_SLOTS = 5_000_000
#: Maximum characters kept from a single cell or shared string.
MAX_XLSX_CELL_CHARS = 32_768
#: Maximum cumulative characters materialized across a workbook (stops shared-string bombs).
MAX_XLSX_MATERIALIZED_CHARS = 50_000_000
#: Maximum XML elements processed across an entire workbook (stops empty-tag CPU/RAM bombs).
MAX_XLSX_XML_ELEMENTS = 10_000_000
#: Maximum distinct entries in ``xl/sharedStrings.xml``.
MAX_XLSX_SHARED_STRINGS = 1_000_000
#: Ceilings for small metadata XML members parsed into trees (workbook, rels, styles).
_MAX_XLSX_METADATA_BYTES = 16 * 1024 * 1024
_MAX_XLSX_METADATA_ELEMENTS = 200_000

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
_CELL_REF_RE = re.compile(r"^([A-Za-z]{1,4})\d+$", re.ASCII)
_DATE_FMT_TOKEN_RE = re.compile(r"(?:yy|dd|mm|d[./-]m|m[./-]d)", re.IGNORECASE)
_QUOTED_OR_BRACKETED_RE = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')
_MAX_INT_DIGITS = 9


def _parse_nonneg_int(raw: str) -> int | None:
    """Parse a small ASCII non-negative integer without Unicode/huge-digit ValueError."""
    text = raw.strip()
    if not text or len(text) > _MAX_INT_DIGITS or not (text.isascii() and text.isdigit()):
        return None
    return int(text)


@dataclass(frozen=True)
class XlsxSheet:
    """One worksheet in an OOXML workbook, as plain text rows."""

    name: str
    rows: tuple[tuple[str, ...], ...]


def _stream_parse_member(
    archive: zipfile.ZipFile,
    name: str,
    budget: list[int],
    parser: expat.XMLParserType,
    *,
    member_byte_cap: int | None = None,
) -> None:
    """Stream one ZIP member directly into Expat while enforcing strict byte & DTD bounds."""
    try:
        info = archive.getinfo(name)
    except KeyError as error:
        raise InvalidSaftFileError(f"Excel-filen mangler {name}") from error
    if info.flag_bits & 0x1:
        raise InvalidSaftFileError("Excel-filen er passordbeskyttet og kan ikke leses")
    member_remaining = member_byte_cap
    try:
        with archive.open(info) as member:
            while True:
                if budget[0] < 0 or (member_remaining is not None and member_remaining < 0):
                    raise InvalidSaftFileError(
                        "Excel-filen pakker ut for mye XML og kan ikke leses"
                    )
                cap = budget[0] + 1
                if member_remaining is not None:
                    cap = min(cap, member_remaining + 1)
                chunk = member.read(min(_CHUNK, cap))
                if not chunk:
                    break
                budget[0] -= len(chunk)
                if member_remaining is not None:
                    member_remaining -= len(chunk)
                if budget[0] < 0 or (member_remaining is not None and member_remaining < 0):
                    raise InvalidSaftFileError(
                        "Excel-filen pakker ut for mye XML og kan ikke leses"
                    )
                parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except XmlDepthExceededError as error:
        raise InvalidSaftFileError("Excel-filen inneholder ugyldig XML") from error
    except DeclarationRefusedError as error:
        raise InvalidSaftFileError(
            "Excel-filen inneholder en DTD-deklarasjon og blir ikke lest"
        ) from error
    except expat.ExpatError as error:
        raise InvalidSaftFileError("Excel-filen inneholder ugyldig XML") from error
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error, NotImplementedError) as error:
        raise InvalidSaftFileError("Excel-filen er skadet og kan ikke pakkes ut") from error


def _parse_metadata_member(
    archive: zipfile.ZipFile,
    name: str,
    budget: list[int],
    element_budget: list[int],
) -> ET.Element:
    """Parse a small OOXML metadata part (workbook, rels, styles) with strict element caps."""
    builder = ET.TreeBuilder()
    parser = make_safe_parser()
    depth = 0
    local_elements = 0

    def _start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth, local_elements
        depth += 1
        if depth > DEFAULT_MAX_XML_DEPTH:
            raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
        local_elements += 1
        element_budget[0] -= 1
        if local_elements > _MAX_XLSX_METADATA_ELEMENTS or element_budget[0] < 0:
            raise InvalidSaftFileError("Excel-filen pakker ut for mye XML og kan ikke leses")
        builder.start(tag, attrs)

    def _end(tag: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(tag)

    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = builder.data
    _stream_parse_member(
        archive,
        name,
        budget,
        parser,
        member_byte_cap=_MAX_XLSX_METADATA_BYTES,
    )
    return builder.close()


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


def _member_lookup(archive: zipfile.ZipFile) -> dict[str, str]:
    """Map lowercase OOXML archive paths to their exact member names."""
    lookup: dict[str, str] = {}
    for info in archive.infolist():
        lookup.setdefault(info.filename.lower(), info.filename)
    return lookup


def _read_date_style_indices(
    archive: zipfile.ZipFile,
    budget: list[int],
    members: dict[str, str],
    element_budget: list[int],
) -> set[int]:
    """Return 0-based ``cellXfs`` indices whose format code represents a date."""
    styles_name = members.get("xl/styles.xml")
    if styles_name is None:
        return set()
    root = _parse_metadata_member(archive, styles_name, budget, element_budget)
    custom_date_ids: set[int] = set()
    for elem in root.iter():
        if _local(elem.tag) == "numFmt":
            fmt_id = _parse_nonneg_int(elem.attrib.get("numFmtId", ""))
            fmt_code = elem.attrib.get("formatCode", "")
            if fmt_id is not None and _is_date_format_code(fmt_code):
                custom_date_ids.add(fmt_id)
    date_xf_indices: set[int] = set()
    for elem in root.iter():
        if _local(elem.tag) == "cellXfs":
            idx = 0
            for child in elem:
                if _local(child.tag) != "xf":
                    continue
                fmt_id = _parse_nonneg_int(child.attrib.get("numFmtId", ""))
                if fmt_id is not None and (
                    fmt_id in _BUILTIN_DATE_FMT_IDS or fmt_id in custom_date_ids
                ):
                    date_xf_indices.add(idx)
                idx += 1
            break
    return date_xf_indices


def _read_shared_strings(
    archive: zipfile.ZipFile,
    budget: list[int],
    members: dict[str, str],
    element_budget: list[int],
) -> list[str]:
    """Stream ``xl/sharedStrings.xml`` with Expat so no DOM tree is materialized."""
    strings_name = members.get("xl/sharedstrings.xml")
    if strings_name is None:
        return []
    strings: list[str] = []
    max_chars = MAX_XLSX_MATERIALIZED_CHARS
    shared_chars = 0
    depth = 0
    in_si = False
    t_depth = 0
    parts: list[str] = []
    part_len = 0

    def _start(tag: str, _attrs: dict[str, str]) -> None:
        nonlocal depth, in_si, t_depth, parts, part_len
        depth += 1
        if depth > DEFAULT_MAX_XML_DEPTH:
            raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
        element_budget[0] -= 1
        if element_budget[0] < 0:
            raise InvalidSaftFileError("Excel-filen pakker ut for mye XML og kan ikke leses")
        local = _local(tag)
        if depth == 2 and local == "si":
            in_si = True
            parts = []
            part_len = 0
            t_depth = 0
        elif in_si and local == "t":
            t_depth += 1

    def _end(tag: str) -> None:
        nonlocal depth, in_si, t_depth, shared_chars, parts, part_len
        local = _local(tag)
        if in_si and local == "t" and t_depth > 0:
            t_depth -= 1
        elif in_si and depth == 2 and local == "si":
            # Strip once up front so repeated shared-string references share the
            # same Python str object instead of allocating fresh stripped copies.
            text = "".join(parts).strip()
            if len(strings) >= MAX_XLSX_SHARED_STRINGS:
                raise InvalidSaftFileError(
                    "Excel-filen inneholder for mange celler og kan ikke leses"
                )
            shared_chars += len(text)
            if shared_chars > max_chars:
                raise InvalidSaftFileError(
                    "Excel-filen inneholder for mye tekstdata og kan ikke leses"
                )
            strings.append(text)
            in_si = False
            parts = []
            part_len = 0
            t_depth = 0
        depth -= 1

    def _data(text: str) -> None:
        nonlocal part_len
        if t_depth <= 0 or not text:
            return
        remaining = MAX_XLSX_CELL_CHARS - part_len
        if remaining <= 0:
            return
        piece = text[:remaining]
        parts.append(piece)
        part_len += len(piece)

    parser = make_safe_parser()
    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = _data
    _stream_parse_member(archive, strings_name, budget, parser)
    return strings


def _excel_serial_to_iso(raw: str, *, date1904: bool) -> str | None:
    text = raw.strip()
    if not text or len(text) > 64:
        return None
    try:
        serial = Decimal(text)
    except InvalidOperation:
        return None
    if not serial.is_finite():
        return None
    # Bound via Decimal comparison BEFORE int(serial) so huge exponents such as
    # 1e99999999 never attempt to materialize a multi-million-digit integer.
    if serial < 1 or serial > 100_000:
        return None
    days = int(serial)
    epoch = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
    try:
        return (epoch + timedelta(days=days)).isoformat()
    except OverflowError:
        return None


def _clean_numeric_text(raw: str) -> str:
    """Clean Excel float artifacts (e.g. ``1234.5000000000002`` or ``1.25E+03``) via Decimal."""
    text = raw.strip()[:MAX_XLSX_CELL_CHARS]
    if not text:
        return ""
    if len(text) > 128:
        return text
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return text
    if not dec.is_finite():
        return text
    # Excel frequently serializes binary float noise like 149.99999999999997 or
    # 1234.5600000000002 for sums; rounding at 10 fractional digits removes
    # IEEE-754 representation dust while preserving >6-decimal FX rates & unit prices.
    if abs(dec.adjusted()) > 30:
        return text
    if ("e" in text.lower()) or ("." in text and len(text.split(".", 1)[1]) > 10):
        try:
            rounded = round(dec, 10)
            normalized = format(rounded.normalize(), "f")
        except InvalidOperation:
            return text
        if normalized == "-0":
            return "0"
        return normalized
    return text


def _resolve_target(target: str) -> str | None:
    """Resolve a workbook relationship target relative to ``xl/``, rejecting traversal."""
    normalized = target.strip().replace("\\", "/")
    if not normalized:
        return None
    parts = (
        normalized.lstrip("/").split("/")
        if normalized.startswith("/")
        else ["xl", *normalized.split("/")]
    )
    resolved: list[str] = []
    for part in parts:
        if not part or part == ".":
            continue
        if part == "..":
            if not resolved:
                return None
            resolved.pop()
        else:
            resolved.append(part)
    if not resolved:
        return None
    return "/".join(resolved)


def _workbook_sheets(
    archive: zipfile.ZipFile,
    budget: list[int],
    members: dict[str, str],
    element_budget: list[int],
) -> tuple[bool, list[tuple[str, str]]]:
    """Return ``(date1904, [(sheet_name, member_path), ...])``."""
    wb_name = members.get("xl/workbook.xml")
    if wb_name is None:
        raise InvalidSaftFileError("Excel-filen mangler xl/workbook.xml")
    wb_root = _parse_metadata_member(archive, wb_name, budget, element_budget)
    date1904 = False
    for elem in wb_root.iter():
        if _local(elem.tag) == "workbookPr":
            if elem.attrib.get("date1904") in {"1", "true", "True"}:
                date1904 = True
            break

    rels_by_id: dict[str, str] = {}
    rels_name = members.get("xl/_rels/workbook.xml.rels")
    if rels_name is not None:
        rels_root = _parse_metadata_member(archive, rels_name, budget, element_budget)
        for child in rels_root:
            if _local(child.tag) == "Relationship":
                rid = child.attrib.get("Id")
                target = child.attrib.get("Target")
                if rid and target:
                    resolved = _resolve_target(target)
                    if resolved is not None:
                        rels_by_id[rid] = resolved

    sheets: list[tuple[str, str]] = []
    seen_paths: set[str] = set()
    for elem in wb_root.iter():
        if _local(elem.tag) != "sheet":
            continue
        name = elem.attrib.get("name") or f"Ark {len(sheets) + 1}"
        rid = next(
            (val for key, val in elem.attrib.items() if _local(key) == "id"),
            None,
        )
        candidate = rels_by_id.get(rid or "") if rid else None
        if candidate is None:
            sheet_id = elem.attrib.get("sheetId") or str(len(sheets) + 1)
            candidate = f"xl/worksheets/sheet{sheet_id}.xml"
        member_path = members.get(candidate.lower())
        if member_path is not None:
            key_lower = member_path.lower()
            if key_lower in seen_paths:
                raise InvalidSaftFileError(
                    "Excel-filen har flere ark som peker til samme arkfil og kan ikke leses"
                )
            seen_paths.add(key_lower)
            sheets.append((name, member_path))
        if len(sheets) >= MAX_XLSX_SHEETS:
            break
    return date1904, sheets


def _parse_sheet_rows_stream(
    archive: zipfile.ZipFile,
    path: str,
    budget: list[int],
    *,
    shared_strings: list[str],
    date_styles: set[int],
    date1904: bool,
    char_budget: list[int],
    row_budget: list[int],
    cell_slot_budget: list[int],
    element_budget: list[int],
) -> tuple[tuple[str, ...], ...]:
    """Stream one worksheet's ``sheetData`` via Expat with zero DOM allocation."""
    rows: list[tuple[str, ...]] = []
    depth = 0
    sheet_data_depth: int | None = None
    seen_sheet_data = False

    in_row = False
    cells: list[str] = []
    next_col = 0

    in_cell = False
    cell_idx = 0
    cell_type = ""
    cell_style: int | None = None
    cell_parts: list[str] = []
    cell_part_len = 0
    cell_char_cap = MAX_XLSX_CELL_CHARS
    in_v = False
    has_v = False
    inline_t_depth = 0

    def _start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth, sheet_data_depth, in_row, cells, next_col
        nonlocal in_cell, cell_idx, cell_type, cell_style, cell_parts, cell_part_len
        nonlocal cell_char_cap, in_v, has_v, inline_t_depth

        depth += 1
        if depth > DEFAULT_MAX_XML_DEPTH:
            raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
        element_budget[0] -= 1
        if element_budget[0] < 0:
            raise InvalidSaftFileError("Excel-filen pakker ut for mye XML og kan ikke leses")

        if seen_sheet_data:
            return
        local = _local(tag)
        if sheet_data_depth is None:
            if local == "sheetData":
                sheet_data_depth = depth
            return
        if not in_row:
            if depth == sheet_data_depth + 1 and local == "row":
                if row_budget[0] <= 0:
                    raise InvalidSaftFileError(
                        f"Excel-arket har mer enn {MAX_XLSX_ROWS} rader og kan ikke leses her"
                    )
                in_row = True
                cells = []
                next_col = 0
            return
        if not in_cell:
            if depth == sheet_data_depth + 2 and local == "c":
                ref = attrs.get("r", "")
                idx = _col_index(ref) if ref else next_col
                if idx is None:
                    idx = next_col
                next_col = idx + 1
                if idx >= MAX_XLSX_COLS:
                    return
                in_cell = True
                cell_idx = idx
                cell_type = attrs.get("t", "")
                cell_style = _parse_nonneg_int(attrs.get("s", ""))
                cell_parts = []
                cell_part_len = 0
                cell_char_cap = (
                    MAX_XLSX_CELL_CHARS
                    if cell_type in {"inlineStr", "str", "e"}
                    else MAX_XLSX_CELL_CHARS + 256
                )
                in_v = False
                has_v = False
                inline_t_depth = 0
            return
        if cell_type == "inlineStr":
            if local == "t":
                inline_t_depth += 1
        elif depth == sheet_data_depth + 3 and local == "v" and not has_v:
            in_v = True
            has_v = True

    def _data(text: str) -> None:
        nonlocal cell_part_len
        if not in_cell or (not in_v and inline_t_depth <= 0) or not text:
            return
        remaining = cell_char_cap - cell_part_len
        if remaining <= 0:
            return
        piece = text[:remaining]
        cell_parts.append(piece)
        cell_part_len += len(piece)

    def _end(tag: str) -> None:
        nonlocal depth, sheet_data_depth, seen_sheet_data, in_row, in_cell
        nonlocal in_v, inline_t_depth, cell_parts, cell_part_len

        if not seen_sheet_data and sheet_data_depth is not None:
            local = _local(tag)
            if in_cell:
                if cell_type == "inlineStr" and local == "t" and inline_t_depth > 0:
                    inline_t_depth -= 1
                elif in_v and depth == sheet_data_depth + 3 and local == "v":
                    in_v = False
                elif depth == sheet_data_depth + 2 and local == "c":
                    raw_val = "".join(cell_parts)
                    value = ""
                    already_stripped = False
                    if cell_type == "inlineStr":
                        value = raw_val[:MAX_XLSX_CELL_CHARS]
                    elif cell_type == "s":
                        s_idx = _parse_nonneg_int(raw_val)
                        if s_idx is not None and 0 <= s_idx < len(shared_strings):
                            value = shared_strings[s_idx]
                            already_stripped = True
                    elif cell_type == "b":
                        value = "TRUE" if raw_val == "1" else "FALSE"
                        already_stripped = True
                    elif cell_type in {"str", "e"}:
                        value = raw_val[:MAX_XLSX_CELL_CHARS]
                    elif cell_style is not None and cell_style in date_styles and raw_val.strip():
                        iso = _excel_serial_to_iso(raw_val, date1904=date1904)
                        value = iso if iso is not None else _clean_numeric_text(raw_val)
                    else:
                        value = _clean_numeric_text(raw_val)

                    cleaned_val = value if already_stripped else value.strip()
                    if cleaned_val:
                        char_budget[0] -= len(cleaned_val)
                        if char_budget[0] < 0:
                            raise InvalidSaftFileError(
                                "Excel-filen inneholder for mye tekstdata og kan ikke leses"
                            )
                        if cell_idx >= len(cells):
                            pad = cell_idx + 1 - len(cells)
                            if cell_slot_budget[0] - (len(cells) + pad) < 0:
                                raise InvalidSaftFileError(
                                    "Excel-filen inneholder for mange celler og kan ikke leses"
                                )
                            cells.extend([""] * pad)
                        cells[cell_idx] = cleaned_val

                    in_cell = False
                    in_v = False
                    inline_t_depth = 0
                    cell_parts = []
                    cell_part_len = 0
            elif in_row and depth == sheet_data_depth + 1 and local == "row":
                if cells:
                    row_budget[0] -= 1
                    cell_slot_budget[0] -= len(cells)
                    if cell_slot_budget[0] < 0:
                        raise InvalidSaftFileError(
                            "Excel-filen inneholder for mange celler og kan ikke leses"
                        )
                    rows.append(tuple(cells))
                in_row = False
            elif depth == sheet_data_depth and local == "sheetData":
                sheet_data_depth = None
                seen_sheet_data = True
        depth -= 1

    parser = make_safe_parser()
    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = _data
    _stream_parse_member(archive, path, budget, parser)
    return tuple(rows)


def read_xlsx(content: bytes) -> list[XlsxSheet]:
    """Read every worksheet from an OOXML ``.xlsx`` workbook."""
    if not content.startswith(_ZIP_MAGIC):
        raise InvalidSaftFileError("filen er ikke et gyldig Excel-regneark (.xlsx)")
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error, NotImplementedError) as error:
        raise InvalidSaftFileError("Excel-filen er skadet og kan ikke åpnes") from error

    budget = [MAX_XLSX_XML_BYTES]
    char_budget = [MAX_XLSX_MATERIALIZED_CHARS]
    row_budget = [MAX_XLSX_ROWS]
    cell_slot_budget = [MAX_XLSX_CELL_SLOTS]
    element_budget = [MAX_XLSX_XML_ELEMENTS]
    with archive:
        members = _member_lookup(archive)
        date1904, sheet_specs = _workbook_sheets(archive, budget, members, element_budget)
        if not sheet_specs:
            return []
        shared_strings = _read_shared_strings(archive, budget, members, element_budget)
        date_styles = _read_date_style_indices(archive, budget, members, element_budget)
        sheets: list[XlsxSheet] = []
        for name, path in sheet_specs:
            rows = _parse_sheet_rows_stream(
                archive,
                path,
                budget,
                shared_strings=shared_strings,
                date_styles=date_styles,
                date1904=date1904,
                char_budget=char_budget,
                row_budget=row_budget,
                cell_slot_budget=cell_slot_budget,
                element_budget=element_budget,
            )
            sheets.append(XlsxSheet(name=name, rows=rows))
        return sheets


__all__ = [
    "MAX_XLSX_CELL_SLOTS",
    "MAX_XLSX_COLS",
    "MAX_XLSX_ROWS",
    "MAX_XLSX_SHARED_STRINGS",
    "MAX_XLSX_SHEETS",
    "MAX_XLSX_XML_BYTES",
    "MAX_XLSX_XML_ELEMENTS",
    "XlsxSheet",
    "is_xlsx",
    "read_xlsx",
]
