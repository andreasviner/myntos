"""Focused regression tests for Pass 2 audit of ``be-saft-export-read``.

Covers high- and medium-severity security, DoS, RBAC/PII, and crash fixes in:
- ``myntos.saft.repatriation`` & ``myntos.saft.dump_export`` (ENK base64 envelope
  ``skattemeldingPersonlig`` / ``beregnetSkattPersonlig`` FNR redaction for viewers,
  plus substring RF-1086-U / årsregnskap signature redaction)
- ``myntos.saft.reader.archives`` (cumulative inner-ZIP decompression cap charged
  even on oversized/corrupt nested ZIP bombs, inverted ``SelectionStartDate`` guard)
- ``myntos.saft.archive`` (cumulative ``MAX_EXPORT_BYTES`` charged across broken/
  oversized ZIP members, ``software[:255]`` / NUL sanitization, comment-padded
  ``xml-stylesheet`` & nested XHTML/SVG/MathML content-type hardening)
- ``myntos.saft.xlsx_reader`` (streaming Expat worksheet & shared-string parsing,
  XML element-count caps on sheets & metadata XMLs, shared-string char/count caps)
- ``myntos.saft.reader.parser`` (``PeriodEnd=0`` ordinal crash & wrong-year fix,
  inverted date-span rejection, ``CurrencyCode`` 3-letter ASCII validation)
- ``myntos.saft.mapping`` (NUL-byte rejection preventing PostgreSQL JSONB/VARCHAR 500s)
- ``myntos.saft.check`` (non-finite / extreme-exponent Decimal guard, control-char
  bank account number IBAN validation bypass)
"""

from __future__ import annotations

import base64
import hashlib
import io
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.saft import archive as export_archive
from myntos.saft import check as saft_check
from myntos.saft import mapping, xlsx_reader
from myntos.saft.errors import InvalidAccountMappingError, InvalidSaftFileError
from myntos.saft.export import (
    ZERO,
    Address,
    AuditFile,
    Balance,
    BankAccountEntry,
    CompanyHeader,
    GLAccount,
)
from myntos.saft.reader import archives as saft_archives
from myntos.saft.reader import parser as saft_parser
from myntos.skattemelding.models import SkattemeldingAttachment, SkattemeldingFiling
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.conftest import insert_aksjonaer_filing, join_company, register
from tests.test_cashflow_api import ORGNR, THIS_YEAR, create_company


def _make_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _minimal_saft_xml(
    *,
    selection_xml: str = (
        "<PeriodStart>1</PeriodStart><PeriodStartYear>2026</PeriodStartYear>"
        "<PeriodEnd>12</PeriodEnd><PeriodEndYear>2026</PeriodEndYear>"
    ),
    debit_currency_xml: str = "",
) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">'
        "<Header>"
        "<AuditFileVersion>1.30</AuditFileVersion>"
        "<Company><RegistrationNumber>910000012</RegistrationNumber><Name>Test AS</Name></Company>"
        f"<SelectionCriteria>{selection_xml}</SelectionCriteria>"
        "</Header>"
        "<MasterFiles/>"
        "<GeneralLedgerEntries>"
        "<NumberOfEntries>1</NumberOfEntries>"
        "<TotalDebit>100.00</TotalDebit>"
        "<TotalCredit>100.00</TotalCredit>"
        "<Journal><JournalID>GL</JournalID><Description>GL</Description><Type>GL</Type>"
        "<Transaction>"
        "<TransactionID>1</TransactionID>"
        "<Period>1</Period>"
        "<PeriodYear>2026</PeriodYear>"
        "<TransactionDate>2026-01-15</TransactionDate>"
        "<Description>Test</Description>"
        "<Line><RecordID>1</RecordID><AccountID>1920</AccountID><Description>A</Description>"
        f"<DebitAmount><Amount>100.00</Amount>{debit_currency_xml}</DebitAmount></Line>"
        "<Line><RecordID>2</RecordID><AccountID>3000</AccountID><Description>B</Description>"
        "<CreditAmount><Amount>100.00</Amount></CreditAmount></Line>"
        "</Transaction>"
        "</Journal>"
        "</GeneralLedgerEntries>"
        "</AuditFile>"
    ).encode()


