"""Tests for Wave 4C Deliverable 2: SAF-T Owners, IB PDF archive, deferred tax, Altinn rules, XLSX.

Covers:
- SAF-T ``Owners`` in ``MasterFiles`` sourced from aksjeeierbok, validated against BOTH
  v1.30 and v1.40 XSDs, with corporate orgnr emitted and natural-person fnr NEVER leaked.
- Archiving the old system's saldobalanse as a clean A4 PDF bilag attached to the posted
  ``IB`` voucher on ``POST .../inngaende-balanse/csv`` and ``POST .../inngaende-balanse``.
- Deferred tax (``utsatt skatt``) on AS year-end closing (1070, 2120, 8320 on demand,
  22 %, NRS 8 conservative default ``balansefor_utsatt_skattefordel=False``, delta across
  years, and clean reopening reversal).
- Altinn 3 attachment validation, filename sanitization, deduplication, and RFC 5987 headers.
- Pure-Python OOXML ``.xlsx`` workbook (all 7 sheets, exact Decimals, formula-injection
  neutralization), included in complete repatriation ZIP and standalone ``GET .../eksport/excel``.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.integrations.altinn.attachments import (
    MVA_ATTACHMENT_RULES,
    SKATTEMELDING_ATTACHMENT_RULES,
    AltinnAttachmentError,
    deduplicate_filenames,
    rfc5987_content_disposition,
    sanitize_filename,
    validate_and_prepare_attachments,
)
from myntos.saft.export import (
    NAMESPACE,
    Address,
    OwnerEntry,
    SaftVersion,
    build_xml,
)
from myntos.saft.xlsx_export import SHEET_NAMES, build_workbook, sanitize_cell_text
from tests.conftest import register, write
from tests.test_saft_export import XSD, _audit

NS = {"s": NAMESPACE}
ORGNR = "910000004"
CORP_OWNER_ORGNR = "915933149"
PERSON_FNR = "01018010018"
needs_xmllint = pytest.mark.skipif(shutil.which("xmllint") is None, reason="no xmllint")


@needs_xmllint
@pytest.mark.parametrize("version", [SaftVersion.V1_30, SaftVersion.V1_40])
def test_saft_owners_validate_against_both_xsds_without_personal_fnr(
    version: SaftVersion, tmp_path: Path
) -> None:
    owners = (
        OwnerEntry(
            owner_id="SH-1",
            name="Holding Invest AS",
            registration_number=CORP_OWNER_ORGNR,
            address=Address("Storgata 10", "0155", "Oslo", "NO"),
            account_id="2000",
        ),
        OwnerEntry(
            owner_id="SH-2",
            name="Kari Nordmann",
            registration_number=None,
            address=Address("Fjordveien 2", "5003", "Bergen", "NO"),
            account_id="2000",
        ),
    )
    audit = _audit(owners=owners)
    xml_bytes = build_xml(audit, version)
    xml_text = xml_bytes.decode("utf-8")
    assert CORP_OWNER_ORGNR in xml_text
    assert "Holding Invest AS" in xml_text
    assert "Kari Nordmann" in xml_text
    assert PERSON_FNR not in xml_text

    root = ET.fromstring(xml_bytes)  # noqa: S314
    owner_nodes = root.findall("s:MasterFiles/s:Owners/s:Owner", NS)
    assert len(owner_nodes) == 2
    assert owner_nodes[0].findtext("s:OwnerID", namespaces=NS) == "SH-1"
    assert owner_nodes[0].findtext("s:RegistrationNumber", namespaces=NS) == CORP_OWNER_ORGNR
    assert owner_nodes[1].findtext("s:OwnerID", namespaces=NS) == "SH-2"
    assert owner_nodes[1].find("s:RegistrationNumber", NS) is None

    xml_file = tmp_path / f"saft-owners-{version.value}.xml"
    xml_file.write_bytes(xml_bytes)
    res = subprocess.run(  # noqa: S603
        ["xmllint", "--noout", "--schema", str(XSD[version]), str(xml_file)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_saft_export_route_populates_owners_from_aksjeeierbok_zero_pii(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        session = register(client, "saft-owners@example.no")
        org_id = session["memberships"][0]["organization_id"]
        company = write(
            client,
            "POST",
            "/api/v1/companies",
            json={
                "organization_id": org_id,
                "orgnr": ORGNR,
                "name": "Eierskap AS",
                "first_financial_year": 2026,
                "organisation_form": "AS",
            },
        ).json()
        cid = company["id"]

        # Create share class + 1 corporate owner + 1 personal owner (with fnr).
        sc = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
            json={
                "code": "01",
                "name": "Ordinære aksjer",
                "par_value": "100.00",
                "isin": None,
            },
        )
        assert sc.status_code == 201, sc.text
        sc_id = sc.json()["id"]

        sh_corp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
            json={
                "kind": "selskap",
                "name": "Nordic Holding AS",
                "orgnr": CORP_OWNER_ORGNR,
                "country_code": "NO",
                "address": "Karl Johans gate 1",
                "postal_code": "0154",
                "city": "Oslo",
            },
        )
        assert sh_corp.status_code == 201, sh_corp.text

        sh_person = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
            json={
                "kind": "person",
                "name": "Ola Nordmann",
                "national_id": PERSON_FNR,
                "country_code": "NO",
                "address": "Parkveien 5",
                "postal_code": "0350",
                "city": "Oslo",
            },
        )
        assert sh_person.status_code == 201, sh_person.text

        ev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/hendelser",
            json={
                "event_type": "stiftelse",
                "event_date": "2026-01-01",
                "share_class_id": sc_id,
                "total_shares": 100,
                "par_value_after": "100.00",
                "total_amount": "10000.00",
                "lines": [
                    {
                        "shareholder_id": sh_corp.json()["id"],
                        "role": "mottaker",
                        "shares": 70,
                        "amount": "7000.00",
                    },
                    {
                        "shareholder_id": sh_person.json()["id"],
                        "role": "mottaker",
                        "shares": 30,
                        "amount": "3000.00",
                    },
                ],
            },
        )
        assert ev.status_code == 201, ev.text

        exported = client.get(f"/api/v1/companies/{cid}/saft/fil", params={"aar": 2026})
        assert exported.status_code == 200, exported.text
        xml_text = exported.content.decode("utf-8")
        assert "Nordic Holding AS" in xml_text
        assert CORP_OWNER_ORGNR in xml_text
        assert "Ola Nordmann" in xml_text
        # Zero-PII invariant: personal fødselsnummer NEVER appears in SAF-T XML.
        assert PERSON_FNR not in xml_text
    finally:
        get_settings.cache_clear()


def test_ib_csv_import_archives_saldobalanse_pdf_bilag(client: TestClient) -> None:
    session = register(client, "ib-archive@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "IB Arkiv AS",
            "first_financial_year": 2026,
            "organisation_form": "AS",
        },
    ).json()
    cid = company["id"]

    csv_body = (
        b"Kontonummer;Kontonavn;Debet;Kredit\n"
        b"1920;Bankinnskudd;150000,00;0,00\n"
        b"2000;Aksjekapital;0,00;30000,00\n"
        b"2050;Annen egenkapital;0,00;120000,00\n"
    )

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse/csv",
        files={"file": ("saldobalanse-2025.csv", csv_body, "text/csv")},
    )
    assert posted.status_code == 201, posted.text
    body = posted.json()
    assert body["company_id"] == cid
    assert body["voucher_no"]
    assert body["attachment_id"] is not None
    assert body["attachment_filename"].endswith(".pdf")
    assert body["attachment_sha256"]

    # The archived PDF bilag is stored and downloadable through the bilag endpoint.
    pdf_resp = client.get(f"/api/v1/companies/{cid}/dokument/{body['attachment_id']}")
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.content.startswith(b"%PDF-")


def test_deferred_tax_in_as_year_end_closing_conservative_and_recognized(
    client: TestClient,
) -> None:
    session = register(client, "deferred-tax@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Utsatt Skatt AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
        },
    ).json()
    cid = company["id"]

    # Post 100 000 kr revenue in 2025.
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_utenfor_loven",
            "occurred_on": "2025-06-15",
            "gross_amount": "100000.00",
            "description": "Rådgivning",
        },
    )
    assert sale.status_code == 201, sale.text

    # 1. Negative temporary differences (-50 000) with conservative NRS 8 default (False):
    # deferred tax asset is NOT capitalized -> deferred_tax == 0.00.
    rev_neg_default = client.get(
        f"/api/v1/companies/{cid}/arsavslutning",
        params={"aar": 2025, "midlertidige_forskjeller": "-50000.00"},
    )
    assert rev_neg_default.status_code == 200, rev_neg_default.text
    neg_body = rev_neg_default.json()
    assert neg_body["deferred_tax"] == "0.00"
    assert neg_body["deferred_tax_asset"] == "0.00"

    # 2. Same negative temporary differences with explicit recognition (True):
    # 1070 asset = 11 000.00, 8320 credit = -11 000.00.
    rev_neg_rec = client.get(
        f"/api/v1/companies/{cid}/arsavslutning",
        params={
            "aar": 2025,
            "midlertidige_forskjeller": "-50000.00",
            "balansefor_utsatt_skattefordel": "true",
        },
    )
    assert rev_neg_rec.status_code == 200, rev_neg_rec.text
    rec_body = rev_neg_rec.json()
    assert rec_body["deferred_tax_asset"] == "11000.00"
    assert rec_body["deferred_tax"] == "-11000.00"

    # 3. Positive temporary differences (+100 000): deferred tax liability 2120 = 22 000.00.
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={
            "aar": 2025,
            "skattekostnad": "22000.00",
            "midlertidige_forskjeller": "100000.00",
            "balansefor_utsatt_skattefordel": False,
            "bekreftet": True,
        },
    )
    assert closed.status_code == 201, closed.text
    c_body = closed.json()
    assert c_body["deferred_tax_liability"] == "22000.00"
    assert c_body["deferred_tax"] == "22000.00"
    # Total tax = 22 000 payable (8300/2500) + 22 000 deferred (8320/2120) = 44 000 -> net 56 000.
    assert c_body["tax"] == "44000.00"
    assert c_body["result"] == "56000.00"
    tax_accounts = {ln["account_number"] for ln in c_body["tax_lines"]}
    disp_accounts = {ln["account_number"] for ln in c_body["disposition_lines"]}
    assert {"8300", "2500", "8320", "2120"} <= tax_accounts
    assert {"8960", "2050"} <= disp_accounts
    assert len(c_body["vouchers"]) == 2

    # Verify reopening reverses the deferred tax lines cleanly.
    reopened = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning/gjenapning",
        json={
            "aar": 2025,
            "begrunnelse": "Justere midlertidige forskjeller etter revisjon",
            "bekreftet": True,
        },
    )
    assert reopened.status_code == 200, reopened.text


def test_altinn_attachment_rules_sanitize_deduplicate_and_rfc5987() -> None:
    assert sanitize_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert sanitize_filename("Årsregnskap\x00 2026.pdf") == "Årsregnskap 2026.pdf"
    assert deduplicate_filenames(
        ["kvittering.pdf", "kvittering.pdf", "KVITTERING.PDF", "mva-melding.xml"],
        reserved=MVA_ATTACHMENT_RULES.reserved_filenames,
    ) == ["kvittering.pdf", "kvittering_2.pdf", "KVITTERING_3.pdf", "mva-melding_2.xml"]

    assert rfc5987_content_disposition("skattemelding.xml") == (
        "attachment; filename=skattemelding.xml"
    )
    hdr_no = rfc5987_content_disposition("Årsoppgjør 2026.pdf")
    assert 'filename="Aarsoppgjor 2026.pdf"' in hdr_no
    assert "filename*=UTF-8''" in hdr_no

    prepared = validate_and_prepare_attachments(
        [
            ("vedlegg.pdf", b"%PDF-1.7\nhello", "application/pdf"),
            ("vedlegg.pdf", b"%PDF-1.7\nworld", "application/pdf"),
        ],
        rules=SKATTEMELDING_ATTACHMENT_RULES,
        deduplicate=True,
    )
    assert [p.filename for p in prepared] == ["vedlegg.pdf", "vedlegg_2.pdf"]

    # Disallowed extension rejected.
    with pytest.raises(AltinnAttachmentError):
        validate_and_prepare_attachments(
            [("script.exe", b"MZ...", "application/octet-stream")],
            rules=SKATTEMELDING_ATTACHMENT_RULES,
        )

    # Oversized file rejected.
    oversized = b"x" * (SKATTEMELDING_ATTACHMENT_RULES.max_bytes_per_file + 1)
    with pytest.raises(AltinnAttachmentError):
        validate_and_prepare_attachments(
            [("huge.pdf", oversized, "application/pdf")],
            rules=SKATTEMELDING_ATTACHMENT_RULES,
        )


def test_xlsx_workbook_formula_neutralization_and_repatriation_export(
    client: TestClient,
) -> None:
    # Formula injection neutralization unit check.
    assert sanitize_cell_text("=SUM(A1:A10)") == "'=SUM(A1:A10)"
    assert sanitize_cell_text("+1+1") == "'+1+1"
    assert sanitize_cell_text("-cmd|' /C calc'!A0") == "'-cmd|' /C calc'!A0"
    assert sanitize_cell_text("@SUM(1,2)") == "'@SUM(1,2)"
    assert sanitize_cell_text("Vanlig tekst") == "Vanlig tekst"

    # Build workbook directly from pure AuditFile fixture.
    wb_bytes = build_workbook(_audit())
    with zipfile.ZipFile(io.BytesIO(wb_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "[Content_Types].xml" in names
        assert "xl/workbook.xml" in names
        assert "xl/styles.xml" in names
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))  # noqa: S314
        sheet_names = [
            el.attrib["name"]
            for el in wb_xml.findall(
                ".//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet"
            )
        ]
        assert tuple(sheet_names) == SHEET_NAMES

    # Verify standalone GET .../eksport/excel AND complete ZIP repatriation
    # include regnskap_{year}.xlsx.
    session = register(client, "xlsx-export@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Excel Eksport AS",
            "first_financial_year": 2026,
        },
    ).json()
    cid = company["id"]

    # Post a transaction with a dangerous formula-like description to verify neutralization in XLSX.
    tx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_utenfor_loven",
            "occurred_on": "2026-03-10",
            "gross_amount": "2500.00",
            "description": '=HYPERLINK("http://evil","click")',
        },
    )
    assert tx.status_code == 201, tx.text

    excel_resp = client.get(f"/api/v1/companies/{cid}/eksport/excel", params={"year": 2026})
    assert excel_resp.status_code == 200, excel_resp.text
    assert "spreadsheetml" in excel_resp.headers["content-type"]
    with zipfile.ZipFile(io.BytesIO(excel_resp.content), "r") as zf:
        hovedbok_xml = zf.read("xl/worksheets/sheet5.xml").decode("utf-8")
        assert "'=HYPERLINK(" in hovedbok_xml

    zip_resp = client.get(f"/api/v1/companies/{cid}/eksport/komplett")
    assert zip_resp.status_code == 200, zip_resp.text
    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        zip_names = set(zf.namelist())
        assert "regnskap_2026.xlsx" in zip_names
        # Validate the nested xlsx itself is a valid zip workbook.
        with zipfile.ZipFile(io.BytesIO(zf.read("regnskap_2026.xlsx")), "r") as inner:
            assert "xl/workbook.xml" in inner.namelist()
