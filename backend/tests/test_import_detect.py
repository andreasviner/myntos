"""Auto-detection API (``POST .../import/gjenkjenn``) and formats catalogue tests."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from pypdf import PdfWriter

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
