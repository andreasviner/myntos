"""Pure-Python OOXML ``.xlsx`` reader tests (multi-sheet, dates, Decimals, DTD safety)."""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

import pytest

from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.xlsx_reader import is_xlsx, read_xlsx, read_xlsx_sheet_names


def _col_letter(index: int) -> str:
    result = ""
    n = index + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(ord("A") + rem) + result
    return result


def make_xlsx(
    sheets: list[tuple[str, list[list[str | int | float | tuple[str, int]]]]],
    *,
    date1904: bool = False,
    use_shared_strings: bool = True,
) -> bytes:
    """Build a minimal valid OOXML ``.xlsx`` archive in memory.

    Cell values can be:
    - ``str`` (written via sharedStrings or inlineStr)
    - ``int`` / ``float`` (numeric cell)
    - ``("date", serial_int)`` (numeric cell styled with built-in date format id 14)
    """
    shared: list[str] = []
    shared_idx: dict[str, int] = {}

    def sst_index(val: str) -> int:
        if val not in shared_idx:
            shared_idx[val] = len(shared)
            shared.append(val)
        return shared_idx[val]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        rel_ct = "application/vnd.openxmlformats-package.relationships+xml"
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            f'<Default Extension="rels" ContentType="{rel_ct}"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        doc_rel = (
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
        )
        ws_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{doc_rel}" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        # Style 0 = general, Style 1 = built-in date numFmtId 14 (mm-dd-yy)
        zf.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<cellXfs count="2">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
            '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" applyNumberFormat="1"/>'
            "</cellXfs></styleSheet>",
        )

        wb_sheets: list[str] = []
        wb_rels: list[str] = []
        for s_idx, (title, rows) in enumerate(sheets, start=1):
            rid = f"rId{s_idx}"
            target = f"worksheets/sheet{s_idx}.xml"
            wb_sheets.append(f'<sheet name="{escape(title)}" sheetId="{s_idx}" r:id="{rid}"/>')
            wb_rels.append(f'<Relationship Id="{rid}" Type="{ws_rel}" Target="{target}"/>')

            row_xmls: list[str] = []
            for r_idx, row in enumerate(rows, start=1):
                cells: list[str] = []
                for c_idx, val in enumerate(row):
                    if val == "":
                        continue
                    ref = f"{_col_letter(c_idx)}{r_idx}"
                    if isinstance(val, tuple) and val[0] == "date":
                        cells.append(f'<c r="{ref}" s="1"><v>{val[1]}</v></c>')
                    elif isinstance(val, (int, float)):
                        cells.append(f'<c r="{ref}"><v>{val}</v></c>')
                    else:
                        text = str(val)
                        if use_shared_strings:
                            idx = sst_index(text)
                            cells.append(f'<c r="{ref}" t="s"><v>{idx}</v></c>')
                        else:
                            cells.append(
                                f'<c r="{ref}" t="inlineStr"><is><t>{escape(text)}</t></is></c>'
                            )
                row_xmls.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
            zf.writestr(
                f"xl/{target}",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{''.join(row_xmls)}</sheetData></worksheet>",
            )

        pr = '<workbookPr date1904="1"/>' if date1904 else ""
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"{pr}<sheets>{''.join(wb_sheets)}</sheets></workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(wb_rels)}</Relationships>",
        )
        if shared:
            sis = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared)
            zf.writestr(
                "xl/sharedStrings.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"{sis}</sst>",
            )
    return buf.getvalue()


def test_reads_multisheet_shared_strings_dates_and_clean_decimals() -> None:
    # Serial 45658 in 1900 epoch = 2025-01-01
    raw = make_xlsx(
        [
            (
                "Hovedbok",
                [
                    ["Dato", "Konto", "Beskrivelse", "Beløp"],
                    [("date", 45658), 1920, "Salg med æøå", 1250.5],
                    [("date", 45658), 3000, "", -1250.5000000000002],
                ],
            ),
            (
                "Saldobalanse",
                [
                    ["Konto", "Utgående saldo"],
                    [1920, 50000],
                ],
            ),
        ]
    )
    assert is_xlsx(raw)
    assert read_xlsx_sheet_names(raw) == ["Hovedbok", "Saldobalanse"]
    sheets = read_xlsx(raw)
    assert len(sheets) == 2
    assert sheets[0].name == "Hovedbok"
    assert sheets[0].rows[0] == ("Dato", "Konto", "Beskrivelse", "Beløp")
    assert sheets[0].rows[1] == ("2025-01-01", "1920", "Salg med æøå", "1250.5")
    assert sheets[0].rows[2] == ("2025-01-01", "3000", "", "-1250.5")
    assert sheets[1].rows[1] == ("1920", "50000")


def test_reads_inline_strings_and_1904_date_epoch() -> None:
    # Serial 44196 in 1904 epoch = 2025-01-01 (1462 days offset from 1900 epoch)
    raw = make_xlsx(
        [("Ark1", [["Dato", "Tekst"], [("date", 44196), "Mac Excel"]])],
        date1904=True,
        use_shared_strings=False,
    )
    sheets = read_xlsx(raw)
    assert sheets[0].rows[1] == ("2025-01-01", "Mac Excel")


def test_refuses_dtd_inside_xlsx_xml() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "bad">]><workbook/>',
        )
    with pytest.raises(InvalidSaftFileError, match="DTD"):
        read_xlsx(buf.getvalue())


def test_non_xlsx_and_corrupt_zip_are_handled_cleanly() -> None:
    assert not is_xlsx(b"not a zip")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", b"plain zip")
    assert not is_xlsx(buf.getvalue())
    with pytest.raises(InvalidSaftFileError):
        read_xlsx(b"PK\x03\x04corrupt")