# --- 1. ENK base64 skattemeldingPersonlig & RF-1086-U / signature FNR redaction ---


def test_viewer_export_redacts_base64_enk_skattemelding_and_substring_rf1086_u(
    client: TestClient,
) -> None:
    """Base64-wrapped ``skattemeldingPersonlig`` envelopes (with no plaintext
    ``<foedselsnummer>``) and non-prefix RF-1086-U / signature filenames must be
    omitted from ``/eksport/komplett`` and ``/eksport/dump`` for ``viewer`` roles.
    """
    session = register(client, "pass2-fnr@example.no", full_name="Pass2 Owner")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Pass2 FNR Test AS")
    company_id = int(company["id"])
    rf_id = insert_aksjonaer_filing(client, company_id, year=THIS_YEAR)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    inner_personlig = base64.b64encode(
        b"<skattemelding><foedselsnummer>01015450301</foedselsnummer></skattemelding>"
    ).decode("ascii")
    envelope_xml = (
        "<skattemeldingOgNaeringsspesifikasjonRequest>"
        "<dokumenter><dokument><type>skattemeldingPersonlig</type>"
        f"<content>{inner_personlig}</content></dokument></dokumenter>"
        "</skattemeldingOgNaeringsspesifikasjonRequest>"
    )
    assert "foedselsnummer" not in envelope_xml.lower()

    async def seed() -> None:
        from myntos.aksjonaer.models import AksjonaerFilingDocument

        att_bytes = b"%PDF-1.7 enk vedlegg"
        rf_u_bytes = (
            b"<underskjema><AksjonarFodselsnummer>01015450301</AksjonarFodselsnummer></underskjema>"
        )
        att_key = await storage.save(
            content=att_bytes, filename="enk-vedlegg.pdf", content_type="application/pdf"
        )
        rf_u_key = await storage.save(
            content=rf_u_bytes,
            filename="2026-RF-1086-U-910000012.xml",
            content_type="application/xml",
        )
        async with sessions() as db:
            db.add_all(
                [
                    SkattemeldingFiling(
                        company_id=company_id,
                        year=THIS_YEAR,
                        status="sendt",
                        melding_id="SKI:99:2",
                        partsnummer=3001570200,
                        content_hash="e" * 64,
                        has_auditor=False,
                        aarsresultat=Decimal("0.00"),
                        skattemessig_resultat=Decimal("0.00"),
                        findings=[],
                        validation_status="validertOK",
                        validation_xml="<beregnetSkattPersonlig/>",
                        answers={},
                        request_xml=envelope_xml,
                    ),
                    SkattemeldingAttachment(
                        company_id=company_id,
                        year=THIS_YEAR,
                        filename="enk-vedlegg.pdf",
                        content_type="application/pdf",
                        byte_size=len(att_bytes),
                        sha256=hashlib.sha256(att_bytes).hexdigest(),
                        storage_key=att_key,
                    ),
                    AksjonaerFilingDocument(
                        filing_id=rf_id,
                        document_type="altinn_vedlegg",
                        filename="2026-RF-1086-U-910000012.xml",
                        content_type="application/xml",
                        byte_size=len(rf_u_bytes),
                        sha256=hashlib.sha256(rf_u_bytes).hexdigest(),
                        storage_key=rf_u_key,
                    ),
                ]
            )
            await db.commit()

    portal.call(seed)

    # Owner (LEDGER_WRITE) receives all archived filings.
    owner_rep = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert owner_rep.status_code == 200
    with zipfile.ZipFile(io.BytesIO(owner_rep.content)) as zf:
        o_names = set(zf.namelist())
        assert any(n.endswith("skattemelding.xml") for n in o_names)
        assert any(n.endswith("enk-vedlegg.pdf") for n in o_names)
        assert any("RF-1086-U-" in n for n in o_names)

    # Viewer (LEDGER_READ only) must NOT receive base64 skattemeldingPersonlig,
    # its attachments, or mid-filename RF-1086-U files in either export.
    join_company(client, company_id, email="revisor-pass2@example.no", role="viewer")
    for route in ("eksport/komplett", "eksport/dump"):
        resp = client.get(f"/api/v1/companies/{company_id}/{route}")
        assert resp.status_code == 200, resp.text
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            v_names = set(zf.namelist())
            assert not any("skattemelding.xml" in n for n in v_names), route
            assert not any("validering.xml" in n for n in v_names), route
            assert not any("enk-vedlegg.pdf" in n for n in v_names), route
            assert not any("RF-1086-U-" in n for n in v_names), route


