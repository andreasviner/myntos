"""Pure-Python OOXML (``.xlsx``) XML builders for the cash-flow import template."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from myntos.domain.ledger.posting import ORE
from myntos.saft.xlsx_export import sanitize_cell_text

from .constants import (
    _NS_CONTENT_TYPES,
    _NS_DOC_RELS,
    _NS_MAIN,
    _NS_RELS,
    _REL_OFFICE_DOC,
    _REL_STYLES,
    _REL_WORKSHEET,
    _STYLE_BODY,
)


@dataclass(frozen=True)
class _Cell:
    value: str | Decimal | int | None
    style: int = _STYLE_BODY


@dataclass(frozen=True)
class _DataValidation:
    sqref: str
    formula1: str
    prompt_title: str
    prompt: str


def _col_letters(index: int) -> str:
    chars: list[str] = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _format_decimal(value: Decimal) -> str:
    quantized = value.quantize(ORE)
    text = format(quantized, "f")
    return "0.00" if text == "-0.00" else text


def _xml_bytes(root: ET.Element) -> bytes:
    payload: bytes = ET.tostring(root, encoding="utf-8")
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + payload


def _styles_xml() -> bytes:
    """Build ``xl/styles.xml`` with Myntos ledger-green headers and clean tabular formats."""
    ET.register_namespace("", _NS_MAIN)
    ss = ET.Element(f"{{{_NS_MAIN}}}styleSheet")

    num_fmts = ET.SubElement(ss, f"{{{_NS_MAIN}}}numFmts", {"count": "1"})
    ET.SubElement(
        num_fmts,
        f"{{{_NS_MAIN}}}numFmt",
        {"numFmtId": "164", "formatCode": "#,##0.00"},
    )

    fonts = ET.SubElement(ss, f"{{{_NS_MAIN}}}fonts", {"count": "4"})
    # 0: regular body (#10201C)
    f0 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f0, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f0, f"{{{_NS_MAIN}}}color", {"rgb": "FF10201C"})
    ET.SubElement(f0, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    # 1: white bold header
    f1 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f1, f"{{{_NS_MAIN}}}b")
    ET.SubElement(f1, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f1, f"{{{_NS_MAIN}}}color", {"rgb": "FFFFFFFF"})
    ET.SubElement(f1, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    # 2: deep green bold banner
    f2 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f2, f"{{{_NS_MAIN}}}b")
    ET.SubElement(f2, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f2, f"{{{_NS_MAIN}}}color", {"rgb": "FF0B4F40"})
    ET.SubElement(f2, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    # 3: muted secondary text
    f3 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f3, f"{{{_NS_MAIN}}}sz", {"val": "10"})
    ET.SubElement(f3, f"{{{_NS_MAIN}}}color", {"rgb": "FF425954"})
    ET.SubElement(f3, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})

    # Fills 0 and 1 are reserved by OOXML (none, gray125).
    fills = ET.SubElement(ss, f"{{{_NS_MAIN}}}fills", {"count": "5"})
    for pattern in ("none", "gray125"):
        fill = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
        ET.SubElement(fill, f"{{{_NS_MAIN}}}patternFill", {"patternType": pattern})
    for hex_rgb in ("FF0B7A61", "FFE8F3F0", "FFF4F8F7"):
        fill = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
        pf = ET.SubElement(fill, f"{{{_NS_MAIN}}}patternFill", {"patternType": "solid"})
        ET.SubElement(pf, f"{{{_NS_MAIN}}}fgColor", {"rgb": hex_rgb})

    borders = ET.SubElement(ss, f"{{{_NS_MAIN}}}borders", {"count": "2"})
    b0 = ET.SubElement(borders, f"{{{_NS_MAIN}}}border")
    for side in ("left", "right", "top", "bottom", "diagonal"):
        ET.SubElement(b0, f"{{{_NS_MAIN}}}{side}")
    b1 = ET.SubElement(borders, f"{{{_NS_MAIN}}}border")
    for side in ("left", "right", "top", "bottom"):
        s_el = ET.SubElement(b1, f"{{{_NS_MAIN}}}{side}", {"style": "thin"})
        ET.SubElement(s_el, f"{{{_NS_MAIN}}}color", {"rgb": "FFD5E2DE"})
    ET.SubElement(b1, f"{{{_NS_MAIN}}}diagonal")

    style_xfs = ET.SubElement(ss, f"{{{_NS_MAIN}}}cellStyleXfs", {"count": "1"})
    ET.SubElement(
        style_xfs,
        f"{{{_NS_MAIN}}}xf",
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"},
    )

    cell_xfs = ET.SubElement(ss, f"{{{_NS_MAIN}}}cellXfs", {"count": "8"})
    # 0: _STYLE_BODY
    ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0", "xfId": "0"},
    )
    # 1: _STYLE_HEADER
    xf1 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "1",
            "fillId": "2",
            "borderId": "1",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
            "applyBorder": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf1, f"{{{_NS_MAIN}}}alignment", {"vertical": "center"})
    # 2: _STYLE_BANNER
    xf2 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "2",
            "fillId": "3",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf2, f"{{{_NS_MAIN}}}alignment", {"vertical": "center", "wrapText": "1"})
    # 3: _STYLE_TIP
    xf3 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "3",
            "fillId": "4",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf3, f"{{{_NS_MAIN}}}alignment", {"vertical": "center", "wrapText": "1"})
    # 4: _STYLE_MONEY
    xf4 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "164",
            "fontId": "0",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyNumberFormat": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf4, f"{{{_NS_MAIN}}}alignment", {"horizontal": "right"})
    # 5: _STYLE_NOTE
    xf5 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "3",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf5, f"{{{_NS_MAIN}}}alignment", {"wrapText": "1"})
    # 6: _STYLE_EXAMPLE
    ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "0",
            "fillId": "0",
            "borderId": "1",
            "xfId": "0",
            "applyBorder": "1",
        },
    )
    # 7: _STYLE_EXAMPLE_MONEY
    xf7 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "164",
            "fontId": "0",
            "fillId": "0",
            "borderId": "1",
            "xfId": "0",
            "applyNumberFormat": "1",
            "applyBorder": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf7, f"{{{_NS_MAIN}}}alignment", {"horizontal": "right"})

    return _xml_bytes(ss)


def _build_worksheet_xml(
    rows: Sequence[Sequence[_Cell]],
    *,
    col_widths: Sequence[float],
    freeze_rows: int = 1,
    row_heights: dict[int, float] | None = None,
    merges: Sequence[str] = (),
    validations: Sequence[_DataValidation] = (),
    tab_selected: bool = False,
) -> bytes:
    """Build one OOXML worksheet with elements in strict ECMA-376 XSD order."""
    ET.register_namespace("", _NS_MAIN)
    ws = ET.Element(f"{{{_NS_MAIN}}}worksheet")

    # 1. sheetViews (frozen header pane)
    sheet_views = ET.SubElement(ws, f"{{{_NS_MAIN}}}sheetViews")
    view_attrs = {"workbookViewId": "0"}
    if tab_selected:
        view_attrs["tabSelected"] = "1"
    sv = ET.SubElement(sheet_views, f"{{{_NS_MAIN}}}sheetView", view_attrs)
    if freeze_rows > 0:
        ET.SubElement(
            sv,
            f"{{{_NS_MAIN}}}pane",
            {
                "ySplit": str(freeze_rows),
                "topLeftCell": f"A{freeze_rows + 1}",
                "activePane": "bottomLeft",
                "state": "frozen",
            },
        )

    # 2. cols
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

    # 3. sheetData
    sheet_data = ET.SubElement(ws, f"{{{_NS_MAIN}}}sheetData")
    heights = row_heights or {}
    for row_idx, row in enumerate(rows, start=1):
        row_attrs: dict[str, str] = {"r": str(row_idx)}
        if row_idx in heights:
            row_attrs["ht"] = f"{heights[row_idx]:.1f}"
            row_attrs["customHeight"] = "1"
        row_el = ET.SubElement(sheet_data, f"{{{_NS_MAIN}}}row", row_attrs)
        for col_idx, cell in enumerate(row, start=1):
            if cell.value is None:
                continue
            ref = f"{_col_letters(col_idx)}{row_idx}"
            attrs: dict[str, str] = {"r": ref}
            if cell.style != _STYLE_BODY:
                attrs["s"] = str(cell.style)
            if isinstance(cell.value, Decimal):
                c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                v_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}v")
                v_el.text = _format_decimal(cell.value)
            elif isinstance(cell.value, int) and not isinstance(cell.value, bool):
                c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                v_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}v")
                v_el.text = str(cell.value)
            else:
                text = sanitize_cell_text(str(cell.value))
                attrs["t"] = "inlineStr"
                c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                is_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}is")
                t_el = ET.SubElement(is_el, f"{{{_NS_MAIN}}}t")
                if text != text.strip():
                    t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                t_el.text = text

    # 4. mergeCells
    if merges:
        mc = ET.SubElement(ws, f"{{{_NS_MAIN}}}mergeCells", {"count": str(len(merges))})
        for ref in merges:
            ET.SubElement(mc, f"{{{_NS_MAIN}}}mergeCell", {"ref": ref})

    # 5. dataValidations (must follow mergeCells in ECMA-376)
    if validations:
        dvs = ET.SubElement(ws, f"{{{_NS_MAIN}}}dataValidations", {"count": str(len(validations))})
        for dv in validations:
            dv_el = ET.SubElement(
                dvs,
                f"{{{_NS_MAIN}}}dataValidation",
                {
                    "type": "list",
                    "allowBlank": "1",
                    "showInputMessage": "1",
                    "showErrorMessage": "1",
                    "errorStyle": "warning",
                    "promptTitle": dv.prompt_title,
                    "prompt": dv.prompt,
                    "sqref": dv.sqref,
                },
            )
            f1 = ET.SubElement(dv_el, f"{{{_NS_MAIN}}}formula1")
            f1.text = dv.formula1

    return _xml_bytes(ws)


def _content_types_xml(sheet_count: int) -> bytes:
    ET.register_namespace("", _NS_CONTENT_TYPES)
    root = ET.Element(f"{{{_NS_CONTENT_TYPES}}}Types")
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Default",
        {
            "Extension": "rels",
            "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
        },
    )
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Default",
        {"Extension": "xml", "ContentType": "application/xml"},
    )
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Override",
        {
            "PartName": "/xl/workbook.xml",
            "ContentType": (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
            ),
        },
    )
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Override",
        {
            "PartName": "/xl/styles.xml",
            "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml",
        },
    )
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            root,
            f"{{{_NS_CONTENT_TYPES}}}Override",
            {
                "PartName": f"/xl/worksheets/sheet{idx}.xml",
                "ContentType": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
                ),
            },
        )
    return _xml_bytes(root)


def _root_rels_xml() -> bytes:
    ET.register_namespace("", _NS_RELS)
    root = ET.Element(f"{{{_NS_RELS}}}Relationships")
    ET.SubElement(
        root,
        f"{{{_NS_RELS}}}Relationship",
        {"Id": "rId1", "Type": _REL_OFFICE_DOC, "Target": "xl/workbook.xml"},
    )
    return _xml_bytes(root)


def _workbook_xml(sheet_names: Sequence[str]) -> bytes:
    ET.register_namespace("", _NS_MAIN)
    ET.register_namespace("r", _NS_DOC_RELS)
    wb = ET.Element(f"{{{_NS_MAIN}}}workbook")
    sheets_el = ET.SubElement(wb, f"{{{_NS_MAIN}}}sheets")
    for idx, name in enumerate(sheet_names, start=1):
        ET.SubElement(
            sheets_el,
            f"{{{_NS_MAIN}}}sheet",
            {"name": name, "sheetId": str(idx), f"{{{_NS_DOC_RELS}}}id": f"rId{idx}"},
        )
    return _xml_bytes(wb)


def _workbook_rels_xml(sheet_count: int) -> bytes:
    ET.register_namespace("", _NS_RELS)
    root = ET.Element(f"{{{_NS_RELS}}}Relationships")
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            root,
            f"{{{_NS_RELS}}}Relationship",
            {"Id": f"rId{idx}", "Type": _REL_WORKSHEET, "Target": f"worksheets/sheet{idx}.xml"},
        )
    ET.SubElement(
        root,
        f"{{{_NS_RELS}}}Relationship",
        {"Id": f"rId{sheet_count + 1}", "Type": _REL_STYLES, "Target": "styles.xml"},
    )
    return _xml_bytes(root)
