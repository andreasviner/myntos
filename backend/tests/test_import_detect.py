"""Auto-detection API (``POST .../import/gjenkjenn``) and formats catalogue tests."""

from __future__ import annotations

import io
import json
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from myntos.domain.server_errors.recorder import RECORDER
from myntos.saft import reader
from myntos.saft.errors import InvalidSaftFileError
from tests.conftest import write
from tests.test_arsoppgjor_api import LAST_YEAR, _books
from tests.test_import_formats import (
    _multi_journal_saft,
    _sie4_fixture,
    _tripletex_csv_fixture,
    _zip,
)
from tests.test_saft_import import ORGNR, saft_file
from tests.test_xlsx_reader import make_xlsx

CAMT_XML = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt/></Document>'
)
EHF_XML = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"/>'
)


def _minimal_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _tripletex_printout_pdf(year: int, orgnr: str) -> bytes:
    """Minimal single-page PDF with real extractable Tripletex cover-page text."""
    # Hand-craft a tiny valid PDF with a Helvetica text stream so pypdf extracts it.
    text = f"Bilag nummer 240-{year} | Org.nr.: {orgnr} | Konteringssammendrag"
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 750 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
        + stream
        + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def test_formats_catalogue_lists_all_supported_programs_and_formats(client: TestClient) -> None:
    company = _books(client)
    resp = client.get(f"/api/v1/companies/{company['id']}/import/formater")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["company_id"] == company["id"]
    slugs = {p["slug"] for p in body["programs"]}
    assert {
        "tripletex",
        "fiken",
        "poweroffice-go",
        "conta",
        "visma-eaccounting",
        "visma-business",
        "dnb-regnskap",
        "sparebank1-regnskap",
        "uni-economy",
        "24sevenoffice",
        "duett",
        "xledger",
        "luca-regnskap",
        "systima",
        "agro-okonomi",
        "fortnox",
        "xero",
        "quickbooks",
    } <= slugs
    fmt_codes = {f["code"] for f in body["formats"]}
    assert {"saft", "tripletex_csv", "sie4", "gbat10", "journal_tabular", "bilag_zip"} <= fmt_codes


