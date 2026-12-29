"""Focused regression tests for Pass 1 audit of ``be-saft-export-read``.

Covers every security, correctness, and compliance fix in:
- ``myntos.saft.xlsx_reader`` (Decimal exponent DoS, Unicode/oversized integer crash,
  column-index bignum DoS, unbounded numeric cell text, sparse empty-cell padding,
  case-insensitive OOXML lookup and target path traversal rejection)
- ``myntos.saft.reader.archives`` (shared XML-sniff byte budget in ``_xml_stream``,
  corrupted/encrypted nested ZIP error handling in ``open_nested_saft_stream``,
  ``saft_header_year_span`` period-year validation, ASCII split-part regex)
- ``myntos.saft.reader.parser`` (Unicode/oversized integer crashes on ``PeriodYear``
  and ``NumberOfEntries``, XML nesting depth cap inside ``GeneralLedgerEntries``,
  ``Header``/``MasterFiles`` element cap)
- ``myntos.saft.archive`` (active XHTML/SVG/MathML namespace & ``xml-stylesheet``
  content-type hardening, ``safe_relative_path`` punctuation-segment and path-length
  hardening, ``keep()`` seekable stream close guarantee)
- ``myntos.saft.repatriation`` & ``myntos.saft.dump_export`` (§ 13 completeness for
  ``InvoiceExtraAttachment`` / ``OcrImportFile`` / ``SkattemeldingAttachment``,
  unmasked-FNR redaction defense-in-depth on RF-1086-U & ``foedselsnummer`` XML,
  CSV formula-injection bypass via leading NUL/C0 control bytes, single-year
  grouping selection, and ``api/v1/saft.py`` spool cleanup on teardown failure)
- ``myntos.saft.check``, ``compare``, and ``mapping`` (XML control-only keys,
  balance/currency decimal precision checks, 2711 VAT fallback, ASCII digit
  enforcement, and duplicate ``source_id`` mapping rejection)
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.ledger.models import Account, AccountGrouping, Company
from myntos.saft import (
    archive as export_archive,
)
from myntos.saft import (
    check as saft_check,
)
from myntos.saft import (
    compare as saft_compare,
)
from myntos.saft import (
    mapping,
    repatriation,
    xlsx_reader,
)
from myntos.saft.dump_export.common import _csv_cell
from myntos.saft.errors import InvalidAccountMappingError, InvalidSaftFileError
from myntos.saft.export import (
    ZERO,
    Address,
    AuditFile,
    Balance,
    CompanyHeader,
    Entry,
    GLAccount,
    JournalEntries,
    Line,
)
from myntos.saft.reader import archives as saft_archives
from myntos.saft.reader import parser as saft_parser
from myntos.saft.reader.types import NestedSaftMember
from myntos.skattemelding.models import SkattemeldingAttachment, SkattemeldingFiling
from tests.conftest import (
    insert_aksjonaer_filing,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import ORGNR, THIS_YEAR, create_company
from tests.test_faktura_api import create_draft, issue


def _make_xlsx(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _minimal_xlsx_sheet(
    sheet_xml: bytes,
    *,
    styles_xml: bytes | None = None,
    shared_strings_xml: bytes | None = None,
    workbook_path: str = "xl/workbook.xml",
    rels_path: str = "xl/_rels/workbook.xml.rels",
    sheet_path: str = "xl/worksheets/sheet1.xml",
    rel_target: str = "worksheets/sheet1.xml",
    styles_path: str = "xl/styles.xml",
    shared_strings_path: str = "xl/sharedStrings.xml",
) -> bytes:
    workbook_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        b'<sheets><sheet name="Ark1" sheetId="1" r:id="rId1"/></sheets>'
        b"</workbook>"
    )
    rels_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" '
        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        b'Target="' + rel_target.encode("utf-8") + b'"/>'
        b"</Relationships>"
    )
    members: dict[str, bytes] = {
        workbook_path: workbook_xml,
        rels_path: rels_xml,
        sheet_path: sheet_xml,
    }
    if styles_xml is not None:
        members[styles_path] = styles_xml
    if shared_strings_xml is not None:
        members[shared_strings_path] = shared_strings_xml
    return _make_xlsx(members)


def _minimal_saft_xml(
    *,
    period_year: str = "2026",
    num_entries: str = "1",
    extra_entries_xml: str = "",
    extra_master_xml: str = "",
    selection_xml: str = (
        "<PeriodStart>1</PeriodStart><PeriodStartYear>2026</PeriodStartYear>"
        "<PeriodEnd>12</PeriodEnd><PeriodEndYear>2026</PeriodEndYear>"
    ),
) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">'
        "<Header>"
        "<AuditFileVersion>1.30</AuditFileVersion>"
        "<Company><RegistrationNumber>910000012</RegistrationNumber><Name>Test AS</Name></Company>"
        f"<SelectionCriteria>{selection_xml}</SelectionCriteria>"
        "</Header>"
        f"<MasterFiles>{extra_master_xml}</MasterFiles>"
        "<GeneralLedgerEntries>"
        f"<NumberOfEntries>{num_entries}</NumberOfEntries>"
        "<TotalDebit>100.00</TotalDebit>"
        "<TotalCredit>100.00</TotalCredit>"
        f"{extra_entries_xml}"
        "<Journal><JournalID>GL</JournalID><Description>GL</Description><Type>GL</Type>"
        "<Transaction>"
        "<TransactionID>1</TransactionID>"
        "<Period>1</Period>"
        f"<PeriodYear>{period_year}</PeriodYear>"
        "<TransactionDate>2026-01-15</TransactionDate>"
        "<Description>Test</Description>"
        "<Line><RecordID>1</RecordID><AccountID>1920</AccountID><Description>A</Description>"
        "<DebitAmount><Amount>100.00</Amount></DebitAmount></Line>"
        "<Line><RecordID>2</RecordID><AccountID>3000</AccountID><Description>B</Description>"
        "<CreditAmount><Amount>100.00</Amount></CreditAmount></Line>"
        "</Transaction>"
        "</Journal>"
        "</GeneralLedgerEntries>"
        "</AuditFile>"
    ).encode()


# --- 1. xlsx_reader hardening ------------------------------------------------------


def test_xlsx_reader_blocks_huge_decimal_exponent_in_date_cell() -> None:
    """Huge exponents like 1e99999999 in a date-styled cell must never hang int(Decimal)."""
    styles = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b'<cellXfs count="1"><xf numFmtId="14"/></cellXfs>'
        b"</styleSheet>"
    )
    sheet = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<sheetData>"
        b'<row r="1"><c r="A1" s="0"><v>1e99999999</v></c></row>'
        b"</sheetData>"
        b"</worksheet>"
    )
    raw = _minimal_xlsx_sheet(sheet, styles_xml=styles)
    sheets = xlsx_reader.read_xlsx(raw)
    assert len(sheets) == 1
    assert sheets[0].rows == (("1e99999999",),)


def test_xlsx_reader_handles_unicode_and_oversized_int_attributes_without_crashing() -> None:
    """Unicode digits (e.g. '²') and >4300-digit ints in styles/sharedStrings never raise 500."""
    huge_digits = "9" * 5000
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<numFmts count="2"><numFmt numFmtId="²" formatCode="dd.mm.yyyy"/>'
        f'<numFmt numFmtId="{huge_digits}" formatCode="dd.mm.yyyy"/></numFmts>'
        f'<cellXfs count="2"><xf numFmtId="²"/><xf numFmtId="{huge_digits}"/></cellXfs>'
        "</styleSheet>"
    ).encode()
    shared = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<si><t>Hello</t></si>"
        b"</sst>"
    )
    long_col = "A" * 5000 + "1"
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        f'<row r="1"><c r="A1" t="s" s="²"><v>²</v></c>'
        f'<c r="B1" t="s" s="{huge_digits}"><v>{huge_digits}</v></c>'
        f'<c r="{long_col}"><v>ignored</v></c>'
        f'<c r="C1"><v>{"1" * (xlsx_reader.MAX_XLSX_CELL_CHARS + 500)}</v></c>'
        '<c r="D1" t="s"><v>0</v></c></row>'
        "</sheetData>"
        "</worksheet>"
    ).encode()
    raw = _minimal_xlsx_sheet(sheet, styles_xml=styles, shared_strings_xml=shared)
    sheets = xlsx_reader.read_xlsx(raw)
    assert len(sheets) == 1
    row = sheets[0].rows[0]
    assert len(row[2]) == xlsx_reader.MAX_XLSX_CELL_CHARS
    assert row[3] == "Hello"


def test_xlsx_reader_skips_empty_sparse_cells_and_normalizes_paths_case_insensitively() -> None:
    """Case-insensitive OOXML names, backslash/./ targets, and empty high-col cells work cleanly."""
    shared = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<si><t>Inntekt</t></si>"
        b"</sst>"
    )
    # Trailing blank cell at col IV (255) must not consume cell_slot_budget when empty.
    sheet = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<sheetData>"
        b'<row r="1"><c r="A1" t="s"><v>0</v></c><c r="IV1"/></row>'
        b'<row r="2"><c><v>10</v></c><c/><c><v>30</v></c></row>'
        b"</sheetData>"
        b"</worksheet>"
    )
    raw = _minimal_xlsx_sheet(
        sheet,
        shared_strings_xml=shared,
        workbook_path="XL/Workbook.xml",
        rels_path="XL/_rels/Workbook.xml.rels",
        sheet_path="XL/Worksheets/Sheet1.xml",
        rel_target=r".\worksheets\sheet1.xml",
        shared_strings_path="XL/SharedStrings.xml",
    )
    assert xlsx_reader.is_xlsx(raw)
    sheets = xlsx_reader.read_xlsx(raw)
    assert sheets[0].rows == (("Inntekt",), ("10", "", "30"))
    assert xlsx_reader._resolve_target("../../etc/passwd") is None


# --- 2. SAF-T reader archives & parser hardening ----------------------------------


def test_saft_xml_stream_enforces_shared_sniff_byte_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_xml_stream must share _XmlSniffBudget across outer XMLs and nested ZIPs."""
    monkeypatch.setattr(saft_archives, "_MAX_XML_SNIFF_BYTES", 2048)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(5):
            zf.writestr(f"doc_{i}.xml", b"<Invoice>" + (b"x" * 1024) + b"</Invoice>")
    buf.seek(0)
    with pytest.raises(InvalidSaftFileError, match="for mange XML-filer"):
        saft_parser.read(buf)