# --- 2. Nested ZIP cumulative decompression cap & header span guard ---------------


def test_nested_saft_members_charges_oversized_inner_zips_against_total_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated oversized inner ZIPs must exhaust _MAX_NESTED_ZIP_TOTAL_BYTES immediately."""
    monkeypatch.setattr(saft_archives, "MAX_UPLOAD_BYTES", 1_500)
    monkeypatch.setattr(saft_archives, "_MAX_NESTED_ZIP_TOTAL_BYTES", 1_000)
    monkeypatch.setattr(saft_archives, "_CHUNK", 256)

    valid_inner = _make_zip({"saft_2026.xml": _minimal_saft_xml()})
    assert len(valid_inner) < 1_000
    oversized_payload = b"0" * 1_200
    outer_bytes = _make_zip(
        {
            "01_bomb.zip": oversized_payload,
            "02_bomb.zip": oversized_payload,
            "03_valid.zip": valid_inner,
        }
    )
    with zipfile.ZipFile(io.BytesIO(outer_bytes)) as archive:
        # 01_bomb (1200B <= MAX_UPLOAD_BYTES 1500B) trips budget (1000B) at 1001B and
        # charges total_inner_bytes immediately, halting before 02_bomb and 03_valid.zip.
        found = saft_archives.nested_saft_members(archive)
        assert found == []

    # Inverted SelectionStartDate > SelectionEndDate returns None from header sniff.
    inverted = _minimal_saft_xml(
        selection_xml=(
            "<SelectionStartDate>2026-12-31</SelectionStartDate>"
            "<SelectionEndDate>2026-01-01</SelectionEndDate>"
        )
    )
    assert saft_archives.saft_header_year_span(io.BytesIO(inverted)) is None


# --- 3. archive.py ZIP bomb bypass, software[:255], and active XML detection ------


def test_archive_keep_charges_broken_oversized_members_against_export_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    client: TestClient,
) -> None:
    """Oversized members failing _read_member still count toward MAX_EXPORT_BYTES,
    and overly long/NUL software & export_name strings are sanitized to VARCHAR(255).
    """
    session = register(client, "pass2-archive@example.no", full_name="Archive Tester")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Archive Cap AS")
    company_id = int(company["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    monkeypatch.setattr(export_archive, "MAX_DOCUMENT_BYTES", 1_000)
    monkeypatch.setattr(export_archive, "MAX_EXPORT_BYTES", 1_500)
    monkeypatch.setattr(export_archive, "_STEP", 256)

    bomb_zip = _make_zip(
        {
            "a.bin": b"A" * 1_200,
            "b.bin": b"B" * 1_200,
            "c.bin": b"C" * 1_200,
        }
    )
    working = LocalWorkingStore(tmp_path / "working")
    storage = LocalDocumentStorage(tmp_path / "docs")

    # Simulate forged central-directory sizes by marking entries unskipped without
    # mutating ZipInfo.file_size (which zipfile checks against the local header).
    def _unskipped_entries(zf: zipfile.ZipFile) -> list[export_archive.Entry]:
        return [
            export_archive.Entry(info=info, path=export_archive.path_of(info), skip=None)
            for info in zf.infolist()
            if not info.is_dir()
        ]

    monkeypatch.setattr(export_archive, "entries", _unskipped_entries)

    async def _noop_progress(_done: int, _total: int) -> None:
        return None

    async def _as_chunks(data: bytes) -> AsyncIterator[bytes]:
        yield data

    async def _run_bomb() -> None:
        stored = await working.save(_as_chunks(bomb_zip))
        await export_archive.keep(
            sessions,
            storage,
            working,
            key=stored.key,
            file_name="bomb.zip",
            company_id=company_id,
            import_pk=None,  # type: ignore[arg-type]
            software="X" * 400,
            user_id=None,
            progress=_noop_progress,
        )

    with pytest.raises(InvalidSaftFileError, match="8 GB"):
        portal.call(_run_bomb)

    # Also verify long software (>255 chars) and NUL bytes in file_name persist cleanly.
    small_zip = _make_zip({"kvittering.pdf": b"%PDF-1.7 test"})

    async def _run_long_software() -> tuple[str | None, str]:
        from sqlalchemy import select

        from myntos.saft.models import ImportedDocument

        stored = await working.save(_as_chunks(small_zip))
        await export_archive.keep(
            sessions,
            storage,
            working,
            key=stored.key,
            file_name="export\x00" + ("n" * 300) + ".zip",
            company_id=company_id,
            import_pk=None,  # type: ignore[arg-type]
            software="S\x00" + ("w" * 300),
            user_id=None,
            progress=_noop_progress,
        )
        async with sessions() as db:
            doc = await db.scalar(
                select(ImportedDocument).where(ImportedDocument.company_id == company_id)
            )
            assert doc is not None
            return doc.software, doc.export_name

    saved_sw, saved_name = portal.call(_run_long_software)
    assert saved_sw is not None and len(saved_sw) == 255 and "\x00" not in saved_sw
    assert len(saved_name) == 255 and "\x00" not in saved_name


def test_archive_content_type_blocks_comment_padded_xsl_and_nested_xhtml() -> None:
    """Comment-padded xml-stylesheet past 4 KB and nested XHTML/SVG stay octet-stream."""
    padded_xsl = (
        b'<?xml version="1.0"?>'
        b"<!-- " + (b"x" * 5_000) + b" -->"
        b'<?xml-stylesheet type="text/xsl" href="evil.xsl"?>'
        b"<Invoice/>"
    )
    nested_xhtml = (
        b'<?xml version="1.0"?>'
        b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">'
        b'<script xmlns="http://www.w3.org/1999/xhtml">alert(1)</script>'
        b"</Invoice>"
    )
    nested_svg = (
        b'<?xml version="1.0"?><AuditFile><svg xmlns="http://www.w3.org/2000/svg"/></AuditFile>'
    )
    clean_ubl = (
        b'<?xml version="1.0"?>'
        b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">'
        b"<ID>1001</ID></Invoice>"
    )
    assert export_archive.content_type_of(padded_xsl) == "application/octet-stream"
    assert export_archive.content_type_of(nested_xhtml) == "application/octet-stream"
    assert export_archive.content_type_of(nested_svg) == "application/octet-stream"
    assert export_archive.content_type_of(clean_ubl) == "application/xml"


# --- 4. xlsx_reader streaming element-count & shared-string caps ------------------


def test_xlsx_reader_enforces_streaming_element_and_shared_string_caps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty-tag bombs in sheet1.xml / styles.xml and huge sharedStrings are rejected."""
    wb = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        b'<sheets><sheet name="Ark1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" '
        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        b'Target="worksheets/sheet1.xml"/></Relationships>'
    )

    # 1. Sheet empty-tag element bomb trips MAX_XLSX_XML_ELEMENTS without DOM allocation.
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_XML_ELEMENTS", 80)
    many_cells = (
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b'<sheetData><row r="1">' + (b"<c/>" * 100) + b"</row></sheetData></worksheet>"
    )
    sheet_bomb = _make_zip(
        {
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": rels,
            "xl/worksheets/sheet1.xml": many_cells,
        }
    )
    with pytest.raises(InvalidSaftFileError, match="for mye XML"):
        xlsx_reader.read_xlsx(sheet_bomb)

    # 2. Metadata XML (styles.xml) element bomb trips _MAX_XLSX_METADATA_ELEMENTS.
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_XML_ELEMENTS", 10_000_000)
    monkeypatch.setattr(xlsx_reader, "_MAX_XLSX_METADATA_ELEMENTS", 30)
    styles_bomb = _make_zip(
        {
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": rels,
            "xl/styles.xml": (
                b'<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                + (b"<x/>" * 50)
                + b"</styleSheet>"
            ),
            "xl/worksheets/sheet1.xml": (
                b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b'<sheetData><row r="1"><c r="A1"><v>1</v></c></row></sheetData></worksheet>'
            ),
        }
    )
    with pytest.raises(InvalidSaftFileError, match="for mye XML"):
        xlsx_reader.read_xlsx(styles_bomb)

    # 3. sharedStrings.xml cumulative character bomb trips MAX_XLSX_MATERIALIZED_CHARS.
    monkeypatch.setattr(xlsx_reader, "_MAX_XLSX_METADATA_ELEMENTS", 200_000)
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_MATERIALIZED_CHARS", 100)
    ss_bomb = _make_zip(
        {
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": rels,
            "xl/sharedStrings.xml": (
                b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b"<si><t>" + (b"Z" * 150) + b"</t></si></sst>"
            ),
            "xl/worksheets/sheet1.xml": (
                b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b"<sheetData/></worksheet>"
            ),
        }
    )
    with pytest.raises(InvalidSaftFileError, match="for mye tekstdata"):
        xlsx_reader.read_xlsx(ss_bomb)

    # 4. Rich inline strings (<is><r><t>) and rich shared strings (<si><r><t>) still parse cleanly.
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_MATERIALIZED_CHARS", 50_000_000)
    rich_xlsx = _make_zip(
        {
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": rels,
            "xl/sharedStrings.xml": (
                b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b'<si><r><t xml:space="preserve">Hei </t></r><r><t>verden</t></r></si></sst>'
            ),
            "xl/worksheets/sheet1.xml": (
                b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b'<sheetData><row r="1">'
                b'<c r="A1" t="s"><v>0</v></c>'
                b'<c r="B1" t="inlineStr"><is><r><t>Del </t></r><r><t>2</t></r></is></c>'
                b'<c r="C1" t="b"><v>1</v></c>'
                b"</row></sheetData></worksheet>"
            ),
        }
    )
    parsed = xlsx_reader.read_xlsx(rich_xlsx)
    assert parsed[0].rows == (("Hei verden", "Del 2", "TRUE"),)