def test_detects_all_major_accounting_export_types_in_one_batch(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]

    # 1. SAF-T XML (Visma eAccounting via SoftwareID)
    visma_xml = _multi_journal_saft(LAST_YEAR)
    # 2. Complete Export ZIP (Fiken style: SAF-T + PDF receipts)
    fiken_complete = _zip(
        (f"saft-{LAST_YEAR}.xml", saft_file(year=LAST_YEAR)),
        ("Bilag/kvittering.pdf", b"%PDF-1.7 receipt"),
    )
    # 3. Tripletex CSV dump ZIP
    konto_csv, bilag_csv, saldo_csv = _tripletex_csv_fixture(LAST_YEAR)
    tripletex_zip = _zip(
        (f"Kontospesifikasjon (hovedbok) - (Januar {LAST_YEAR}).csv", konto_csv),
        (f"Bilagsoversikt (journal) - (Januar {LAST_YEAR}).csv", bilag_csv),
        (f"Saldobalanse - (Januar {LAST_YEAR}).csv", saldo_csv),
    )
    # 4. Tripletex printout PDF
    printout_pdf = _tripletex_printout_pdf(LAST_YEAR, ORGNR)
    # 5. SIE4 (.se)
    sie_bytes = _sie4_fixture(LAST_YEAR, ORGNR)
    # 6. GBAT10
    gbat_bytes = f"GBAT10;1;{LAST_YEAR}0115;1;1;{LAST_YEAR};1920;0;100,00;;;;;;;;;;;;Test\n".encode(
        "cp1252"
    )
    # 7. Journal CSV (Xero)
    xero_csv = (
        "Account Transactions\n"
        "Date,Source Type,Reference,Description,Account Code,Debit,Credit\n"
        f"10 Jan {LAST_YEAR},Invoice,1,Sale,1920,100.00,\n"
    ).encode()
    # 8. Journal Excel (.xlsx)
    journal_xlsx = make_xlsx(
        [
            (
                "Hovedbok",
                [
                    ["Bilagsnr", "Dato", "Konto", "Beskrivelse", "Debet", "Kredit"],
                    ["1", f"{LAST_YEAR}-01-10", "1920", "Salg", 100, 0],
                ],
            )
        ]
    )
    # 9. Saldobalanse Excel (.xlsx)
    saldo_xlsx = make_xlsx(
        [("Saldobalanse", [["Konto", "Kontonavn", "Utgående saldo"], [1920, "Bank", 5000]])]
    )
    # 10. Parties CSV
    parties_csv = b"Kundenr;Kundenavn;Orgnr;Adresse\n10001;Nordic AS;999888777;Gata 1\n"
    # 11. Products XLSX
    products_xlsx = make_xlsx(
        [("Produkter", [["Produktnr", "Produktnavn", "Enhetspris"], ["P1", "Konsulent", 1200]])]
    )
    # 12. Standalone Bilag ZIP
    bilag_zip = _zip(("2026-10.pdf", b"%PDF-1.7"), ("kvittering.jpg", b"\xff\xd8\xff\xe0"))
    # 13. Bank camt.053 & EHF & Plain PDF & Unknown
    plain_pdf = _minimal_pdf()

    uploads = [
        ("files", ("visma.xml", visma_xml, "application/xml")),
        ("files", ("fiken-komplett-demo.zip", fiken_complete, "application/zip")),
        ("files", (f"Årsregnskap ({LAST_YEAR}) - Åpent.zip", tripletex_zip, "application/zip")),
        ("files", ("Bilag_September.pdf", printout_pdf, "application/pdf")),
        ("files", ("fortnox.se", sie_bytes, "text/plain")),
        ("files", ("mamut.gbat", gbat_bytes, "text/plain")),
        ("files", ("xero-transactions.csv", xero_csv, "text/csv")),
        (
            "files",
            (
                "hovedbok.xlsx",
                journal_xlsx,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        ),
        (
            "files",
            (
                "saldobalanse.xlsx",
                saldo_xlsx,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        ),
        ("files", ("kunder.csv", parties_csv, "text/csv")),
        (
            "files",
            (
                "produkter.xlsx",
                products_xlsx,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        ),
        ("files", ("poweroffice-bilag.zip", bilag_zip, "application/zip")),
        ("files", ("bank-camt.xml", CAMT_XML, "application/xml")),
        ("files", ("faktura-ehf.xml", EHF_XML, "application/xml")),
        ("files", ("enkelt-faktura.pdf", plain_pdf, "application/pdf")),
        ("files", ("notat.txt", b"Hei verden", "text/plain")),
    ]

    resp = write(client, "POST", f"/api/v1/companies/{cid}/import/gjenkjenn", files=uploads)
    assert resp.status_code == 200, resp.text
    by_name = {f["filename"]: f for f in resp.json()["files"]}

    assert by_name["visma.xml"]["export_type"] == "saft_xml"
    assert by_name["visma.xml"]["program_slug"] == "visma-eaccounting"
    assert by_name["visma.xml"]["orgnr_matches"] is True
    assert by_name["visma.xml"]["years"] == [LAST_YEAR]

    assert by_name["fiken-komplett-demo.zip"]["export_type"] == "complete_export_zip"
    assert by_name["fiken-komplett-demo.zip"]["target_route"] == "ledger_import"

    assert by_name[f"Årsregnskap ({LAST_YEAR}) - Åpent.zip"]["export_type"] == "tripletex_csv_dump"
    assert by_name[f"Årsregnskap ({LAST_YEAR}) - Åpent.zip"]["program_slug"] == "tripletex"
    assert by_name[f"Årsregnskap ({LAST_YEAR}) - Åpent.zip"]["ledger_format"] == "tripletex_csv"

    assert by_name["Bilag_September.pdf"]["export_type"] == "tripletex_printout_pdf"
    assert by_name["Bilag_September.pdf"]["target_route"] == "printout_vedlegg"
    assert by_name["Bilag_September.pdf"]["orgnr_matches"] is True

    assert by_name["fortnox.se"]["export_type"] == "sie4"
    assert by_name["fortnox.se"]["ledger_format"] == "sie4"
    assert by_name["fortnox.se"]["orgnr_matches"] is True

    assert by_name["mamut.gbat"]["export_type"] == "gbat10"
    assert by_name["mamut.gbat"]["ledger_format"] == "gbat10"

    assert by_name["xero-transactions.csv"]["export_type"] == "journal_csv"
    assert by_name["xero-transactions.csv"]["program_slug"] == "xero"

    assert by_name["hovedbok.xlsx"]["export_type"] == "journal_xlsx"
    assert by_name["hovedbok.xlsx"]["ledger_format"] == "journal_xlsx"

    assert by_name["saldobalanse.xlsx"]["export_type"] == "saldobalanse_xlsx"
    assert by_name["saldobalanse.xlsx"]["target_route"] == "saldobalanse"

    assert by_name["kunder.csv"]["export_type"] == "parties_csv"
    assert by_name["kunder.csv"]["target_route"] == "parties"

    assert by_name["produkter.xlsx"]["export_type"] == "products_xlsx"
    assert by_name["produkter.xlsx"]["target_route"] == "products"

    assert by_name["poweroffice-bilag.zip"]["export_type"] == "bilag_zip"
    assert by_name["poweroffice-bilag.zip"]["program_slug"] == "poweroffice-go"
    assert by_name["poweroffice-bilag.zip"]["target_route"] == "bilag_zip"

    assert by_name["bank-camt.xml"]["export_type"] == "bank_camt"
    assert by_name["bank-camt.xml"]["target_route"] == "bank"

    assert by_name["faktura-ehf.xml"]["export_type"] == "ehf_invoice"
    assert by_name["faktura-ehf.xml"]["target_route"] == "ehf"

    assert by_name["enkelt-faktura.pdf"]["export_type"] == "unsupported"
    assert "ZIP-fil" in by_name["enkelt-faktura.pdf"]["summary"]
    assert "Bilag" in by_name["enkelt-faktura.pdf"]["summary"]
    assert by_name["notat.txt"]["export_type"] == "unsupported"


def test_detect_flags_wrong_company_orgnr_warning(client: TestClient) -> None:
    company = _books(client)
    wrong_sie = _sie4_fixture(LAST_YEAR, "812345672")
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/import/gjenkjenn",
        files=[("files", ("annet-selskap.se", wrong_sie, "text/plain"))],
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()["files"][0]
    assert item["orgnr"] == "812345672"
    assert item["orgnr_matches"] is False
    assert "Advarsel" in item["summary"]


def test_detect_requires_auth_and_company_isolation(client: TestClient) -> None:
    company = _books(client)
    # Non-existent / other company -> 404
    other = client.get(f"/api/v1/companies/{company['id'] + 999}/import/formater")
    assert other.status_code == 404
    # Corrupt ZIP handled gracefully without 500
    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/import/gjenkjenn",
        files=[("files", ("bad.zip", b"PK\x03\x04corrupt", "application/zip"))],
    )
    assert bad.status_code == 200
    assert bad.json()["files"][0]["export_type"] == "unsupported"


def test_detect_routes_altinn_mva_and_a07_xml(client: TestClient) -> None:
    company = _books(client)
    mva_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<mvaMeldingDto xmlns="no:skatteetaten:fastsetting:avgift:mva:'
        b'skattemeldingformerverdiavgift:v1.0"/>'
    )
    a07_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b"<A07AOrdningenAvstemmingsinformasjon><mottatt/></A07AOrdningenAvstemmingsinformasjon>"
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/import/gjenkjenn",
        files=[
            ("files", ("mva-t1.xml", mva_xml, "application/xml")),
            ("files", ("a07-2026.xml", a07_xml, "application/xml")),
        ],
    )
    assert resp.status_code == 200, resp.text
    by_name = {f["filename"]: f for f in resp.json()["files"]}
    assert by_name["mva-t1.xml"]["export_type"] == "mva_melding_xml"
    assert by_name["mva-t1.xml"]["target_route"] == "mva"
    assert by_name["a07-2026.xml"]["export_type"] == "a07_avstemming"
    assert by_name["a07-2026.xml"]["target_route"] == "amelding"