def test_open_nested_saft_stream_wraps_corrupt_inner_zip_as_invalid_saft_error() -> None:
    """Corrupted inner ZIP inside an outer archive must raise InvalidSaftFileError, not 500."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("inner.zip", b"not-a-valid-zip-payload")
    buf.seek(0)
    with zipfile.ZipFile(buf) as archive:
        outer_info = archive.getinfo("inner.zip")
        member = NestedSaftMember(
            outer=outer_info,
            inner_name="saft.xml",
            display_name="saft.xml",
            uncompressed_size=100,
        )
        with (
            pytest.raises(InvalidSaftFileError),
            saft_archives.open_nested_saft_stream(archive, member),
        ):
            pass


def test_saft_header_year_span_rejects_invalid_period_years_and_non_ascii_split() -> None:
    """Malformed PeriodStartYear/PeriodEndYear return None; non-ASCII digits are not split parts."""
    bad_zero = _minimal_saft_xml(
        selection_xml=(
            "<PeriodStart>1</PeriodStart><PeriodStartYear>0</PeriodStartYear>"
            "<PeriodEnd>12</PeriodEnd><PeriodEndYear>0</PeriodEndYear>"
        )
    )
    assert saft_archives.saft_header_year_span(io.BytesIO(bad_zero)) is None

    bad_reversed = _minimal_saft_xml(
        selection_xml=(
            "<PeriodStart>1</PeriodStart><PeriodStartYear>2026</PeriodStartYear>"
            "<PeriodEnd>12</PeriodEnd><PeriodEndYear>2025</PeriodEndYear>"
        )
    )
    assert saft_archives.saft_header_year_span(io.BytesIO(bad_reversed)) is None

    # Arabic-Indic digits must not match Skatteetaten split suffixes.
    assert saft_archives.split_saft_part("SAFT_\u0661_\u0662.xml") is None


def test_saft_parser_handles_unicode_digits_deep_entries_and_head_element_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parser never crashes on Unicode/huge ints, deep GeneralLedgerEntries, or huge MasterFiles."""
    # Unicode superscript digit in PeriodYear and NumberOfEntries.
    unicode_xml = _minimal_saft_xml(period_year="²", num_entries="²")
    parsed = saft_parser.read_entries_bytes(unicode_xml)
    assert parsed.transactions[0].period_year is None

    # Oversized NumberOfEntries (>10 digits) and >256-char NumberOfEntries both raise cleanly.
    huge_entries = _minimal_saft_xml(num_entries="9" * 50)
    with pytest.raises(InvalidSaftFileError, match="avkortet"):
        saft_parser.read_entries_bytes(huge_entries)
    very_long_entries = _minimal_saft_xml(num_entries="9" * 5000)
    with pytest.raises(InvalidSaftFileError):
        saft_parser.read_entries_bytes(very_long_entries)

    # Deeply nested tags inside GeneralLedgerEntries outside <Transaction> trip depth cap.
    depth = 150
    deep_xml = _minimal_saft_xml(extra_entries_xml=("<a>" * depth) + ("</a>" * depth))
    with pytest.raises(InvalidSaftFileError, match="dypt nøstet"):
        saft_parser.read_entries_bytes(deep_xml)

    # MasterFiles element cap stops millions of empty tags from OOMing RAM.
    monkeypatch.setattr(saft_parser, "_MAX_HEAD_ELEMENTS", 25)
    many_tags = _minimal_saft_xml(extra_master_xml="<x/>" * 40)
    with pytest.raises(InvalidSaftFileError, match="for store"):
        saft_parser.read_bytes(many_tags)