# --- 5. SAF-T parser _period() & CurrencyCode hardening ---------------------------


def test_saft_parser_rejects_period_zero_inverted_dates_and_bad_currency_code() -> None:
    """PeriodEnd=0/99, inverted date spans, and non-3-letter CurrencyCode raise cleanly."""
    # PeriodEnd=0, PeriodEndYear=1 previously crashed outside try with ValueError.
    zero_year1 = _minimal_saft_xml(
        selection_xml=(
            "<PeriodStart>1</PeriodStart><PeriodStartYear>1</PeriodStartYear>"
            "<PeriodEnd>0</PeriodEnd><PeriodEndYear>1</PeriodEndYear>"
        )
    )
    with pytest.raises(InvalidSaftFileError, match="periode"):
        saft_parser.read_bytes(zero_year1)

    # PeriodEnd=0, PeriodEndYear=2025 previously returned 2024-12-31 silently.
    zero_2025 = _minimal_saft_xml(
        selection_xml=(
            "<PeriodStart>1</PeriodStart><PeriodStartYear>2025</PeriodStartYear>"
            "<PeriodEnd>0</PeriodEnd><PeriodEndYear>2025</PeriodEndYear>"
        )
    )
    with pytest.raises(InvalidSaftFileError, match="periode"):
        saft_parser.read_bytes(zero_2025)

    # PeriodEnd=99 is rejected while closing period 13 remains accepted as Dec 31.
    too_high = _minimal_saft_xml(
        selection_xml=(
            "<PeriodStart>1</PeriodStart><PeriodStartYear>2026</PeriodStartYear>"
            "<PeriodEnd>99</PeriodEnd><PeriodEndYear>2026</PeriodEndYear>"
        )
    )
    with pytest.raises(InvalidSaftFileError, match="periode"):
        saft_parser.read_bytes(too_high)

    period_13 = _minimal_saft_xml(
        selection_xml=(
            "<PeriodStart>1</PeriodStart><PeriodStartYear>2026</PeriodStartYear>"
            "<PeriodEnd>13</PeriodEnd><PeriodEndYear>2026</PeriodEndYear>"
        )
    )
    bal_13 = saft_parser.read_bytes(period_13)
    assert bal_13.start == date(2026, 1, 1)
    assert bal_13.end == date(2026, 12, 31)

    # Inverted SelectionStartDate > SelectionEndDate raises InvalidSaftFileError.
    inverted_dates = _minimal_saft_xml(
        selection_xml=(
            "<SelectionStartDate>2026-12-31</SelectionStartDate>"
            "<SelectionEndDate>2026-01-01</SelectionEndDate>"
        )
    )
    with pytest.raises(InvalidSaftFileError, match="periode"):
        saft_parser.read_bytes(inverted_dates)

    # Non-3-letter ASCII CurrencyCode cannot slip through to PostgreSQL String(3).
    for bad_ccy in ("EURO", "US", "US$", "NO1"):
        bad_xml = _minimal_saft_xml(
            debit_currency_xml=(
                f"<CurrencyCode>{bad_ccy}</CurrencyCode>"
                "<CurrencyAmount>10.00</CurrencyAmount><ExchangeRate>10.0</ExchangeRate>"
            )
        )
        with pytest.raises(InvalidSaftFileError, match="valutakoden"):
            saft_parser.read_entries_bytes(bad_xml)