def _conta_saft_xml(year: int, *, version: str) -> bytes:
    """Minimal valid SAF-T XML shaped like Conta's v1.30 / v1.40 exports."""
    xml = saft_file(year=year).decode("utf-8")
    return (
        xml.replace(
            "<AuditFileVersion>1.40</AuditFileVersion>",
            f"<AuditFileVersion>{version}</AuditFileVersion>",
        )
        .replace(
            "<SoftwareCompanyName>Tripletex</SoftwareCompanyName>",
            "<SoftwareCompanyName>Conta AS</SoftwareCompanyName>",
        )
        .encode("utf-8")
    )


@pytest.mark.parametrize(
    ("name", "siblings", "expected"),
    [
        # Conta timestamped XMLs inside SAFT-01.01.2024-31.12.2024-v1.40.zip
        (f"SAF-T_Financial_{ORGNR}_20261216112507.xml", (), None),
        (f"SAF-T Financial_{ORGNR}_20261216112507.xml", (), None),
        ("SAFT_1_20261216112507.xml", (), None),
        # Non-split single-part / date / year / month-range naming conventions
        (f"SAF-T Financial_{ORGNR}_20261012200144_1_1.xml", (), None),
        (f"SAF-T_{ORGNR}_2024.xml", (), None),
        ("SAF-T_1_2024.xml", (), None),
        ("SAF-T_2024_2025.xml", (), None),
        ("SAF-T_20240101_20241231.xml", (), None),
        ("SAF-T_2024_01_12.xml", (), None),
        ("SAF-T_2024_1_12.xml", (), None),
        ("exports/2025_1_6.xml", (), None),
        # Genuine multi-part Skatteetaten exports
        (
            f"SAF-T Financial_{ORGNR}_20260101_1_2.xml",
            (
                f"SAF-T Financial_{ORGNR}_20260101_1_2.xml",
                f"SAF-T Financial_{ORGNR}_20260101_2_2.xml",
            ),
            (1, 2),
        ),
        (
            "saft_2024_1_2.xml",
            ("saft_2024_1_2.xml", "saft_2024_2_2.xml"),
            (1, 2),
        ),
        (f"SAF-T Financial_{ORGNR}_20260101120000_2_3.xml", (), (2, 3)),
    ],
)
def test_split_saft_part_distinguishes_timestamps_from_real_split_files(
    name: str,
    siblings: tuple[str, ...],
    expected: tuple[int, int] | None,
) -> None:
    assert reader.split_saft_part(name, sibling_names=siblings) == expected


