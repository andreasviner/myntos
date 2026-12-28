"""Tests for portable non-SAF-T Regnskapsdump export and separate Kronel/Myntos imports."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import (
    agent_header,
    insert_imported_document,
    insert_incoming_ehf,
    insert_incoming_mail,
    insert_mva_filing,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import (
    ORGNR,
    PDF_BYTES,
    THIS_YEAR,
    create_company,
    record,
    upload,
)
from tests.test_faktura_api import create_draft, issue

SIBLING_ORGNR = "910000047"

# Minimal valid 1x1 JPEG bytes
JPEG_BYTES = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c"
    b"\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
    b"\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b\x08\x00\x01"
    b"\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\t\xff\xc4\x00\x14\x10\x01\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00"
    b"\x08\x01\x01\x00\x00?\x00\xbf\x00\xff\xd9"
)

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_kronel_dump(
    *,
    orgnr: str,
    year: int,
    pdf_bytes: bytes = PDF_BYTES,
    png_bytes: bytes = PNG_BYTES,
) -> bytes:
    """Build a valid Kronel-sourced ``regnskap-dump`` v1.0 ZIP archive."""
    manifest: dict[str, Any] = {
        "format": "regnskap-dump",
        "format_version": "1.0",
        "source_program": "kronel",
        "source_program_name": "Kronel",
        "source_version": "0.1.0",
        "exported_at": f"{year}-04-01T12:00:00+00:00",
        "includes_saft": False,
        "company": {"name": "Kronel Test AS", "orgnr": orgnr, "org_form": "AS"},
        "fiscal_years": [year],
        "counts": {"vouchers": 2, "attachments": 2, "products": 1},
        "warnings": [],
        "files": [],
    }
    bilag_pdf_path = f"bilag/{year}/KJOP-1_01_kvittering.pdf"
    bilag_png_path = f"bilag/{year}/KJOP-1_02_bilde.png"
    extra_report_path = f"rapporter/{year}/saldobalanse_{year}.csv"

    members: dict[str, bytes] = {
        "README.txt": b"Kronel regnskapsdump\n",
        "data/selskap.json": json.dumps(
            {"name": "Kronel Test AS", "orgnr": orgnr, "org_form": "AS", "mva_registered": True}
        ).encode("utf-8"),
        "data/kontoplan.json": json.dumps(
            [
                {
                    "number": "1920",
                    "name": "Bankinnskudd",
                    "account_type": "asset",
                    "is_bank_account": True,
                },
                {"number": "2000", "name": "Aksjekapital", "account_type": "equity"},
                {"number": "2710", "name": "Inngående mva høy sats", "account_type": "liability"},
                {"number": "6800", "name": "Kontorrekvisita", "account_type": "expense"},
            ]
        ).encode("utf-8"),
        "data/dimensjoner.json": json.dumps([]).encode("utf-8"),
        "data/parter.json": json.dumps(
            [
                {
                    "party_key": "supplier-1",
                    "party_type": "supplier",
                    "party_number": "20001",
                    "name": "Kronel Leverandør AS",
                    "orgnr": SIBLING_ORGNR,
                    "address": "Storgata 10",
                    "postal_code": "0155",
                    "city": "Oslo",
                    "country": "NO",
                }
            ]
        ).encode("utf-8"),
        "data/produkter.json": json.dumps(
            [
                {
                    "code": "KRN-100",
                    "name": "Kronel Rådgivning",
                    "unit": "time",
                    "unit_price": "1500.00",
                    "sales_account": "3000",
                    "vat_code": "3",
                    "is_active": True,
                }
            ]
        ).encode("utf-8"),
        "data/bilag.json": json.dumps(
            [
                {
                    "voucher_key": f"{year}-1",
                    "voucher_number": "1",
                    "fiscal_year": year,
                    "journal_code": "IB",
                    "voucher_date": f"{year}-01-01",
                    "posting_date": f"{year}-01-01",
                    "description": f"Inngående balanse {year}",
                    "lines": [
                        {"account_number": "1920", "debit": "30000.00", "credit": "0.00"},
                        {"account_number": "2000", "debit": "0.00", "credit": "30000.00"},
                    ],
                    "attachments": [],
                },
                {
                    "voucher_key": f"{year}-2",
                    "voucher_number": "2",
                    "fiscal_year": year,
                    "journal_code": "KJOP",
                    "voucher_date": f"{year}-02-15",
                    "posting_date": f"{year}-02-15",
                    "description": "Kontorrekvisita fra Kronel",
                    "lines": [
                        {
                            "account_number": "6800",
                            "debit": "1000.00",
                            "credit": "0.00",
                            "vat_code": "1",
                            "vat_rate": "25",
                            "vat_basis": "1000.00",
                            "vat_amount": "250.00",
                            "vat_debit": "250.00",
                            "vat_credit": "0.00",
                            "party_key": "supplier-1",
                        },
                        {
                            "account_number": "2710",
                            "debit": "250.00",
                            "credit": "0.00",
                            "is_vat_line": True,
                        },
                        {
                            "account_number": "1920",
                            "debit": "0.00",
                            "credit": "1250.00",
                        },
                    ],
                    "attachments": [
                        {
                            "archive_path": bilag_pdf_path,
                            "filename": "kvittering.pdf",
                            "content_type": "application/pdf",
                            "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
                        },
                        {
                            "archive_path": bilag_png_path,
                            "filename": "bilde.png",
                            "content_type": "image/png",
                            "sha256": hashlib.sha256(png_bytes).hexdigest(),
                        },
                    ],
                },
            ]
        ).encode("utf-8"),
        bilag_pdf_path: pdf_bytes,
        bilag_png_path: png_bytes,
        extra_report_path: "Konto;Navn;Saldo\n1920;Bank;28750,00\n".encode("utf-8-sig"),
    }
    manifest["files"] = {
        p: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        for p, raw in sorted(members.items())
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
        for path, raw in members.items():
            zf.writestr(path, raw)
    return buf.getvalue()


def _create_populated_company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str,
    name: str,
    pdf_bytes: bytes,
    jpg_bytes: bytes,
) -> int:
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    cid = int(company["id"])

    # Add bank account required by § 5-1 for issuing sales invoices
    bank_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    assert bank_acc.status_code == 201, bank_acc.text

    # Add a customer with an optional email so data/parter.json export coverage includes email.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": f"Kunde {name}",
            "email": "faktura@dumpkunde.no",
        },
    )
    assert party.status_code == 201, party.text

    # Create a product
    prod = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": f"Produkt {name}",
            "product_number": "PROD-01",
            "unit": "stk",
            "unit_price": "990.00",
            "sales_account_number": "3000",
            "tax_code": "3",
        },
    )
    assert prod.status_code == 201, prod.text

    # Voucher with BOTH a PDF and a JPEG receipt image attached
    v = record(
        client,
        cid,
        type_code="varekjop",
        gross_amount="1250.00",
        description=f"Varekjøp for {name}",
    )
    assert v.status_code == 201, v.text
    vid = int(v.json()["id"])
    r1 = upload(client, cid, vid, pdf_bytes, "kvittering.pdf")
    assert r1.status_code == 201, r1.text
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{vid}/dokument",
        files={"file": ("kvittering-bilde.jpg", jpg_bytes, "image/jpeg")},
    )
    assert r2.status_code == 201, r2.text

    # Issued sales invoice (PDF + EHF XML)
    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text

    # Extra archive artifacts
    insert_mva_filing(client, cid, year=THIS_YEAR, index=1, status="mottatt")
    insert_imported_document(client, cid, content=f"%PDF-1.7 imp {name}".encode())
    insert_incoming_ehf(client, cid)
    insert_incoming_mail(
        client, cid, content=f"%PDF-1.7 mail {name}".encode(), filename="epost.pdf"
    )
    return cid


def test_myntos_dump_export_contents_sha256_isolation_and_agent_key_access(
    client: TestClient,
) -> None:
    user = register(client, "dump-owner@example.com")
    org_id = int(user["memberships"][0]["organization_id"])

    pdf_a = PDF_BYTES + b"%company-a-unique-pdf"
    jpg_a = JPEG_BYTES + b"company-a-jpg-marker"
    pdf_b = PDF_BYTES + b"%sibling-company-secret-pdf"
    jpg_b = JPEG_BYTES + b"sibling-secret-jpg"

    cid_a = _create_populated_company(
        client, org_id, orgnr=ORGNR, name="Selskap A AS", pdf_bytes=pdf_a, jpg_bytes=jpg_a
    )
    cid_b = _create_populated_company(
        client, org_id, orgnr=SIBLING_ORGNR, name="Selskap B AS", pdf_bytes=pdf_b, jpg_bytes=jpg_b
    )

    resp = client.get(f"/api/v1/companies/{cid_a}/eksport/dump")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"
    assert f"myntos-dump-{ORGNR}-" in resp.headers["content-disposition"]

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["format"] == "regnskap-dump"
        assert manifest["format_version"] == "1.0"
        assert manifest["source_program"] == "myntos"
        assert manifest["source_program_name"] == "Myntos"
        assert manifest["includes_saft"] is False

        # Strictly non-SAF-T
        assert not any(n.startswith("saft/") or "saf-t" in n.lower() for n in names)

        for required in (
            "manifest.json",
            "README.txt",
            "data/selskap.json",
            "data/kontoplan.json",
            "data/parter.json",
            "data/produkter.json",
            "data/bilag.json",
            "data/fakturaer.json",
            "rapporter/kontoplan.csv",
            "rapporter/produkter.csv",
            f"rapporter/{THIS_YEAR}/saldobalanse_{THIS_YEAR}.csv",
            f"rapporter/{THIS_YEAR}/hovedbok_{THIS_YEAR}.csv",
        ):
            assert required in names, f"Missing {required}"

        parter = json.loads(zf.read("data/parter.json").decode("utf-8"))
        assert any(p.get("email") == "faktura@dumpkunde.no" for p in parter)

        bilag_files = [n for n in names if n.startswith(f"bilag/{THIS_YEAR}/")]
        bilag_payloads = {zf.read(n) for n in bilag_files}
        assert pdf_a in bilag_payloads
        assert jpg_a in bilag_payloads

        inv_pdfs = [
            n for n in names if n.startswith(f"fakturaer/{THIS_YEAR}/") and n.endswith(".pdf")
        ]
        assert len(inv_pdfs) >= 1
        assert zf.read(inv_pdfs[0]).startswith(b"%PDF-")

        # Verify every manifest SHA-256 checksum
        assert len(manifest["files"]) > 10
        for path, meta in manifest["files"].items():
            payload = zf.read(path)
            assert hashlib.sha256(payload).hexdigest() == meta["sha256"]
            assert len(payload) == meta["bytes"]

        # Strict sibling isolation: zero bytes from company B anywhere in company A's dump
        for member in names:
            raw = zf.read(member)
            assert b"Selskap B AS" not in raw
            assert b"sibling-company-secret-pdf" not in raw
            assert b"sibling-secret-jpg" not in raw

    # Single-year filter works
    yr_resp = client.get(f"/api/v1/companies/{cid_a}/eksport/dump?aar={THIS_YEAR}")
    assert yr_resp.status_code == 200
    assert f"myntos-dump-{ORGNR}-{THIS_YEAR}-" in yr_resp.headers["content-disposition"]

    # Agent keys are refused on full company ZIP dump (human-only in browser),
    # whether targeting their own company or another company.
    headers = agent_header(client, cid_a, scopes=("read",))
    key_refused = client.get(f"/api/v1/companies/{cid_a}/eksport/dump", headers=headers)
    assert key_refused.status_code == 403
    assert key_refused.json()["code"] == "not_for_agent_keys"
    key_denied = client.get(f"/api/v1/companies/{cid_b}/eksport/dump", headers=headers)
    assert key_denied.status_code == 403
    assert key_denied.json()["code"] == "not_for_agent_keys"

    # Another user without access gets 404
    register(client, "stranger-dump@example.com")
    stranger = client.get(f"/api/v1/companies/{cid_a}/eksport/dump")
    assert stranger.status_code == 404


def test_detect_and_formats_catalogue_separate_kronel_and_myntos_dumps(client: TestClient) -> None:
    user = register(client, "detect-dump@example.com")
    org_id = int(user["memberships"][0]["organization_id"])
    cid = _create_populated_company(
        client, org_id, orgnr=ORGNR, name="Detect AS", pdf_bytes=PDF_BYTES, jpg_bytes=JPEG_BYTES
    )

    myntos_dump = client.get(f"/api/v1/companies/{cid}/eksport/dump").content
    kronel_dump = _make_kronel_dump(orgnr=ORGNR, year=THIS_YEAR)

    cat = client.get(f"/api/v1/companies/{cid}/import/formater")
    assert cat.status_code == 200
    cat_body = cat.json()
    slugs = {p["slug"] for p in cat_body["programs"]}
    fmt_codes = {f["code"] for f in cat_body["formats"]}
    assert {"kronel", "myntos-dump"} <= slugs
    assert {"kronel_dump", "myntos_dump"} <= fmt_codes

    det = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[
            ("files", (f"kronel-dump-{ORGNR}.zip", kronel_dump, "application/zip")),
            ("files", (f"myntos-dump-{ORGNR}.zip", myntos_dump, "application/zip")),
        ],
    )
    assert det.status_code == 200, det.text
    by_name = {f["filename"]: f for f in det.json()["files"]}
    k = by_name[f"kronel-dump-{ORGNR}.zip"]
    m = by_name[f"myntos-dump-{ORGNR}.zip"]
    assert k["export_type"] == "kronel_dump"
    assert k["ledger_format"] == "kronel_dump"
    assert k["program_slug"] == "kronel"
    assert k["target_route"] == "ledger_import"
    assert m["export_type"] == "myntos_dump"
    assert m["ledger_format"] == "myntos_dump"
    assert m["program_slug"] == "myntos-dump"
    assert m["target_route"] == "ledger_import"


def test_myntos_dump_full_roundtrip_and_format_mismatch_refusal(client: TestClient) -> None:
    user = register(client, "roundtrip-src@example.com")
    org_id = int(user["memberships"][0]["organization_id"])
    pdf_bytes = PDF_BYTES + b"%unique-roundtrip-pdf"
    jpg_bytes = JPEG_BYTES + b"unique-roundtrip-jpg"
    src_cid = _create_populated_company(
        client, org_id, orgnr=ORGNR, name="Kilde AS", pdf_bytes=pdf_bytes, jpg_bytes=jpg_bytes
    )
    dump_zip = client.get(f"/api/v1/companies/{src_cid}/eksport/dump").content

    # Fresh target Myntos company with same orgnr in another account
    dst_user = register(client, "roundtrip-dst@example.com")
    dst_company = create_company(
        client, int(dst_user["memberships"][0]["organization_id"]), orgnr=ORGNR, name="Kilde AS"
    )
    dst_cid = int(dst_company["id"])

    # Uploading a Myntos dump with explicit format="kronel_dump" MUST fail
    wrong = write(
        client,
        "POST",
        f"/api/v1/companies/{dst_cid}/saft/innlesing",
        files=[("files", (f"myntos-dump-{ORGNR}.zip", dump_zip, "application/zip"))],
        data={"format": "kronel_dump", "program": "kronel"},
    )
    assert wrong.status_code == 422
    assert "Automatisk gjenkjenning" in wrong.text
    assert "Myntos regnskapsdump" in wrong.text

    # Uploading with format="auto" (and even a generic filename, no program hint) auto-detects
    # Myntos dump and previews bilag attachments + products identically to other programs.
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{dst_cid}/saft/innlesing",
        files=[("files", ("sikkerhetskopi.zip", dump_zip, "application/zip"))],
        data={"format": "auto"},
    )
    assert up.status_code == 202, up.text
    job_id = int(up.json()["id"])

    reviewed = client.get(f"/api/v1/companies/{dst_cid}/saft/innlesing/{job_id}").json()
    assert reviewed["status"] == "ready", reviewed
    assert reviewed["review"]["postable"] is True
    assert reviewed["review"]["vouchers"] >= 2
    assert len(reviewed["review"]["archives"]) == 1
    arch = reviewed["review"]["archives"][0]
    assert arch["dump_source"] == "myntos"
    assert arch["voucher_attachments"] >= 2
    assert arch["products_count"] == 1

    # Post the import
    posted_resp = write(
        client, "POST", f"/api/v1/companies/{dst_cid}/saft/innlesing/{job_id}/foring"
    )
    assert posted_resp.status_code == 202, posted_resp.text
    done = client.get(f"/api/v1/companies/{dst_cid}/saft/innlesing/{job_id}").json()
    assert done["status"] == "posted", done
    res_arch = done["result"]["archives"][0]
    assert res_arch["attached"] >= 2
    assert res_arch["products_added"] == 1

    # Verify products were restored
    prods = client.get(f"/api/v1/companies/{dst_cid}/produkter").json()
    assert any(p["product_number"] == "PROD-01" for p in prods)

    # Verify the actual PDF & JPEG bytes are bound directly onto the imported voucher!
    journal = client.get(f"/api/v1/companies/{dst_cid}/bilag?aar={THIS_YEAR}&journal=IMPORT").json()
    all_doc_bytes: set[bytes] = set()
    for tx in journal["vouchers"]:
        for doc in tx["documents"]:
            dl = client.get(f"/api/v1/companies/{dst_cid}/dokument/{doc['id']}")
            assert dl.status_code == 200
            all_doc_bytes.add(dl.content)
    assert pdf_bytes in all_doc_bytes
    assert jpg_bytes in all_doc_bytes

    # Verify remaining non-bilag files (invoices, reports, etc.) were kept in imported_document
    kept_docs = client.get(f"/api/v1/companies/{dst_cid}/saft/dokumenter").json()
    assert kept_docs["total_count"] > 0


def test_kronel_dump_import_into_myntos_and_wrong_format_refusal(client: TestClient) -> None:
    user = register(client, "kronel-to-myntos@example.com")
    company = create_company(
        client, int(user["memberships"][0]["organization_id"]), orgnr=ORGNR, name="Kronel Test AS"
    )
    cid = int(company["id"])

    kronel_zip = _make_kronel_dump(orgnr=ORGNR, year=THIS_YEAR)

    # Refused when sent with explicit format="myntos_dump"
    wrong = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", (f"kronel-dump-{ORGNR}.zip", kronel_zip, "application/zip"))],
        data={"format": "myntos_dump", "program": "myntos-dump"},
    )
    assert wrong.status_code == 422
    assert "Automatisk gjenkjenning" in wrong.text
    assert "Kronel regnskapsdump" in wrong.text

    # Auto-detected with format="auto" and no program hint (even with a generic filename)
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("eksport-arkiv.zip", kronel_zip, "application/zip"))],
        data={"format": "auto"},
    )
    assert up.status_code == 202, up.text
    job_id = int(up.json()["id"])

    reviewed = client.get(f"/api/v1/companies/{cid}/saft/innlesing/{job_id}").json()
    assert reviewed["status"] == "ready", reviewed
    assert reviewed["review"]["postable"] is True
    assert reviewed["review"]["vouchers"] == 1
    assert reviewed["review"]["opening"]["action"] == "post"
    assert reviewed["review"]["archives"][0]["dump_source"] == "kronel"
    assert reviewed["review"]["archives"][0]["voucher_attachments"] == 2
    assert reviewed["review"]["archives"][0]["products_count"] == 1

    posted_resp = write(client, "POST", f"/api/v1/companies/{cid}/saft/innlesing/{job_id}/foring")
    assert posted_resp.status_code == 202, posted_resp.text
    done = client.get(f"/api/v1/companies/{cid}/saft/innlesing/{job_id}").json()
    assert done["status"] == "posted", done
    assert done["result"]["archives"][0]["attached"] == 2
    assert done["result"]["archives"][0]["products_added"] == 1

    # Verify both PDF and PNG bytes are attached straight onto the imported voucher
    journal = client.get(f"/api/v1/companies/{cid}/bilag?aar={THIS_YEAR}&journal=IMPORT").json()
    assert len(journal["vouchers"]) == 1
    docs = journal["vouchers"][0]["documents"]
    assert len(docs) == 2
    payloads = {client.get(f"/api/v1/companies/{cid}/dokument/{d['id']}").content for d in docs}
    assert payloads == {PDF_BYTES, PNG_BYTES}

    # Verify product from Kronel was created
    prods = client.get(f"/api/v1/companies/{cid}/produkter").json()
    assert any(p["product_number"] == "KRN-100" and p["name"] == "Kronel Rådgivning" for p in prods)

    # Verify reader role can download dump but cannot upload
    join_company(client, cid, email="reader-dump@example.com", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/eksport/dump").status_code == 200
