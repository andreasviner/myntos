"""Comprehensive tests for Batch 2D (skatt_ekstra): customs 81-85, proportional VAT,
MVA compensation, EU OSS/VOEC, per-næring/kommune fixed assets, AS liquidation wizard,
standalone SAF-T year-end, fishing settlements (11.11%), farming quantities, and migration tools.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import get_settings
from myntos.domain.skatt_ekstra import models as skatt_ekstra_models  # noqa: F401
from myntos.domain.skatt_ekstra import toll
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.models import (
    CustomsDeclaration,
    FixedAssetScopeTag,
    LineQuantity,
    LiquidationCase,
)
from myntos.integrations.altinn import correspondence, systemregister
from myntos.integrations.altinn import tokens as altinn_tokens
from tests.conftest import (
    TEST_ORIGIN,
    agent_header,
    insert_system_user,
    join_company,
    register,
    write,
)
from tests.test_faktura_api import make_company

# Minimal valid PDF 1.4 and PNG headers for magic-byte sniffing in bilag ZIP tests.
SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def ext_client(client: TestClient) -> TestClient:
    """Return the standard test client (skatt_ekstra router is wired in router.py)."""
    return client


def _setup_company(
    client: TestClient,
    *,
    email: str = "utvidet@example.no",
    orgnr: str = "987654325",
    vat_registered: bool = True,
    organisation_form: str = "AS",
) -> dict[str, Any]:
    org_id = register(client, email=email)["memberships"][0]["organization_id"]
    return make_company(
        client,
        org_id,
        orgnr=orgnr,
        vat_registered=vat_registered,
        first_financial_year=2026,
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

    # 4) Generic Bilag ZIP Matcher: step 3 already posted 2026-0001 in the sales journal,
    #    so book two proportional-VAT vouchers and match the unambiguous 2026-0002.
    first_booked = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": "2026-03-01",
            "gross_amount": "250.00",
            "vat_rate_percent": "25",
            "deductible_percent": "50.00",
            "cost_account_number": "6300",
            "contra_account_number": "1920",
            "description": "Første bilag (2026-0001 kolliderer med salgsjournal)",
        },
    )
    assert first_booked.status_code == 201, first_booked.text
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


# --- 9. Hardened Tolletaten TVINN parser, ZIP import & live Altinn pull ---------


def _configure_altinn_toll_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "f8293b48-86b5-466c-9823-526b1b619434")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"test"}')
    monkeypatch.setenv("ALTINN_VENDOR_ORGNR", "938193045")
    monkeypatch.setenv("ALTINN_SYSTEM_NAME", "myntos")
    monkeypatch.setenv("ALTINN_SYSTEM_REDIRECT_URL", "https://myntos.no/organisasjon/")
    monkeypatch.setenv("ALTINN_PLATFORM_BASE_URL", "https://platform.tt02.altinn.no")
    get_settings.cache_clear()


def test_customs_parser_tvinn_enhancements_exports_items_duty_and_zip(
    ext_client: TestClient,
) -> None:
    company = _setup_company(ext_client, email="toll-tvinn@example.no", orgnr="987654325")
    cid = company["id"]

    # Rich Tolletaten TVINN XML covering:
    # 1) Export skip (utførsel + procedure code 1000) -> skipped_export (not error)
    # 2) Multi-item <VareLinje> summation + ISO timestamp + <DeklarasjonsId> + duty/excise sum
    # 3) Header <MvaGrunnlag> + <SumAvgift> without double-counting nested <Avgifter>
    # 4) Declarant/speditør fallback + <MRN> + <Frigivelsesdato> + wrong-orgnr row refusal
    tvinn_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<Deklarasjonsoversikt>"
        b"<Organisasjonsnummer>0192:987654325</Organisasjonsnummer>"
        # Row 1: Export via Deklarasjonstype=Utførsel -> skipped_export
        b"<Deklarasjon>"
        b"<DeklarasjonsId>EXP-2026-001</DeklarasjonsId>"
        b"<Deklarasjonstype>Utf\xc3\xb8rsel</Deklarasjonstype>"
        b"<Ekspedisjonsdato>2026-03-01T10:15:00Z</Ekspedisjonsdato>"
        b"<Tollverdi>50000,00</Tollverdi>"
        b"</Deklarasjon>"
        # Row 2: Export via Prosedyrekode=2100 -> skipped_export
        b"<Deklarasjon>"
        b"<MRN>26NOEXP2100</MRN>"
        b"<Prosedyrekode>2100</Prosedyrekode>"
        b"<Registreringsdato>2026-03-02</Registreringsdato>"
        b"<Tollverdi>12000,00</Tollverdi>"
        b"</Deklarasjon>"
        # Row 3: Multi-item <VareLinje> sum (4000.50 + 5999.50 = 10000.00),
        # ISO timestamp on Ekspedisjonsdato, Tollavgift (300) + Saeravgift (150) = 450,
        # Speditoer fallback with nested <Navn>.
        b"<Deklarasjon>"
        b"<DeklarasjonsId>TVINN-ITEM-001</DeklarasjonsId>"
        b"<Ekspedisjonsdato>2026-03-05T14:30:00+01:00</Ekspedisjonsdato>"
        b"<Speditoer><Navn>DHL Express Norway AS</Navn></Speditoer>"
        b"<Valuta>EUR</Valuta>"
        b"<Tollavgift>300,00</Tollavgift>"
        b"<S\xc3\xa6ravgift>150,00</S\xc3\xa6ravgift>"
        b"<VareLinje><StatistiskVerdi>4000,50</StatistiskVerdi></VareLinje>"
        b"<VareLinje><Vareverdi>5999,50</Vareverdi></VareLinje>"
        b"</Deklarasjon>"
        # Row 4: Header MvaGrunnlag wins over item values, and SumAvgift (450)
        # must NOT double-count nested <Avgifter><Tollavgift>+<Saeravgift>.
        b"<Deklarasjon>"
        b"<MRN>26NO000444</MRN>"
        b"<Frigivelsesdato>2026-03-06</Frigivelsesdato>"
        b"<Eksportor>Berlin Tools GmbH</Eksportor>"
        b"<MvaGrunnlag>6000,00</MvaGrunnlag>"
        b"<MvaSats>15%</MvaSats>"
        b"<SumAvgift>450,00</SumAvgift>"
        b"<Avgifter>"
        b"<Tollavgift>300,00</Tollavgift>"
        b"<Saeravgift>150,00</Saeravgift>"
        b"</Avgifter>"
        b"<GoodsItem><StatistiskVerdi>5550,00</StatistiskVerdi></GoodsItem>"
        b"</Deklarasjon>"
        # Row 5: Another company's orgnr inside declaration -> refused as error
        b"<Deklarasjon>"
        b"<DeklarasjonsId>OTHER-CO-999</DeklarasjonsId>"
        b"<ImportorOrgnr>915933149</ImportorOrgnr>"
        b"<RegDato>2026-03-07</RegDato>"
        b"<Tollverdi>1000,00</Tollverdi>"
        b"</Deklarasjon>"
        b"</Deklarasjonsoversikt>"
    )

    # CSV with composite Ekspedisjonsenhet + Løpenummer, export row, duty + særavgift sum,
    # ClearingDate ISO timestamp, and Deklarant fallback.
    tvinn_csv = (
        "Ekspedisjonsenhet;Løpenummer;Trafikkretning;ClearingDate;Deklarant;"
        "Avgiftsgrunnlag;Tollbeløp;Særavgift\n"
        "101;55555;Innførsel;2026-03-10T08:00:00Z;Bring Cargo AS;4000,00;120,00;80,00\n"
        "101;55556;EX;2026-03-10;Bring Cargo AS;9000,00;0;0\n"
    ).encode()

    # Bundle XML + CSV + an ignored PDF inside a single ZIP archive and upload!
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("2026-03/deklarasjonsoversikt.xml", tvinn_xml)
        zf.writestr("2026-03/ekstra.csv", tvinn_csv)
        zf.writestr("2026-03/oversikt.pdf", SAMPLE_PDF)
        zf.writestr("__MACOSX/._deklarasjonsoversikt.xml", b"junk")

    resp = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("tvinn-mars.zip", zip_buf.getvalue(), "application/zip")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_format"] == "zip"
    assert body["total_rows"] == 7
    assert body["imported_count"] == 3
    assert body["skipped_count"] == 3  # 2 XML exports + 1 CSV export
    assert body["error_count"] == 1  # wrong importer orgnr row

    statuses_by_decl = {r["declaration_number"]: r["status"] for r in body["rows"]}
    assert statuses_by_decl["EXP-2026-001"] == "skipped_export"
    assert statuses_by_decl["26NOEXP2100"] == "skipped_export"
    assert statuses_by_decl["101-55556"] == "skipped_export"
    assert statuses_by_decl["TVINN-ITEM-001"] == "imported"
    assert statuses_by_decl["26NO000444"] == "imported"
    assert statuses_by_decl["101-55555"] == "imported"

    export_messages = {r["message"] for r in body["rows"] if r["status"] == "skipped_export"}
    assert export_messages == {"utførsel/eksport, ikke innførselsmva"}

    # Verify stored declarations have exact Decimal values, suppliers, dates, and duty/excise sums.
    listed = ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    by_no = {d["declaration_number"]: d for d in listed}
    assert set(by_no) == {"TVINN-ITEM-001", "26NO000444", "101-55555"}

    d_items = by_no["TVINN-ITEM-001"]
    assert d_items["declaration_date"] == "2026-03-05"
    assert d_items["supplier_name"] == "DHL Express Norway AS"
    assert d_items["customs_value_nok"] == "10000.00"
    assert d_items["vat_amount_nok"] == "2500.00"
    assert d_items["freight_duty_nok"] == "450.00"
    assert d_items["status"] == "registrert"

    d_sum = by_no["26NO000444"]
    assert d_sum["declaration_date"] == "2026-03-06"
    assert d_sum["supplier_name"] == "Berlin Tools GmbH"
    assert d_sum["customs_value_nok"] == "6000.00"
    assert d_sum["mva_code"] == "83"
    assert d_sum["vat_amount_nok"] == "900.00"
    assert d_sum["freight_duty_nok"] == "450.00"  # NOT 900.00 (no double-count)

    d_csv = by_no["101-55555"]
    assert d_csv["declaration_date"] == "2026-03-10"
    assert d_csv["supplier_name"] == "Bring Cargo AS"
    assert d_csv["customs_value_nok"] == "4000.00"
    assert d_csv["freight_duty_nok"] == "200.00"


def test_extract_customs_files_from_zip_security_guards() -> None:
    # 1) Zip-slip traversal rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../escape.xml", b"<Deklarasjonsoversikt/>")
    with pytest.raises(InvalidCustomsDeclarationError, match="ugyldig filsti"):
        toll.extract_customs_files_from_zip(buf.getvalue())

    # 2) Nested ZIP rejected (by extension)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("inner.zip", b"not really zip")
    with pytest.raises(InvalidCustomsDeclarationError, match="Nøstede ZIP"):
        toll.extract_customs_files_from_zip(buf.getvalue())

    # 3) Encrypted entry flag rejected (flip bit 0 in local & central directory headers)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("secret.xml", b"<Deklarasjonsoversikt/>")
    raw_enc = bytearray(buf.getvalue())
    lh_idx = raw_enc.index(b"PK\x03\x04")
    cd_idx = raw_enc.index(b"PK\x01\x02")
    raw_enc[lh_idx + 6] |= 0x01
    raw_enc[cd_idx + 8] |= 0x01
    with pytest.raises(InvalidCustomsDeclarationError, match="Passordbeskyttede"):
        toll.extract_customs_files_from_zip(bytes(raw_enc))

    # 4) Too many entries (> 20) rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(21):
            zf.writestr(f"file_{i}.xml", b"<Deklarasjonsoversikt/>")
    with pytest.raises(InvalidCustomsDeclarationError, match="for mange filer"):
        toll.extract_customs_files_from_zip(buf.getvalue())

    # 5) PDF-only ZIP without XML/CSV rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("only.pdf", SAMPLE_PDF)
    with pytest.raises(InvalidCustomsDeclarationError, match="ingen XML- eller CSV-filer"):
        toll.extract_customs_files_from_zip(buf.getvalue())


def test_customs_altinn_status_states_and_permissions(
    ext_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _setup_company(ext_client, email="toll-status@example.no", orgnr="987654325")
    cid = company["id"]

    # 1) Unconfigured deployment -> ikke_konfigurert
    r_unconf = ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_unconf.status_code == 200, r_unconf.text
    b_unconf = r_unconf.json()
    assert b_unconf["company_id"] == cid
    assert b_unconf["available"] is False
    assert b_unconf["status"] == "ikke_konfigurert"
    assert b_unconf["resource_id"] == systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE
    assert b_unconf["altinn_inbox_url"] == "https://af.tt02.altinn.no/inbox"

    # 2) Configured deployment, no systembruker -> mangler_systembruker
    _configure_altinn_toll_env(monkeypatch)
    r_no_su = ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_no_su.status_code == 200
    assert r_no_su.json()["available"] is False
    assert r_no_su.json()["status"] == "mangler_systembruker"

    # 3) Systembruker approved WITHOUT Tolletaten resource -> mangler_ressurs
    insert_system_user(
        ext_client,
        cid,
        status="accepted",
        resources=(systemregister.FRISTER_RESOURCE,),
    )
    r_no_res = ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_no_res.status_code == 200
    assert r_no_res.json()["available"] is False
    assert r_no_res.json()["status"] == "mangler_ressurs"

    # 4) Systembruker approved WITH deklarasjonsoversikt-altinn3 -> klar
    insert_system_user(
        ext_client,
        cid,
        status="accepted",
        resources=(systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,),
    )
    r_ready = ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_ready.status_code == 200
    assert r_ready.json()["available"] is True
    assert r_ready.json()["status"] == "klar"

    # 5) Viewer can read altinn-status (200) but cannot pull (403)
    join_company(ext_client, cid, email="toll-leser@example.no", role="viewer")
    assert ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status").status_code == 200
    assert (
        write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
            json={"year": 2026, "dry_run": True},
        ).status_code
        == 403
    )

    # 6) Another company's owner gets 404 on both routes
    other = _setup_company(ext_client, email="toll-other@example.no", orgnr="923609016")
    assert other["id"] != cid
    assert ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status").status_code == 404
    assert (
        write(
            ext_client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
            json={"year": 2026, "dry_run": True},
        ).status_code
        == 404
    )

    # 7) Company without orgnr (privatperson) -> mangler_orgnr
    priv_session = register(ext_client, email="toll-privat@example.no")
    priv_org_id = priv_session["memberships"][0]["organization_id"]
    priv_resp = write(
        ext_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": priv_org_id,
            "orgnr": None,
            "is_private": True,
            "name": "Privat Person",
            "address_line": "Fjordveien 12",
            "postal_code": "0150",
            "city": "Oslo",
            "first_financial_year": 2026,
            "vat_registered": False,
            "in_foretaksregisteret": False,
        },
    )
    assert priv_resp.status_code == 201, priv_resp.text
    priv_cid = priv_resp.json()["id"]
    r_priv = ext_client.get(f"/api/v1/companies/{priv_cid}/utvidet/toll/altinn-status")
    assert r_priv.status_code == 200, r_priv.text
    assert r_priv.json()["available"] is False
    assert r_priv.json()["status"] == "mangler_orgnr"
    p_priv = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{priv_cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert p_priv.status_code == 200, p_priv.text
    assert p_priv.json()["available"] is False
    assert p_priv.json()["status"] == "mangler_orgnr"

    get_settings.cache_clear()


def test_customs_altinn_pull_dry_run_live_idempotent_pdf_only_502_and_agent_approval(
    ext_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _setup_company(ext_client, email="toll-pull@example.no", orgnr="987654325")
    cid = company["id"]

    # 1) Unconfigured -> graceful 200 available=false without calling network
    def refuse_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected network call: {request.method} {request.url}")

    monkeypatch.setattr(
        correspondence,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(refuse_network)),
    )
    graceful = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert graceful.status_code == 200, graceful.text
    assert graceful.json()["available"] is False
    assert graceful.json()["status"] == "ikke_konfigurert"

    # Configure deployment & approve systembruker covering Tolletaten resource.
    _configure_altinn_toll_env(monkeypatch)
    insert_system_user(
        ext_client,
        cid,
        status="accepted",
        resources=(systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,),
        external_ref="myntos-toll-extref",
    )

    # Validation checks (422) before any network call
    bad_code = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "default_mva_code": "99", "dry_run": True},
    )
    assert bad_code.status_code == 422
    assert bad_code.json()["code"] == "invalid_customs_declaration"

    bad_span = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"from_date": "2024-01-01", "to_date": "2026-01-01", "dry_run": True},
    )
    assert bad_span.status_code == 422

    bad_order = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"from_date": "2026-06-01", "to_date": "2026-05-01", "dry_run": True},
    )
    assert bad_order.status_code == 422

    # 2) Stub MachineTokenSource + Correspondence MockTransport
    corr_xml_id = "11111111-1111-1111-1111-111111111111"
    corr_pdf_id = "22222222-2222-2222-2222-222222222222"
    corr_other_org_id = "33333333-3333-3333-3333-333333333333"
    att_xml_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    att_pdf_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"

    xml_payload = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<Deklarasjonsoversikt>"
        b"<Organisasjonsnummer>987654325</Organisasjonsnummer>"
        b"<Deklarasjon>"
        b"<Deklarasjonsnummer>ALTINN-TVINN-001</Deklarasjonsnummer>"
        b"<Ekspedisjonsdato>2026-01-20</Ekspedisjonsdato>"
        b"<Avsender>Hamburg Machinery GmbH</Avsender>"
        b"<Valuta>EUR</Valuta>"
        b"<Tollverdi>20000,00</Tollverdi>"
        b"<Tollavgift>500,00</Tollavgift>"
        b"</Deklarasjon>"
        b"<Deklarasjon>"
        b"<Deklarasjonsnummer>ALTINN-EXP-002</Deklarasjonsnummer>"
        b"<Deklarasjonstype>Utfoersel</Deklarasjonstype>"
        b"<Ekspedisjonsdato>2026-01-21</Ekspedisjonsdato>"
        b"<Tollverdi>10000,00</Tollverdi>"
        b"</Deklarasjon>"
        b"</Deklarasjonsoversikt>"
    )

    token_calls: list[tuple[tuple[str, ...], str | None, str | None]] = []

    class StubTokenSource:
        async def get_token(
            self,
            *,
            scopes: tuple[str, ...] = (),
            consumer_org: str | None = None,
            systemuser_org: str | None = None,
            external_ref: str | None = None,
        ) -> str:
            token_calls.append((tuple(scopes), systemuser_org, external_ref))
            return "exchanged-altinn-jwt"

    monkeypatch.setattr(altinn_tokens, "machine_tokens", StubTokenSource)

    def altinn_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/correspondence/api/v1/correspondence":
            assert request.url.params.get("onBehalfOf") == "0192:987654325"
            assert request.url.params.get("role") == "Recipient"
            assert request.url.params.get("resourceId") == (
                systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE
            )
            return httpx.Response(200, json={"ids": [corr_xml_id, corr_pdf_id, corr_other_org_id]})
        if path == f"/correspondence/api/v1/correspondence/{corr_xml_id}":
            return httpx.Response(
                200,
                json={
                    "correspondenceId": corr_xml_id,
                    "resourceId": systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
                    "recipient": "0192:987654325",
                    "published": "2026-02-01T07:00:00Z",
                    "status": "Published",
                    "content": {
                        "messageTitle": "Deklarasjonsoversikt januar 2026",
                        "attachments": [
                            {
                                "id": att_xml_id,
                                "fileName": "deklarasjoner-2026-01.xml",
                                "displayName": "Deklarasjoner XML",
                                "dataType": "application/xml",
                                "status": "Published",
                                "isEncrypted": False,
                            }
                        ],
                    },
                },
            )
        if path == f"/correspondence/api/v1/correspondence/{corr_pdf_id}":
            return httpx.Response(
                200,
                json={
                    "correspondenceId": corr_pdf_id,
                    "resourceId": systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
                    "recipient": "urn:altinn:organization:identifier-no:987654325",
                    "published": "2026-03-01T07:00:00Z",
                    "status": "Read",
                    "content": {
                        "messageTitle": "Deklarasjonsoversikt februar 2026 (PDF)",
                        "attachments": [
                            {
                                "id": att_pdf_id,
                                "fileName": "oversikt-2026-02.pdf",
                                "displayName": "Oversikt PDF",
                                "dataType": "application/pdf",
                                "status": "Published",
                                "isEncrypted": False,
                            }
                        ],
                    },
                },
            )
        if path == f"/correspondence/api/v1/correspondence/{corr_other_org_id}":
            return httpx.Response(
                200,
                json={
                    "correspondenceId": corr_other_org_id,
                    "resourceId": systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
                    "recipient": "0192:915933149",  # Different company -> must skip!
                    "published": "2026-03-02T07:00:00Z",
                    "status": "Published",
                    "content": {
                        "messageTitle": "Wrong orgnr message",
                        "attachments": [
                            {
                                "id": att_xml_id,
                                "fileName": "wrong.xml",
                                "status": "Published",
                                "isEncrypted": False,
                            }
                        ],
                    },
                },
            )
        if path == (
            f"/correspondence/api/v1/correspondence/{corr_xml_id}/attachment/{att_xml_id}/download"
        ):
            return httpx.Response(200, content=xml_payload)
        raise AssertionError(f"Unexpected Altinn path: {path}")

    monkeypatch.setattr(
        correspondence,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(altinn_handler)),
    )

    # 2a) Dry-run preview: stores nothing
    dry = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert dry.status_code == 200, dry.text
    dry_body = dry.json()
    assert dry_body["available"] is True
    assert dry_body["status"] == "ok"
    assert dry_body["dry_run"] is True
    assert dry_body["correspondences_found"] == 3
    assert dry_body["correspondences_checked"] == 3
    assert dry_body["total_rows"] == 2
    assert dry_body["imported_count"] == 0
    assert dry_body["skipped_count"] == 1  # export skipped
    assert dry_body["error_count"] == 0
    assert dry_body["rows"][0]["status"] == "preview"
    assert dry_body["rows"][0]["declaration_number"] == "ALTINN-TVINN-001"
    assert dry_body["rows"][0]["vat_amount_nok"] == "5000.00"
    assert dry_body["rows"][1]["status"] == "skipped_export"

    # PDF-only and wrong-orgnr correspondences are noted cleanly with 0 errors
    by_corr = {c["correspondence_id"]: c for c in dry_body["correspondences"]}
    assert "PDF" in (by_corr[corr_pdf_id]["note"] or "")
    assert by_corr[corr_pdf_id]["error_count"] == 0
    assert "organisasjonsnummer" in (by_corr[corr_other_org_id]["note"] or "")

    # Verify DB is still empty after dry_run
    assert ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll").json() == []
    assert token_calls == [((correspondence.SCOPE_READ,), "987654325", "myntos-toll-extref")]

    # 2b) Live import (dry_run=False): inserts as 'registrert', NEVER auto-books GL!
    live = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": False},
    )
    assert live.status_code == 200, live.text
    live_body = live.json()
    assert live_body["imported_count"] == 1
    assert live_body["skipped_count"] == 1
    assert live_body["error_count"] == 0
    assert live_body["rows"][0]["status"] == "imported"
    assert live_body["rows"][0]["declaration_id"] is not None

    stored = ext_client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    assert len(stored) == 1
    assert stored[0]["declaration_number"] == "ALTINN-TVINN-001"
    assert stored[0]["status"] == "registrert"
    assert stored[0]["transaction_pk"] is None
    assert stored[0]["freight_duty_nok"] == "500.00"

    # 2c) Idempotent re-pull: skips previously imported declaration
    repull = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": False},
    )
    assert repull.status_code == 200, repull.text
    assert repull.json()["imported_count"] == 0
    assert repull.json()["skipped_count"] == 2  # 1 duplicate + 1 export

    # 3) Upstream Altinn 500 -> HTTP 502 customs_altinn_remote
    monkeypatch.setattr(
        correspondence,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(500, text="boom"))
        ),
    )
    err_502 = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert err_502.status_code == 502, err_502.text
    assert err_502.json()["code"] == "customs_altinn_remote"

    # 3b) Maskinporten failure -> HTTP 502 customs_altinn_remote
    class FailingTokenSource:
        async def get_token(self, **_kwargs: Any) -> str:
            raise MaskinportenError("invalid_grant")

    monkeypatch.setattr(altinn_tokens, "machine_tokens", FailingTokenSource)
    err_mp = write(
        ext_client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert err_mp.status_code == 502, err_mp.text
    assert err_mp.json()["code"] == "customs_altinn_remote"

    # 4) AI agent key (even with full post scope) ALWAYS waits with 202 approval_pending (key_send)
    hdr = agent_header(ext_client, cid, scopes=("read", "write", "post"))
    # Read route works immediately for agent key
    agent_status = ext_client.get(
        f"/api/v1/companies/{cid}/utvidet/toll/altinn-status", headers=hdr
    )
    assert agent_status.status_code == 200, agent_status.text

    # Outbound pull is held for human approval on /godkjenning/
    agent_pull = ext_client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
        headers=hdr,
    )
    assert agent_pull.status_code == 202, agent_pull.text
    assert agent_pull.json()["code"] == "approval_pending"
    approval_detail = ext_client.get(agent_pull.headers["Location"], headers=hdr)
    assert approval_detail.status_code == 200, approval_detail.text
    assert approval_detail.json()["sends_out"] is True
    assert approval_detail.json()["label"] == (
        "hente tolldeklarasjoner (TVINN) fra Altinn og Tolletaten"
    )

    get_settings.cache_clear()