@pytest.mark.parametrize("version", ["1.30", "1.40"])
def test_conta_timestamped_saft_zip_detects_and_reads_cleanly(
    client: TestClient, version: str
) -> None:
    """Regression: Conta's ZIP contains ``…_<orgnr>_<yyyymmddhhmmss>.xml`` (not split parts)."""
    company = _books(client)
    cid = company["id"]
    xml = _conta_saft_xml(LAST_YEAR, version=version)
    inner_name = f"SAF-T_Financial_{ORGNR}_20261216112507.xml"
    zip_name = f"SAFT-01.01.{LAST_YEAR}-31.12.{LAST_YEAR}-v{version}.zip"
    payload = _zip((inner_name, xml))

    RECORDER.take()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[("files", (zip_name, payload, "application/zip"))],
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()["files"][0]
    assert item["export_type"] == "saft_zip"
    assert item["target_route"] == "ledger_import"
    assert item["ledger_format"] == "saft"
    assert item["program_slug"] == "conta"
    assert item["orgnr_matches"] is True
    assert item["years"] == [LAST_YEAR]
    assert item["details"]["audit_file_version"] == version
    assert RECORDER.take() == []

    # Direct single-file reader & server import intake also accept the ZIP without false refusal.
    entries = reader.read_entries_bytes(payload)
    assert entries.balances.orgnr == ORGNR
    assert entries.balances.audit_file_version == version
    assert RECORDER.take() == []


def test_two_unsplit_1_of_1_years_in_one_zip_are_not_mistaken_for_split_parts(
    client: TestClient,
) -> None:
    """Two ``_1_1.xml`` annual files in one ZIP must report 2 SAF-T files, not 2 split parts."""
    company = _books(client)
    export = _zip(
        (f"SAF-T Financial_{ORGNR}_20250101120000_1_1.xml", saft_file(year=LAST_YEAR - 1)),
        (f"SAF-T Financial_{ORGNR}_20260101120000_1_1.xml", saft_file(year=LAST_YEAR)),
    )
    RECORDER.take()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/bilag/kontroll",
        files={"file": ("to-aar.zip", export)},
    )
    assert resp.status_code == 422, resp.text
    assert "har 2 SAF-T-filer" in resp.json()["detail"]
    assert "delt i" not in resp.json()["detail"]
    assert RECORDER.take() == []


