"""Comprehensive tests for Batch 2D (skatt_ekstra): customs 81-85, proportional VAT,
MVA compensation, EU OSS/VOEC, per-næring/kommune fixed assets, AS liquidation wizard,
standalone SAF-T year-end, fishing settlements (11.11%), farming quantities, and migration tools.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.domain.skatt_ekstra import models as skatt_ekstra_models  # noqa: F401
from myntos.domain.skatt_ekstra.models import (
    CustomsDeclaration,
    FixedAssetScopeTag,
    LineQuantity,
    LiquidationCase,
)
from tests.conftest import TEST_ORIGIN, join_company, register, write
from tests.test_faktura_api import make_company

# Minimal valid PDF 1.4 and PNG headers for magic-byte sniffing in bilag ZIP tests.
SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def ext_client(client: TestClient) -> Iterator[TestClient]:
    """Return the standard test client (skatt_ekstra router is wired in router.py)."""
    yield client


def _setup_company(
    client: TestClient,
    *,
    email: str = "utvidet@example.no",
    orgnr: str = "987654325",
    vat_registered: bool = True,
    organisation_form: str = "AS",
) -> dict[str, Any]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    return make_company(
        client,
        org_id,
        orgnr=orgnr,
        vat_registered=vat_registered,
        organisation_form=organisation_form,
        in_foretaksregisteret=(organisation_form == "AS"),
    )


def _upload(
    client: TestClient,
    path: str,
    *,
    filename: str,
    content: bytes,
    content_type: str = "application/octet-stream",
) -> object:
    return client.post(
        path,
        headers={"Origin": TEST_ORIGIN},
        files={"file": (filename, content, content_type)},
    )


# --- 1. Schema & PostgreSQL 63-byte identifier checks ---------------------------


def test_skatt_ekstra_schema_identifiers_within_pg_limit() -> None:
    tables: list[sa.Table] = [
        CustomsDeclaration.__table__,  # type: ignore[list-item]
        LiquidationCase.__table__,  # type: ignore[list-item]
        LineQuantity.__table__,  # type: ignore[list-item]
        FixedAssetScopeTag.__table__,  # type: ignore[list-item]
    ]
    for table in tables:
        assert len(table.name.encode("utf-8")) <= 63
        for constraint in table.constraints:
            if isinstance(constraint.name, str):
                assert len(constraint.name.encode("utf-8")) <= 63, (
                    f"{table.name} constraint {constraint.name!r} exceeds 63 bytes"
                )
        for idx in table.indexes:
            if isinstance(idx.name, str):
                assert len(idx.name.encode("utf-8")) <= 63, (
                    f"{table.name} index {idx.name!r} exceeds 63 bytes"
                )
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                assert fk.parent.nullable is True
                assert fk.ondelete == "SET NULL"


# --- 2. Customs declarations (81-85) & MVA-melding integration ------------------


def test_customs_declaration_manual_import_booking_and_mva_melding(
    ext_client: TestClient,
) -> None:
    company = _setup_company(ext_client, email="toll@example.no")
    cid = company["id"]

    # Register code 81 (25% deductible) with freight/duty.
    r1 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TOL-2026-001",
            "declaration_date": "2026-01-15",
            "supplier_name": "Hamburg Parts GmbH",
            "currency": "EUR",
            "customs_value_nok": "10000.00",
            "mva_code": "81",
            "freight_duty_nok": "450.00",
        },
    )
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["company_id"] == cid
    assert d1["vat_amount_nok"] == "2500.00"
    assert d1["status"] == "registrert"

    # Duplicate declaration number -> 409.
    dup = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TOL-2026-001",
            "declaration_date": "2026-01-16",
            "supplier_name": "Duplicate GmbH",
            "currency": "EUR",
            "customs_value_nok": "500.00",
            "mva_code": "81",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "duplicate_customs_declaration"

    # Register code 82 (25% non-deductible) and code 85 (0% books).
    r2 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TOL-2026-002",
            "declaration_date": "2026-01-20",
            "supplier_name": "Representasjon Import AB",
            "currency": "SEK",
            "customs_value_nok": "4000.00",
            "mva_code": "82",
        },
    )
    assert r2.status_code == 201, r2.text
    d2 = r2.json()
    assert d2["vat_amount_nok"] == "1000.00"

    r3 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TOL-2026-003",
            "declaration_date": "2026-01-25",
            "supplier_name": "Academic Books UK",
            "currency": "GBP",
            "customs_value_nok": "2000.00",
            "mva_code": "85",
        },
    )
    assert r3.status_code == 201, r3.text
    d3 = r3.json()
    assert d3["vat_amount_nok"] == "0.00"

    # Book all three declarations.
    for decl_id in (d1["id"], d2["id"], d3["id"]):
        booked = write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor",
            json={"cost_account_number": "4000", "contra_account_number": "2400"},
        )
        assert booked.status_code == 200, booked.text
        body = booked.json()
        assert body["declaration"]["status"] == "bokfort"
        assert body["voucher_id"] > 0

    # Double-booking must fail with 409.
    rebook = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{d1['id']}/bokfor",
        json={},
    )
    assert rebook.status_code == 409
    assert rebook.json()["code"] == "customs_declaration_state"

    # Verify MVA-melding termin 1 picks up 81 (output+deduction), 82 (output only), 85 (0 VAT)!
    melding = ext_client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1")
    assert melding.status_code == 200, melding.text
    lines = melding.json()["lines"]
    by_code: dict[str, list[dict[str, Any]]] = {}
    for ln in lines:
        by_code.setdefault(ln["mva_kode"], []).append(ln)

    # Code 81: output (+2500) + input (-2500)
    assert len(by_code["81"]) == 2
    assert {Decimal(ln["merverdiavgift"]) for ln in by_code["81"]} == {
        Decimal("2500.00"),
        Decimal("-2500.00"),
    }
    # Code 82: output (+1000) ONLY (no deduction)
    assert len(by_code["82"]) == 1
    assert Decimal(by_code["82"][0]["merverdiavgift"]) == Decimal("1000.00")
    # Code 85: reported basis 2000, VAT 0
    assert len(by_code["85"]) == 1
    assert Decimal(by_code["85"][0]["grunnlag"]) == Decimal("2000.00")
    assert Decimal(by_code["85"][0]["merverdiavgift"]) == Decimal("0.00")
    # Net assessed VAT = +2500 - 2500 + 1000 + 0 = 1000
    assert Decimal(melding.json()["fastsatt_merverdiavgift"]) == Decimal("1000.00")


def test_customs_xml_csv_import_and_period_lock(ext_client: TestClient) -> None:
    company = _setup_company(ext_client, email="toll-imp@example.no")
    cid = company["id"]

    # Reject XXE DOCTYPE XML
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "bad">]><Deklarasjoner/>'
    bad_xml = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("xxe.xml", xxe, "application/xml")},
    )
    assert bad_xml.status_code == 422

    # Valid Tolletaten XML dry_run then real import
    xml_data = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<Deklarasjonsoversikt>"
        b"<Deklarasjon>"
        b"<Deklarasjonsnummer>XML-2026-100</Deklarasjonsnummer>"
        b"<Deklarasjonsdato>2026-02-10</Deklarasjonsdato>"
        b"<Avsender>Nordic Food DK</Avsender>"
        b"<Valuta>DKK</Valuta>"
        b"<Tollverdi>8000,00</Tollverdi>"
        b"<MvaKode>83</MvaKode>"
        b"<FraktOgToll>200,00</FraktOgToll>"
        b"</Deklarasjon>"
        b"</Deklarasjonsoversikt>"
    )

    preview = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer?dry_run=true",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("tolletaten.xml", xml_data, "application/xml")},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["source_format"] == "xml"
    assert preview.json()["imported_count"] == 0
    assert preview.json()["rows"][0]["vat_amount_nok"] == "1200.00"

    imported = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("tolletaten.xml", xml_data, "application/xml")},
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["imported_count"] == 1
    decl_id = imported.json()["rows"][0]["declaration_id"]

    # CSV import encoded in Windows-1252 with semicolon delimiter
    csv_bytes = (
        "Deklarasjonsnummer;Dato;Leverandør;Valuta;Tollverdi;Mva-kode\n"
        "CSV-2026-200;12.02.2026;Sørensen Maskin ApS;DKK;5 000,00;81\n"
        "XML-2026-100;10.02.2026;Duplikat;DKK;1000,00;81\n"
    ).encode("cp1252")
    csv_resp = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("toll.csv", csv_bytes, "text/csv")},
    )
    assert csv_resp.status_code == 200, csv_resp.text
    assert csv_resp.json()["source_format"] == "csv"
    assert csv_resp.json()["imported_count"] == 1
    assert csv_resp.json()["skipped_count"] == 1

    # Lock February 2026 -> booking XML-2026-100 must fail with 409 period_locked!
    lock_resp = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 2, "notat": "Stengt etter kontroll"},
    )
    assert lock_resp.status_code in (200, 201), lock_resp.text

    locked_book = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor",
        json={},
    )
    assert locked_book.status_code == 409
    assert locked_book.json()["code"] == "period_locked"


# --- 3. Proportional input VAT (#23b), MVA kompensasjon & OSS/VOEC (#83) --------


def test_proportional_vat_kompensasjon_and_oss_voec(ext_client: TestClient) -> None:
    company = _setup_company(ext_client, email="mva-ekstra@example.no")
    cid = company["id"]

    # Preview 60% deductible share on 1250.00 kr gross (25% VAT)
    prev = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/forhandsvis",
        json={
            "occurred_on": "2026-01-18",
            "gross_amount": "1250.00",
            "vat_rate_percent": "25",
            "deductible_percent": "60.00",
            "cost_account_number": "6300",
            "contra_account_number": "1920",
            "description": "Husleie delt kontor",
        },
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["input_tax_code"] == "1"
    assert p["deductible_net"] == "600.00"
    assert p["deductible_vat"] == "150.00"
    assert p["non_deductible_gross"] == "500.00"
    assert p["non_deductible_vat"] == "100.00"
    total_dr = sum(Decimal(ln["debit"]) for ln in p["lines"])
    total_cr = sum(Decimal(ln["credit"]) for ln in p["lines"])
    assert total_dr == total_cr == Decimal("1250.00")

    # Book proportional VAT voucher
    booked = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": "2026-01-18",
            "gross_amount": "1250.00",
            "vat_rate_percent": "25",
            "deductible_percent": "60.00",
            "cost_account_number": "6300",
            "contra_account_number": "1920",
            "description": "Husleie delt kontor",
        },
    )
    assert booked.status_code == 201, booked.text
    assert booked.json()["voucher_id"] > 0

    # Verify odd-øre proportional split still balances cleanly (1000 kr, 15%, 33.33%)
    odd = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": "2026-01-20",
            "gross_amount": "1000.00",
            "vat_rate_percent": "15",
            "deductible_percent": "33.33",
            "cost_account_number": "4000",
            "contra_account_number": "1920",
            "description": "Felles matinnkjøp",
        },
    )
    assert odd.status_code == 201, odd.text

    # Check MVA kompensasjon (JSON + XML)
    komp = ext_client.get(f"/api/v1/companies/{cid}/utvidet/mva/kompensasjon?year=2026&period=1")
    assert komp.status_code == 200, komp.text
    kdata = komp.json()
    assert kdata["company_id"] == cid
    assert Decimal(kdata["total_eligible_vat_nok"]) > Decimal("150.00")
    assert "<meldingskategori>kompensasjon</meldingskategori>" in kdata["xml"]
    assert "<spesifikasjon>kompensasjonsrett</spesifikasjon>" in kdata["xml"]

    komp_xml = ext_client.get(
        f"/api/v1/companies/{cid}/utvidet/mva/kompensasjon?year=2026&period=1&format=xml"
    )
    assert komp_xml.status_code == 200
    assert "application/xml" in komp_xml.headers["content-type"]
    assert b"kompensasjon" in komp_xml.content

    # Import a Swedish consumer party via parter-csv so Party.country='SE' snapshots onto invoice
    se_csv = (
        b"type;navn;adresse;postnr;poststed;land\n"
        b"kunde;Sven Konsument;Storgatan 1;11122;Stockholm;SE\n"
    )
    se_party_resp = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/parter-csv?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("se-kunde.csv", se_csv, "text/csv")},
    )
    assert se_party_resp.status_code == 200, se_party_resp.text
    se_party_id = se_party_resp.json()["rows"][0]["created_id"]

    # Issue B2C invoices (NO VOEC, SE EU_OSS) + B2B invoice (excluded from OSS/VOEC)
    for buyer_name, party_id, is_biz, tax_code, price in (
        ("Ola Privat", None, False, "3", "1000.00"),
        ("Sven Konsument", se_party_id, False, "52", "2000.00"),
        ("Bedrift AS", se_party_id, True, "52", "9000.00"),
    ):
        draft_body: dict[str, object] = {
            "buyer_name": buyer_name,
            "buyer_address_line": "Gate 1",
            "buyer_postal_code": "0150",
            "buyer_city": "By",
            "buyer_is_business": is_biz,
            "issue_date": "2026-02-15",
            "delivery_date": "2026-02-15",
            "delivery_place": "Oslo",
            "due_date": "2026-03-01",
            "lines": [
                {
                    "description": "Digital tjeneste",
                    "quantity": "1",
                    "unit_price": price,
                    "tax_code": tax_code,
                }
            ],
        }
        if party_id is not None:
            draft_body["party_id"] = party_id
        draft = write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json=draft_body,
        )
        assert draft.status_code == 201, draft.text
        doc_id = draft.json()["id"]
        issued = write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted",
            json={"issue_date": "2026-02-15", "due_date": "2026-03-01"},
        )
        assert issued.status_code == 201, issued.text

    oss = ext_client.get(f"/api/v1/companies/{cid}/utvidet/mva/oss-voec?year=2026")
    assert oss.status_code == 200, oss.text
    odata = oss.json()
    assert odata["total_voec_net_nok"] == "1000.00"
    assert odata["total_voec_vat_nok"] == "250.00"
    assert odata["total_eu_oss_net_nok"] == "2000.00"
    # B2B invoice (9000) excluded!
    assert len(odata["rows"]) == 2

    oss_csv = ext_client.get(f"/api/v1/companies/{cid}/utvidet/mva/oss-voec?year=2026&format=csv")
    assert oss_csv.status_code == 200
    assert "text/csv" in oss_csv.headers["content-type"]
    assert "EU_OSS;SE;" in oss_csv.text
    assert "VOEC;NO;" in oss_csv.text


# --- 4. Per-næring / per-kommune fixed asset grouping (#83) ---------------------


def test_fixed_asset_scope_tags_and_summary(ext_client: TestClient) -> None:
    company = _setup_company(ext_client, email="anlegg-scope@example.no")
    cid = company["id"]

    # Create two fixed assets on seeded account 1250
    a1 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Traktor",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": "2026-01-10",
            "cost": "400000.00",
        },
    )
    assert a1.status_code == 201, a1.text
    asset1_id = a1.json()["id"]

    a2 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Serverrack",
            "saldogruppe": "a",
            "account_number": "1250",
            "acquired_on": "2026-02-01",
            "cost": "100000.00",
        },
    )
    assert a2.status_code == 201, a2.text
    asset2_id = a2.json()["id"]

    # Invalid kommune_number -> 422
    bad_k = write(
        ext_client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/anlegg-gruppering/{asset1_id}",
        json={"kommune_number": "12"},
    )
    assert bad_k.status_code == 422

    # Tag asset 1 with Jordbruk / Voss (4621) and asset 2 with IT / Oslo (0301)
    t1 = write(
        ext_client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/anlegg-gruppering/{asset1_id}",
        json={
            "naering_code": "01.410",
            "naering_name": "Melkeproduksjon",
            "kommune_number": "4621",
            "kommune_name": "Voss",
        },
    )
    assert t1.status_code == 200, t1.text
    assert t1.json()["kommune_number"] == "4621"

    t2 = write(
        ext_client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/anlegg-gruppering/{asset2_id}",
        json={
            "naering_code": "62.010",
            "naering_name": "Programmeringstjenester",
            "kommune_number": "0301",
            "kommune_name": "Oslo",
        },
    )
    assert t2.status_code == 200, t2.text

    fetched = ext_client.get(f"/api/v1/companies/{cid}/utvidet/anlegg-gruppering/{asset1_id}")
    assert fetched.status_code == 200
    assert fetched.json()["naering_name"] == "Melkeproduksjon"

    summary = ext_client.get(
        f"/api/v1/companies/{cid}/utvidet/anlegg-gruppering/sammendrag?year=2026"
    )
    assert summary.status_code == 200, summary.text
    sdata = summary.json()
    assert sdata["total_assets"] == 2
    assert sdata["tagged_assets"] == 2
    assert len(sdata["buckets"]) == 2
    by_kommune = {b["kommune_number"]: b for b in sdata["buckets"]}
    assert by_kommune["4621"]["total_cost"] == "400000.00"
    assert by_kommune["0301"]["total_cost"] == "100000.00"


# --- 5. Guided AS Liquidation Wizard (#53) & Standalone Year-End (#50) ----------


def test_liquidation_wizard_protocols_and_standalone_yearend(ext_client: TestClient) -> None:
    company = _setup_company(ext_client, email="avvikling@example.no", organisation_form="AS")
    cid = company["id"]

    # Initially no case saved yet
    initial = ext_client.get(f"/api/v1/companies/{cid}/utvidet/avvikling")
    assert initial.status_code == 200, initial.text
    assert initial.json()["exists"] is False
    assert initial.json()["total_steps"] == 8

    # Reject notice before dissolution date
    bad_dates = write(
        ext_client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/avvikling",
        json={
            "dissolution_decision_date": "2026-03-10",
            "brreg_notice_filed_date": "2026-03-01",
        },
    )
    assert bad_dates.status_code == 422

    # Save valid case -> auto 6-week creditor deadline (2026-03-05 + 42 days = 2026-04-16)
    saved = write(
        ext_client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/avvikling",
        json={
            "dissolution_decision_date": "2026-03-01",
            "brreg_notice_filed_date": "2026-03-05",
            "board_resolution_done": True,
            "gm_resolution_done": True,
            "notes": "Avvikling etter planlagt opphør av virksomhet.",
        },
    )
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert data["exists"] is True
    assert data["creditor_deadline_date"] == "2026-04-16"
    assert data["board_resolution_done"] is True
    assert data["gm_resolution_done"] is True

    # Reject deletion before creditor deadline
    early_del = write(
        ext_client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/avvikling",
        json={
            "dissolution_decision_date": "2026-03-01",
            "brreg_notice_filed_date": "2026-03-05",
            "brreg_deletion_filed_date": "2026-04-01",
        },
    )
    assert early_del.status_code == 422

    # Generate both pure-Python A4 protocol PDFs
    styre_pdf = ext_client.get(
        f"/api/v1/companies/{cid}/utvidet/avvikling/protokoll.pdf?kind=styre&sted=Bergen"
    )
    assert styre_pdf.status_code == 200
    assert styre_pdf.headers["content-type"] == "application/pdf"
    assert styre_pdf.content.startswith(b"%PDF-1.4")

    gf_pdf = ext_client.get(
        f"/api/v1/companies/{cid}/utvidet/avvikling/protokoll.pdf"
        "?kind=generalforsamling&sted=Bergen&moteleder=Kari+Nordmann"
    )
    assert gf_pdf.status_code == 200
    assert gf_pdf.headers["content-type"] == "application/pdf"
    assert gf_pdf.content.startswith(b"%PDF-1.4")

    # Standalone SAF-T year-end readiness for AS (6 applicable steps)
    standalone = ext_client.get(f"/api/v1/companies/{cid}/utvidet/selvstendig-arsoppgjor/2026")
    assert standalone.status_code == 200, standalone.text
    s = standalone.json()
    assert s["applicable_steps"] == 6
    assert s["completed_steps"] == 0
    assert s["next_recommended_url"] == "/tidligere-program/"

    # ENK marks RR-0002 and RF-1086 as not_applicable (4 applicable steps)
    enk = _setup_company(
        ext_client,
        email="enk-standalone@example.no",
        orgnr="923609016",
        organisation_form="ENK",
    )
    enk_status = ext_client.get(
        f"/api/v1/companies/{enk['id']}/utvidet/selvstendig-arsoppgjor/2026"
    )
    assert enk_status.status_code == 200
    assert enk_status.json()["applicable_steps"] == 4
    by_key = {step["key"]: step["status"] for step in enk_status.json()["steps"]}
    assert by_key["aarsregnskap"] == "not_applicable"
    assert by_key["rf1086"] == "not_applicable"


# --- 6. Fishing settlements (11.11% MVA code 32) & Farming quantities (#58) -----


def test_fishing_settlement_and_farming_quantities(ext_client: TestClient) -> None:
    company = _setup_company(ext_client, email="fiskeri@example.no")
    cid = company["id"]

    # Create a driftsgren dimension value for quantity grouping
    dim_type = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "DRIFT", "description": "Driftsgren"},
    )
    assert dim_type.status_code == 201, dim_type.text
    dim_type_id = dim_type.json()[0]["id"]
    dim_val = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_type_id}/verdier",
        json={"value": "TORSK", "description": "Vintertorskefiske"},
    )
    assert dim_val.status_code == 201, dim_val.text
    dim_val_id = dim_val.json()[0]["values"][0]["id"]

    payload = {
        "settlement_date": "2026-02-14",
        "sales_org_name": "Norges Råfisklag",
        "settlement_ref": "SS-2026-881",
        "gross_catch_ex_vat": "100000.00",
        "vat_code": "32",
        "income_account_number": "3000",
        "bank_account_number": "1920",
        "deductions": [
            {"kind": "lagavgift", "label": "Lagavgift 1%", "amount": "1000.00"},
            {"kind": "produktavgift", "label": "Produktavgift", "amount": "2500.00"},
            {"kind": "lott", "label": "Mannskapslott", "amount": "30000.00"},
        ],
        "catch_kg": "12500.500",
        "species_label": "Skrei / Torsk",
        "dimension_value_id": dim_val_id,
    }

    prev = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/fiskeri/oppgjor/forhandsvis",
        json=payload,
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["vat_code"] == "32"
    assert p["vat_amount"] == "11110.00"
    assert p["gross_catch_inc_vat"] == "111110.00"
    assert p["total_deductions"] == "33500.00"
    assert p["net_payout"] == "77610.00"

    # Book settlement -> posts voucher + auto-records LineQuantity in kg
    booked = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/fiskeri/oppgjor/bokfor",
        json=payload,
    )
    assert booked.status_code == 201, booked.text
    b = booked.json()
    tx_id = b["voucher_id"]
    assert tx_id > 0
    assert b["quantity_id"] is not None

    # Verify MVA-melding termin 1 reports code 32 with 11.11% VAT = 11110 kr!
    melding = ext_client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1")
    assert melding.status_code == 200, melding.text
    lines32 = [ln for ln in melding.json()["lines"] if ln["mva_kode"] == "32"]
    assert len(lines32) == 1
    assert Decimal(lines32[0]["grunnlag"]) == Decimal("100000.00")
    assert Decimal(lines32[0]["merverdiavgift"]) == Decimal("11110.00")

    # Record a second quantity on the same voucher (e.g. diesel liter)
    q2 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mengder",
        json={
            "transaction_pk": tx_id,
            "dimension_value_id": dim_val_id,
            "quantity": "1450.250",
            "unit": "liter",
            "item_label": "Avgiftsfri diesel",
        },
    )
    assert q2.status_code == 201, q2.text
    assert q2.json()["dimension_value_code"] == "TORSK"

    # List & summarize quantities
    listed = ext_client.get(f"/api/v1/companies/{cid}/utvidet/mengder?year=2026")
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    summary = ext_client.get(f"/api/v1/companies/{cid}/utvidet/mengder/sammendrag?year=2026")
    assert summary.status_code == 200
    by_unit = {r["unit"]: r for r in summary.json()["rows"]}
    assert by_unit["kg"]["total_quantity"] == "12500.500"
    assert by_unit["liter"]["total_quantity"] == "1450.250"


# --- 7. Migration tools (#17): CSV products/parties, start number, bilag ZIP ----


def test_migration_csv_invoice_start_number_and_bilag_zip(ext_client: TestClient) -> None:
    company = _setup_company(ext_client, email="migrering@example.no")
    cid = company["id"]

    # 1) Products CSV (Windows-1252, semicolon, Norwegian decimals & % VAT aliases)
    prod_csv = (
        "Varenr;Navn;Enhet;Pris;Kostpris;Mva;Salgskonto\n"
        "P-100;Rådgivning øst;time;1 450,50;600,00;25%;3000\n"
        "P-101;Faglitteratur;stk;399,00;150,00;0%;3100\n"
        "P-BAD;Feil pris;stk;ikke_tall;;25%;3000\n"
    ).encode("cp1252")

    p_dry = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/produkter-csv?dry_run=true",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("produkter.csv", prod_csv, "text/csv")},
    )
    assert p_dry.status_code == 200, p_dry.text
    assert p_dry.json()["valid_rows"] == 2
    assert p_dry.json()["created_count"] == 0
    assert p_dry.json()["error_count"] == 1

    p_real = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/produkter-csv?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("produkter.csv", prod_csv, "text/csv")},
    )
    assert p_real.status_code == 200, p_real.text
    assert p_real.json()["created_count"] == 2
    assert p_real.json()["error_count"] == 1

    # Re-importing skips duplicates
    p_again = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/produkter-csv?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("produkter.csv", prod_csv, "text/csv")},
    )
    assert p_again.status_code == 200
    assert p_again.json()["created_count"] == 0
    assert p_again.json()["skipped_count"] == 2

    # 2) Parties CSV (UTF-8 BOM, comma, mixed kunde/leverandor + invalid orgnr check)
    party_csv = (
        "\ufefftype,nummer,navn,orgnr,postnr,poststed,land\n"
        "kunde,10500,Fjord Kunde AS,NO 987 654 325 MVA,5003,Bergen,NO\n"
        "leverandor,20500,Dal Leverandør AS,,0150,Oslo,NO\n"
        "kunde,10501,Ugyldig Orgnr AS,123456789,0150,Oslo,NO\n"
    ).encode("utf-8")

    pt_res = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/parter-csv?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("parter.csv", party_csv, "text/csv")},
    )
    assert pt_res.status_code == 200, pt_res.text
    assert pt_res.json()["created_count"] == 2
    assert pt_res.json()["error_count"] == 1

    # 3) Invoice number continuation
    adv = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/migrering/faktura-startnummer",
        json={"start_number": 5000},
    )
    assert adv.status_code == 200, adv.text
    assert adv.json()["previous_next_number"] == 1
    assert adv.json()["next_number"] == 5000

    # Issue a faktura -> must receive document_number "5000"
    draft = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Fjord Kunde AS",
            "buyer_orgnr": "987654325",
            "buyer_address_line": "Bryggen 1",
            "buyer_postal_code": "5003",
            "buyer_city": "Bergen",
            "buyer_country": "NO",
            "buyer_is_business": True,
            "issue_date": "2026-03-01",
            "delivery_date": "2026-03-01",
            "delivery_place": "Bergen",
            "due_date": "2026-03-15",
            "lines": [
                {
                    "description": "Konsulentbistand",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    issued = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft.json()['id']}/utsted",
        json={"issue_date": "2026-03-01", "due_date": "2026-03-15"},
    )
    assert issued.status_code == 201, issued.text
    assert issued.json()["document_number"] == "5000"

    # Trying to set start_number backwards to 5000 or 4999 -> 409 conflict!
    back = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/migrering/faktura-startnummer",
        json={"start_number": 5000},
    )
    assert back.status_code == 409
    assert back.json()["code"] == "invoice_start_number_conflict"

    # Advancing forward to 5100 succeeds
    fwd = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/migrering/faktura-startnummer",
        json={"start_number": 5100},
    )
    assert fwd.status_code == 200
    assert fwd.json()["next_number"] == 5100
    assert fwd.json()["highest_issued_number"] == 5000

    # 4) Generic Bilag ZIP Matcher: create a posted voucher (e.g. 2026-0001) via proportional VAT
    booked = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": "2026-03-02",
            "gross_amount": "500.00",
            "vat_rate_percent": "25",
            "deductible_percent": "50.00",
            "cost_account_number": "6300",
            "contra_account_number": "1920",
            "description": "Bilag for ZIP-test",
        },
    )
    assert booked.status_code == 201, booked.text
    voucher_no = booked.json()["voucher_no"]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"bilag/kvittering_{voucher_no}.pdf", SAMPLE_PDF)
        zf.writestr("annet/uavklart_kvittering.png", SAMPLE_PNG)
        zf.writestr("notat.txt", b"bare tekst")
        zf.writestr("__MACOSX/._junk.pdf", SAMPLE_PDF)
    zip_bytes = buf.getvalue()

    z_dry = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=true&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("fiken-bilag.zip", zip_bytes, "application/zip")},
    )
    assert z_dry.status_code == 200, z_dry.text
    assert z_dry.json()["matched_count"] == 1
    assert z_dry.json()["archived_unmatched_count"] == 1
    assert z_dry.json()["skipped_count"] == 1

    z_real = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=false&software=Fiken",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("fiken-bilag.zip", zip_bytes, "application/zip")},
    )
    assert z_real.status_code == 200, z_real.text
    zbody = z_real.json()
    assert zbody["matched_count"] == 1
    assert zbody["archived_unmatched_count"] == 1
    by_status = {item["status"]: item for item in zbody["items"]}
    assert by_status["matched"]["matched_voucher_no"] == voucher_no
    assert by_status["matched"]["attachment_id"] is not None
    assert by_status["archived_unmatched"]["imported_document_id"] is not None

    # Idempotent re-upload skips duplicates
    z_again = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/migrering/bilag-zip?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("fiken-bilag.zip", zip_bytes, "application/zip")},
    )
    assert z_again.status_code == 200
    assert z_again.json()["matched_count"] == 0
    assert z_again.json()["archived_unmatched_count"] == 0
    assert z_again.json()["skipped_count"] == 3


# --- 8. Cross-company 404 isolation & viewer role checks ------------------------


def test_cross_company_404_isolation_and_viewer_permissions(ext_client: TestClient) -> None:
    company_a = _setup_company(ext_client, email="owner-a@example.no", orgnr="987654325")
    cid_a = company_a["id"]

    # Create sub-resources in Company A
    decl_a = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid_a}/utvidet/toll",
        json={
            "declaration_number": "ISOL-A-1",
            "declaration_date": "2026-01-10",
            "supplier_name": "Supplier A",
            "currency": "EUR",
            "customs_value_nok": "1000.00",
            "mva_code": "81",
        },
    ).json()
    asset_a = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid_a}/anlegg",
        json={
            "description": "Maskin A",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": "2026-01-10",
            "cost": "50000.00",
        },
    ).json()
    booked_a = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid_a}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": "2026-01-11",
            "gross_amount": "1000.00",
            "vat_rate_percent": "25",
            "deductible_percent": "50.00",
            "cost_account_number": "6300",
            "contra_account_number": "1920",
        },
    ).json()

    # Add a viewer (Leser) to Company A -> read allowed, write forbidden (403)
    join_company(ext_client, cid_a, email="leser-a@example.no", role="viewer")
    assert ext_client.get(f"/api/v1/companies/{cid_a}/utvidet/toll").status_code == 200
    assert (
        write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid_a}/utvidet/toll",
            json={
                "declaration_number": "NO-WRITE",
                "declaration_date": "2026-01-10",
                "supplier_name": "Blocked",
                "currency": "NOK",
                "customs_value_nok": "100.00",
                "mva_code": "81",
            },
        ).status_code
        == 403
    )

    # Register separate Owner B on Company B -> every Company A sub-resource must 404!
    company_b = _setup_company(ext_client, email="owner-b@example.no", orgnr="923609016")
    cid_b = company_b["id"]

    # Direct access to Company A routes -> 404
    assert ext_client.get(f"/api/v1/companies/{cid_a}/utvidet/toll").status_code == 404
    assert ext_client.get(f"/api/v1/companies/{cid_a}/utvidet/avvikling").status_code == 404

    # Sub-resource IDs from Company A addressed under Company B -> 404 (not 403!)
    assert (
        write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid_b}/utvidet/toll/{decl_a['id']}/bokfor",
            json={},
        ).status_code
        == 404
    )
    assert (
        ext_client.get(
            f"/api/v1/companies/{cid_b}/utvidet/anlegg-gruppering/{asset_a['id']}"
        ).status_code
        == 404
    )
    assert (
        write(
            ext_client,
            "PUT",
            f"/api/v1/companies/{cid_b}/utvidet/anlegg-gruppering/{asset_a['id']}",
            json={"kommune_number": "0301"},
        ).status_code
        == 404
    )
    assert (
        write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid_b}/utvidet/mengder",
            json={
                "transaction_pk": booked_a["voucher_id"],
                "quantity": "10.000",
                "unit": "kg",
                "item_label": "Cross-company probe",
            },
        ).status_code
        == 404
    )
    assert date(2026, 1, 1) < date(2026, 12, 31)