# --- 6. mapping.py NUL-byte rejection ---------------------------------------------


def test_mapping_rejects_nul_bytes_and_strips_on_stored_parse() -> None:
    """NUL bytes in mapping source_id or description raise 422 instead of PG 500."""
    with pytest.raises(InvalidAccountMappingError):
        mapping.validate_account_mappings(
            [("1920\x00:01", "1921", "Nordea", True)],
            existing_accounts={},
        )
    with pytest.raises(InvalidAccountMappingError):
        mapping.validate_account_mappings(
            [("1920:01", "1921", "Nordea\x00Bank", True)],
            existing_accounts={},
        )

    parsed = mapping.parse_stored_mappings(
        {
            "1920\x00:01": {"target_number": "1921"},
            "1920:02": {"target_number": "192\x001"},
            "1920:03": {"target_number": "1922", "description": "Spare\x00konto"},
        }
    )
    assert parsed is not None
    assert list(parsed.keys()) == ["1920:03"]
    assert parsed["1920:03"].description == "Sparekonto"


# --- 7. check.py non-finite Decimal & control-char bank IBAN guard ----------------


def test_saft_check_handles_nonfinite_decimals_and_control_char_bank_number() -> None:
    """Infinity / huge-exponent Decimals never raise InvalidOperation; NUL bank number
    cannot hide an invalid IBAN from saft.check.
    """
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
            bank_accounts=(BankAccountEntry(account_number="\x00", iban="INVALID-IBAN"),),
        ),
        accounts=(
            GLAccount(
                account_id="1920",
                description="Bank",
                grouping_category="balanse",
                grouping_code="1920",
                created=None,
                opening=Balance(Decimal("1E+30"), ZERO),
                closing=Balance(Decimal("Infinity"), ZERO),
            ),
        ),
    )
    codes = {f.code for f in saft_check.check(audit)}
    assert "ugyldig_iban" in codes
    assert "ugyldig_desimalpresisjon" in codes