def test_saft_zip_anomalies_log_zero_pii_errors_and_normal_user_mistakes_do_not(
    client: TestClient,
) -> None:
    """Split refusals, SAF-T-named unrecognized ZIPs, and AuditFile parse errors reach /drift/."""
    company = _books(client)
    cid = company["id"]
    secret_name = "HemmeligSelskapAS"

    # 1. Single-member split refusal during /import/gjenkjenn -> logged at ERROR, zero PII.
    lone_split = _zip((f"SAF-T_{secret_name}_20260101_2_3.xml", saft_file(year=LAST_YEAR)))
    RECORDER.take()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[("files", (f"SAFT-{secret_name}.zip", lone_split, "application/zip"))],
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["files"][0]["target_route"] == "unsupported"
    assert "delt i 3 deler" in resp.json()["files"][0]["summary"]
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].template == (
        "SAF-T ZIP rejected single AuditFile member as split (part=%d, total=%d, xml_count=%d)"
    )
    assert recorded[0].route == "POST /companies/{company_id}/import/gjenkjenn"
    serialized = json.dumps(asdict(recorded[0]), default=str)
    assert secret_name not in serialized
    assert ORGNR not in serialized

    # 2. SAF-T-named ZIP that yields no recognized export -> logged at ERROR, zero PII.
    unrecognized_saft_zip = _zip((f"{secret_name}_custom.saft", b"<AuditFile/>"))
    RECORDER.take()
    resp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[
            ("files", (f"SAFT-{secret_name}-2025.zip", unrecognized_saft_zip, "application/zip"))
        ],
    )
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["files"][0]["target_route"] == "unsupported"
    recorded2 = RECORDER.take()
    assert len(recorded2) == 1
    assert recorded2[0].template == (
        "SAF-T-named ZIP archive yielded no recognized export "
        "(members=%d, xml_count=%d, nested_zip_count=%d)"
    )
    assert secret_name not in json.dumps(asdict(recorded2[0]), default=str)

    # 3. Structural parse failure inside a genuine <AuditFile> -> logged at ERROR, zero PII.
    bad_auditfile = (
        saft_file(year=LAST_YEAR)
        .decode("utf-8")
        .replace(f"{LAST_YEAR}-01-01", "not-a-date")
        .encode("utf-8")
    )
    RECORDER.take()
    with pytest.raises(InvalidSaftFileError):
        reader.read_entries_bytes(bad_auditfile)
    recorded3 = RECORDER.take()
    assert len(recorded3) == 1
    assert recorded3[0].template == "SAF-T AuditFile parsing failed (reason=%s, field=%s)"
    assert "not-a-date" not in json.dumps(asdict(recorded3[0]), default=str)

    # 4. Ordinary user mistakes (non-SAF-T ZIP, plain text, password-locked ZIP) stay quiet.
    # Python's zipfile never sets bit 0x1 when writing, so flip the general-purpose flag in
    # both the local header (offset +6) and central directory header (offset +8).
    raw_locked = bytearray(_zip(("saft.xml", b"encrypted")))
    lh = raw_locked.index(b"PK\x03\x04")
    cd = raw_locked.index(b"PK\x01\x02")
    raw_locked[lh + 6] |= 0x1
    raw_locked[cd + 8] |= 0x1
    RECORDER.take()
    normal_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[
            ("files", ("notat.txt", b"Hei verden", "text/plain")),
            ("files", ("diverse.zip", _zip(("readme.txt", b"hei")), "application/zip")),
            ("files", ("SAFT-locked.zip", bytes(raw_locked), "application/zip")),
        ],
    )
    assert normal_resp.status_code == 200, normal_resp.text
    assert "låst med passord" in normal_resp.json()["files"][2]["summary"]
    assert RECORDER.take() == []


def test_split_saft_error_is_localized_in_english_without_i18n_leak(client: TestClient) -> None:
    company = _books(client)
    split_zip = _zip(
        ("saft_1_2.xml", saft_file(year=LAST_YEAR)),
        ("saft_2_2.xml", saft_file(year=LAST_YEAR)),
    )
    RECORDER.take()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        headers={"Accept-Language": "en"},
        files=[("files", ("split.zip", split_zip, "application/zip"))],
    )
    assert resp.status_code == 422, resp.text
    assert "split into 2 parts" in resp.json()["detail"]
    templates = [occ.template for occ in RECORDER.take()]
    assert not any("untranslated" in tpl.lower() for tpl in templates)