# --- 3. archive.py hardening -------------------------------------------------------


def test_archive_content_type_and_safe_relative_path_hardening() -> None:
    """Active XML namespaces/stylesheets stay octet-stream; dot dirs drop cleanly."""
    xhtml_in_custom_root = b'<doc xmlns="http://www.w3.org/1999/xhtml"><script/></doc>'
    svg_in_custom_root = b'<wrap xmlns="http://www.w3.org/2000/svg"/>'
    xsl_pi = b'<?xml version="1.0"?><?xml-stylesheet type="text/xsl" href="x.xsl"?><AuditFile/>'
    plain_xml = b'<?xml version="1.0"?><Invoice xmlns="urn:oasis:names:specification:ubl"/>'

    assert export_archive.content_type_of(xhtml_in_custom_root) == "application/octet-stream"
    assert export_archive.content_type_of(svg_in_custom_root) == "application/octet-stream"
    assert export_archive.content_type_of(xsl_pi) == "application/octet-stream"
    assert export_archive.content_type_of(plain_xml) == "application/xml"

    assert (
        export_archive.safe_relative_path(".../kvittering.pdf", fallback="fallback.pdf")
        == "kvittering.pdf"
    )
    assert (
        export_archive.safe_relative_path("bilag/.../kvittering.pdf", fallback="fallback.pdf")
        == "bilag/kvittering.pdf"
    )
    assert (
        export_archive.safe_relative_path("bilag/...", fallback="fallback.pdf")
        == "bilag/fallback.pdf"
    )
    very_deep = "/".join([f"folder{i:03d}_" + ("a" * 30) for i in range(40)]) + "/receipt.pdf"
    bounded = export_archive.safe_relative_path(very_deep, fallback="fallback.pdf")
    assert len(bounded) <= 512
    assert bounded.endswith("/receipt.pdf")


# --- 4. CSV formula injection + check/mapping hardening ----------------------------


def test_csv_cell_strips_leading_control_bytes_before_formula_check() -> None:
    """Leading NUL/C0 bytes cannot hide Excel formulas in regnskap-dump CSVs."""
    assert _csv_cell("\x00=CMD|' /C calc'!A0").startswith("'")
    assert "\x00" not in _csv_cell("\x00=CMD|' /C calc'!A0")
    assert _csv_cell("\x01+1+1") == "'+1+1"
    assert _csv_cell("vanlig tekst") == "vanlig tekst"


def test_saft_check_catches_control_only_keys_and_excess_decimals_on_balances_and_fx() -> None:
    """Control-char-only keys and >2-decimal balances/currency_amount are blocked by saft.check."""
    audit = AuditFile(
        year=2026,
        start=date(2026, 1, 1),
        end=date(2026, 12, 31),
        created_at=datetime(2026, 12, 31, 12, 0, tzinfo=UTC),
        software_version="1.0",
        company=CompanyHeader(
            orgnr="910000012",
            name="Test AS",
            address=Address("Gate 1", "0150", "Oslo", "NO"),
            contact_name="Ola Nordmann",
            telephone=None,
            email=None,
            vat_registered=False,
        ),
        accounts=(
            GLAccount(
                account_id="\x00",
                description="Tom kontrolltegnkonto",
                grouping_category="balanse",
                grouping_code="1920",
                created=None,
                opening=Balance(Decimal("10.005"), ZERO),
                closing=Balance(Decimal("10.005"), ZERO),
            ),
            GLAccount(
                account_id="1920",
                description="Bank",
                grouping_category="balanse",
                grouping_code="1920",
                created=None,
                opening=Balance(ZERO, Decimal("10.005")),
                closing=Balance(Decimal("89.995"), ZERO),
            ),
            GLAccount(
                account_id="3000",
                description="Salg",
                grouping_category="salgsinntekt",
                grouping_code="3000",
                created=None,
                opening=Balance(),
                closing=Balance(ZERO, Decimal("100.00")),
            ),
        ),
        journals=(
            JournalEntries(
                journal_id="GL",
                description="GL",
                journal_type="GL",
                entries=(
                    Entry(
                        transaction_id="GL-1",
                        period=1,
                        year=2026,
                        transaction_date=date(2026, 1, 10),
                        gl_posting_date=date(2026, 1, 10),
                        system_entry=datetime(2026, 1, 10, 10, 0, tzinfo=UTC),
                        description="Salg",
                        voucher_type="GL",
                        source_id=None,
                        lines=(
                            Line(
                                record_id="1",
                                account_id="1920",
                                description="Inn",
                                debit=Decimal("100.00"),
                                credit=ZERO,
                                currency_code="EUR",
                                currency_amount=Decimal("9.123"),
                                exchange_rate=Decimal("10.96"),
                            ),
                            Line(
                                record_id="2",
                                account_id="3000",
                                description="Salg",
                                debit=ZERO,
                                credit=Decimal("100.00"),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    )
    codes = {f.code for f in saft_check.check(audit)}
    assert "tom_konto" in codes
    assert "ugyldig_desimalpresisjon" in codes


def test_mapping_rejects_unicode_digits_and_duplicate_source_ids() -> None:
    """Non-ASCII digits are never treated as NS 4102 numbers; duplicate source_ids raise."""
    assert mapping.target_account("1\u0662\u0663\u0664") is None
    assert mapping.is_bank_series_target("192²") is False

    with pytest.raises(InvalidAccountMappingError, match="flere ganger"):
        mapping.validate_account_mappings(
            [
                ("1920:01", "1921", "Nordea", True),
                ("1920:01", "1920", None, None),
            ],
            existing_accounts={},
        )


# --- 5. Repatriation completeness, FNR defense-in-depth, dump grouping & spool cleanup ---


def test_repatriation_completeness_fnr_hardening_and_dump_single_year_grouping(
    client: TestClient,
) -> None:
    """Repatriation includes extra invoice attachments, OCR files, and skattemelding attachments;
    FNR redaction catches RF-1086-U filenames and raw <foedselsnummer> XMLs for viewers;
    single-year dump selects the requested year's account grouping.
    """
    session = register(client, "pass1-rep@example.no", full_name="Pass1 Tester")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Komplett Test AS")
    company_id = int(company["id"])
    bank_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    assert bank_resp.status_code == 201, bank_resp.text

    draft = create_draft(client, company_id)
    issued = issue(client, company_id, draft["id"])
    assert issued.status_code == 201, issued.text
    invoice_id = int(issued.json()["id"])

    rf_id = insert_aksjonaer_filing(client, company_id, year=THIS_YEAR)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def seed() -> None:
        from myntos.aksjonaer.models import AksjonaerFilingDocument

        ea_bytes = b"%PDF-1.7 extra invoice attachment"
        ocr_bytes = b"NY000010OCR-DATA-LINE"
        skatt_att_bytes = b"%PDF-1.7 skattemelding vedlegg"
        rf_u_bytes = (
            b"<underskjema><AksjonarFodselsnummer>01015450301</AksjonarFodselsnummer></underskjema>"
        )

        ea_key = await storage.save(
            content=ea_bytes, filename="vedlegg.pdf", content_type="application/pdf"
        )
        ocr_key = await storage.save(
            content=ocr_bytes, filename="nets-ocr.txt", content_type="text/plain"
        )
        sk_key = await storage.save(
            content=skatt_att_bytes, filename="skatt-vedlegg.pdf", content_type="application/pdf"
        )
        rf_u_key = await storage.save(
            content=rf_u_bytes,
            filename="RF-1086-U-910000012-2026.xml",
            content_type="application/xml",
        )

        async with sessions() as db:
            db.add_all(
                [
                    InvoiceExtraAttachment(
                        company_id=company_id,
                        sales_document_id=invoice_id,
                        filename="vedlegg.pdf",
                        content_type="application/pdf",
                        size_bytes=len(ea_bytes),
                        sha256=hashlib.sha256(ea_bytes).hexdigest(),
                        storage_key=ea_key,
                    ),
                    OcrImportFile(
                        company_id=company_id,
                        filename="nets-ocr.txt",
                        file_format="nets_ocr",
                        sha256=hashlib.sha256(ocr_bytes).hexdigest(),
                        byte_size=len(ocr_bytes),
                        storage_key=ocr_key,
                    ),
                    SkattemeldingAttachment(
                        company_id=company_id,
                        year=THIS_YEAR,
                        filename="skatt-vedlegg.pdf",
                        content_type="application/pdf",
                        byte_size=len(skatt_att_bytes),
                        sha256=hashlib.sha256(skatt_att_bytes).hexdigest(),
                        storage_key=sk_key,
                    ),
                    # Filing with literal <foedselsnummer> even without answers["naeringstype"].
                    SkattemeldingFiling(
                        company_id=company_id,
                        year=THIS_YEAR,
                        status="sendt",
                        melding_id="SKI:99:1",
                        partsnummer=3001570199,
                        content_hash="d" * 64,
                        has_auditor=False,
                        aarsresultat=Decimal("0.00"),
                        skattemessig_resultat=Decimal("0.00"),
                        findings=[],
                        validation_status="validertOK",
                        validation_xml="<ok/>",
                        answers={},
                        request_xml="<skatt><foedselsnummer>01015450301</foedselsnummer></skatt>",
                    ),
                    # RF-1086-U filename under an unexpected document_type must still be redacted.
                    AksjonaerFilingDocument(
                        filing_id=rf_id,
                        document_type="altinn_vedlegg",
                        filename="RF-1086-U-910000012-2026.xml",
                        content_type="application/xml",
                        byte_size=len(rf_u_bytes),
                        sha256=hashlib.sha256(rf_u_bytes).hexdigest(),
                        storage_key=rf_u_key,
                    ),
                ]
            )
            # Give account 3000 a distinct grouping in THIS_YEAR vs THIS_YEAR + 1.
            acc_3000 = await db.scalar(
                select(Account).where(
                    Account.company_id == company_id, Account.account_number == "3000"
                )
            )
            assert acc_3000 is not None
            db.add(
                AccountGrouping(
                    account_id=acc_3000.id,
                    financial_year=THIS_YEAR + 1,
                    grouping_category="salgsinntekt",
                    grouping_code="3100",
                )
            )
            await db.commit()

    portal.call(seed)

    # Owner gets full § 13 completeness including extra invoice attachment, OCR file, and skatt att.
    owner_rep = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert owner_rep.status_code == 200, owner_rep.text
    with zipfile.ZipFile(io.BytesIO(owner_rep.content)) as zf:
        names = set(zf.namelist())
        assert any(n.startswith("fakturaer/vedlegg/") and n.endswith("vedlegg.pdf") for n in names)
        assert any(n.startswith("bank/ocr_id") and n.endswith("nets-ocr.txt") for n in names)
        assert any(
            n.startswith("innleveringer/skattemelding/") and n.endswith("skatt-vedlegg.pdf")
            for n in names
        )
        assert any("RF-1086-U-" in n for n in names)

    # Single-year dump for THIS_YEAR uses THIS_YEAR's grouping (3000), not THIS_YEAR + 1 (3100).
    dump_resp = client.get(f"/api/v1/companies/{company_id}/eksport/dump?aar={THIS_YEAR}")
    assert dump_resp.status_code == 200, dump_resp.text
    with zipfile.ZipFile(io.BytesIO(dump_resp.content)) as zf:
        kontoplan = json.loads(zf.read("data/kontoplan.json"))
        acc_3000_row = next(a for a in kontoplan if a["number"] == "3000")
        assert acc_3000_row["grouping_code"] == "3000"

    # Viewer (LEDGER_READ only) must NOT receive RF-1086-U or <foedselsnummer> skattemelding files.
    join_company(client, company_id, email="revisor-pass1@example.no", role="viewer")
    viewer_rep = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert viewer_rep.status_code == 200, viewer_rep.text
    with zipfile.ZipFile(io.BytesIO(viewer_rep.content)) as zf:
        v_names = set(zf.namelist())
        assert not any("RF-1086-U-" in n for n in v_names)
        assert not any("skattemelding.xml" in n for n in v_names)
        assert not any("skatt-vedlegg.pdf" in n for n in v_names)
        # Non-PII operational attachments remain available to the auditor.
        assert any(n.startswith("fakturaer/vedlegg/") for n in v_names)
        assert any(n.startswith("bank/ocr_id") for n in v_names)

    viewer_dump = client.get(f"/api/v1/companies/{company_id}/eksport/dump")
    assert viewer_dump.status_code == 200, viewer_dump.text
    with zipfile.ZipFile(io.BytesIO(viewer_dump.content)) as zf:
        vd_names = set(zf.namelist())
        assert not any("RF-1086-U-" in n for n in vd_names)
        assert not any("skattemelding.xml" in n for n in vd_names)
        assert not any("skatt-vedlegg.pdf" in n for n in vd_names)


def test_compare_vat_2711_and_route_closes_spool_on_teardown_error(
    client: TestClient,
) -> None:
    """compare._vat_accounts always includes 2711; export routes close spool if db.close fails."""
    session = register(client, "pass1-spool@example.no", full_name="Spool Tester")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Spool Test AS")
    company_id = int(company["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def check_vat_set() -> set[str]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == company_id))
            assert comp is not None
            return await saft_compare._vat_accounts(db, comp, 2099)

    vat_set = portal.call(check_vat_set)
    assert "2711" in vat_set

    # Verify export route closes built.spool if db cleanup raises before streaming starts.
    closed_spools: list[bool] = []
    orig_build = repatriation.build_complete_export

    async def tracked_build(*args: Any, **kwargs: Any) -> repatriation.CompleteExport:
        built = await orig_build(*args, **kwargs)
        orig_close = built.spool.close

        def _mark_closed() -> None:
            closed_spools.append(True)
            orig_close()

        built.spool.close = _mark_closed  # type: ignore[method-assign]
        return built

    with (
        patch.object(repatriation, "build_complete_export", side_effect=tracked_build),
        patch(
            "myntos.api.v1.saft.release_db_before_io",
            new=AsyncMock(side_effect=RuntimeError("simulated teardown failure")),
        ),
    ):
        resp = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")

    assert resp.status_code == 500
    assert closed_spools == [True]
