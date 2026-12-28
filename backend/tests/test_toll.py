"""Customs declarations (codes 81-85): registering, booking, reading Tolletaten's files,
and the pull from Altinn. What the VAT is calculated from is in ``test_toll_import_vat``.
"""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import get_settings
from myntos.domain.skatt_ekstra import toll
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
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

SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def importer_company(
    client: TestClient, *, email: str, orgnr: str = "987654325", vat_registered: bool = True
) -> dict[str, Any]:
    """A new AS that imports goods, with 2026 as its first year in the books."""
    org_id = register(client, email=email)["memberships"][0]["organization_id"]
    return make_company(
        client,
        org_id,
        orgnr=orgnr,
        vat_registered=vat_registered,
        first_financial_year=2026,
        organisation_form="AS",
        in_foretaksregisteret=True,
    )


def test_customs_declaration_manual_import_booking_and_mva_melding(
    client: TestClient,
) -> None:
    company = importer_company(client, email="toll@example.no")
    cid = company["id"]

    # Register code 81 (25% deductible) with freight, which is outside the VAT basis.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TOL-2026-001",
            "declaration_date": "2026-01-15",
            "supplier_name": "Hamburg Parts GmbH",
            "currency": "EUR",
            "customs_value_nok": "10000.00",
            "mva_code": "81",
            "freight_nok": "450.00",
        },
    )
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["company_id"] == cid
    assert d1["vat_amount_nok"] == "2500.00"
    assert d1["freight_duty_nok"] == "450.00"
    assert d1["status"] == "registrert"

    # Duplicate declaration number -> 409.
    dup = write(
        client,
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
        client,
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
        client,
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
            client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor",
            json={"cost_account_number": "4000", "contra_account_number": "2990"},
        )
        assert booked.status_code == 200, booked.text
        body = booked.json()
        assert body["declaration"]["status"] == "bokfort"
        assert body["voucher_id"] > 0

    # Double-booking must fail with 409.
    rebook = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{d1['id']}/bokfor",
        json={},
    )
    assert rebook.status_code == 409
    assert rebook.json()["code"] == "customs_declaration_state"

    # Verify MVA-melding termin 1 picks up 81 (output+deduction), 82 (output only), 85 (0 VAT)!
    melding = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1")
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


def test_customs_xml_csv_import_and_period_lock(client: TestClient) -> None:
    company = importer_company(client, email="toll-imp@example.no")
    cid = company["id"]

    # Reject XXE DOCTYPE XML
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "bad">]><Deklarasjoner/>'
    bad_xml = client.post(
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

    preview = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer?dry_run=true",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("tolletaten.xml", xml_data, "application/xml")},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["source_format"] == "xml"
    assert preview.json()["imported_count"] == 0
    assert preview.json()["rows"][0]["vat_amount_nok"] == "1200.00"

    imported = client.post(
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
    csv_resp = client.post(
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
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 2, "notat": "Stengt etter kontroll"},
    )
    assert lock_resp.status_code in (200, 201), lock_resp.text

    locked_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor",
        json={},
    )
    assert locked_book.status_code == 409
    assert locked_book.json()["code"] == "period_locked"


def _configure_altinn_toll_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "f8293b48-86b5-466c-9823-526b1b619434")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"test"}')
    monkeypatch.setenv("ALTINN_VENDOR_ORGNR", "938193045")
    monkeypatch.setenv("ALTINN_SYSTEM_NAME", "myntos")
    monkeypatch.setenv("ALTINN_SYSTEM_REDIRECT_URL", "https://myntos.no/organisasjon/")
    monkeypatch.setenv("ALTINN_PLATFORM_BASE_URL", "https://platform.tt02.altinn.no")
    get_settings.cache_clear()


def test_customs_parser_tvinn_enhancements_exports_items_duty_and_zip(
    client: TestClient,
) -> None:
    company = importer_company(client, email="toll-tvinn@example.no", orgnr="987654325")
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
        # Row 4: The header's MvaGrunnlag is the whole VAT basis, and SumAvgift (450)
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

    resp = client.post(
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
    listed = client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    by_no = {d["declaration_number"]: d for d in listed}
    assert set(by_no) == {"TVINN-ITEM-001", "26NO000444", "101-55555"}

    d_items = by_no["TVINN-ITEM-001"]
    assert d_items["declaration_date"] == "2026-03-05"
    assert d_items["supplier_name"] == "DHL Express Norway AS"
    assert d_items["customs_value_nok"] == "10000.00"
    assert d_items["freight_duty_nok"] == "450.00"
    assert d_items["import_charges_nok"] == "450.00"
    assert d_items["vat_basis_nok"] == "10450.00"
    assert d_items["vat_amount_nok"] == "2612.50"
    assert d_items["status"] == "registrert"

    d_sum = by_no["26NO000444"]
    assert d_sum["declaration_date"] == "2026-03-06"
    assert d_sum["supplier_name"] == "Berlin Tools GmbH"
    assert d_sum["customs_value_nok"] == "5550.00"
    assert d_sum["vat_basis_nok"] == "6000.00"
    assert d_sum["vat_basis_source"] == "oppgitt"
    assert d_sum["mva_code"] == "83"
    assert d_sum["vat_amount_nok"] == "900.00"
    assert d_sum["freight_duty_nok"] == "450.00"  # NOT 900.00 (no double-count)

    d_csv = by_no["101-55555"]
    assert d_csv["declaration_date"] == "2026-03-10"
    assert d_csv["supplier_name"] == "Bring Cargo AS"
    assert d_csv["customs_value_nok"] == "4000.00"
    assert d_csv["freight_duty_nok"] == "200.00"
    # «Avgiftsgrunnlag» is the whole basis already, so the duty is not added to it.
    assert d_csv["vat_basis_nok"] == "4000.00"
    assert d_csv["vat_amount_nok"] == "1000.00"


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
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = importer_company(client, email="toll-status@example.no", orgnr="987654325")
    cid = company["id"]

    # 1) Unconfigured deployment -> ikke_konfigurert
    r_unconf = client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_unconf.status_code == 200, r_unconf.text
    b_unconf = r_unconf.json()
    assert b_unconf["company_id"] == cid
    assert b_unconf["available"] is False
    assert b_unconf["status"] == "ikke_konfigurert"
    assert b_unconf["resource_id"] == systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE
    assert b_unconf["altinn_inbox_url"] == "https://af.tt02.altinn.no/inbox"

    # 2) Configured deployment, no systembruker -> mangler_systembruker
    _configure_altinn_toll_env(monkeypatch)
    r_no_su = client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_no_su.status_code == 200
    assert r_no_su.json()["available"] is False
    assert r_no_su.json()["status"] == "mangler_systembruker"

    # 3) Systembruker approved WITHOUT Tolletaten resource -> mangler_ressurs
    insert_system_user(
        client,
        cid,
        status="accepted",
        resources=(systemregister.FRISTER_RESOURCE,),
    )
    r_no_res = client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_no_res.status_code == 200
    assert r_no_res.json()["available"] is False
    assert r_no_res.json()["status"] == "mangler_ressurs"

    # 4) Systembruker approved WITH deklarasjonsoversikt-altinn3 -> klar
    insert_system_user(
        client,
        cid,
        status="accepted",
        resources=(systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,),
    )
    r_ready = client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status")
    assert r_ready.status_code == 200
    assert r_ready.json()["available"] is True
    assert r_ready.json()["status"] == "klar"

    # 5) Viewer can read altinn-status (200) but cannot pull (403)
    join_company(client, cid, email="toll-leser@example.no", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status").status_code == 200
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
            json={"year": 2026, "dry_run": True},
        ).status_code
        == 403
    )

    # 6) Another company's owner gets 404 on both routes
    other = importer_company(client, email="toll-other@example.no", orgnr="923609016")
    assert other["id"] != cid
    assert client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status").status_code == 404
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
            json={"year": 2026, "dry_run": True},
        ).status_code
        == 404
    )

    # 7) Company without orgnr (privatperson) -> mangler_orgnr
    priv_session = register(client, email="toll-privat@example.no")
    priv_org_id = priv_session["memberships"][0]["organization_id"]
    priv_resp = write(
        client,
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
    r_priv = client.get(f"/api/v1/companies/{priv_cid}/utvidet/toll/altinn-status")
    assert r_priv.status_code == 200, r_priv.text
    assert r_priv.json()["available"] is False
    assert r_priv.json()["status"] == "mangler_orgnr"
    p_priv = write(
        client,
        "POST",
        f"/api/v1/companies/{priv_cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert p_priv.status_code == 200, p_priv.text
    assert p_priv.json()["available"] is False
    assert p_priv.json()["status"] == "mangler_orgnr"

    get_settings.cache_clear()


def test_customs_altinn_pull_dry_run_live_idempotent_pdf_only_502_and_agent_approval(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = importer_company(client, email="toll-pull@example.no", orgnr="987654325")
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
        client,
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
        client,
        cid,
        status="accepted",
        resources=(systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,),
        external_ref="myntos-toll-extref",
    )

    # Validation checks (422) before any network call
    bad_code = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "default_mva_code": "99", "dry_run": True},
    )
    assert bad_code.status_code == 422
    assert bad_code.json()["code"] == "invalid_customs_declaration"

    bad_span = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"from_date": "2024-01-01", "to_date": "2026-01-01", "dry_run": True},
    )
    assert bad_span.status_code == 422

    bad_order = write(
        client,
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
        client,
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
    assert dry_body["rows"][0]["vat_amount_nok"] == "5125.00"  # 25 % of 20 000 + 500 duty
    assert dry_body["rows"][1]["status"] == "skipped_export"

    # PDF-only and wrong-orgnr correspondences are noted cleanly with 0 errors
    by_corr = {c["correspondence_id"]: c for c in dry_body["correspondences"]}
    assert "PDF" in (by_corr[corr_pdf_id]["note"] or "")
    assert by_corr[corr_pdf_id]["error_count"] == 0
    assert "organisasjonsnummer" in (by_corr[corr_other_org_id]["note"] or "")

    # Verify DB is still empty after dry_run
    assert client.get(f"/api/v1/companies/{cid}/utvidet/toll").json() == []
    assert token_calls == [((correspondence.SCOPE_READ,), "987654325", "myntos-toll-extref")]

    # 2b) Live import (dry_run=False): inserts as 'registrert', NEVER auto-books GL!
    live = write(
        client,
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

    stored = client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    assert len(stored) == 1
    assert stored[0]["declaration_number"] == "ALTINN-TVINN-001"
    assert stored[0]["status"] == "registrert"
    assert stored[0]["transaction_pk"] is None
    assert stored[0]["freight_duty_nok"] == "500.00"

    # 2c) Idempotent re-pull: skips previously imported declaration
    repull = write(
        client,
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
        client,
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
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
    )
    assert err_mp.status_code == 502, err_mp.text
    assert err_mp.json()["code"] == "customs_altinn_remote"

    # 4) AI agent key (even with full post scope) ALWAYS waits with 202 approval_pending (key_send)
    hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    # Read route works immediately for agent key
    agent_status = client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status", headers=hdr)
    assert agent_status.status_code == 200, agent_status.text

    # Outbound pull is held for human approval on /godkjenning/
    agent_pull = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": 2026, "dry_run": True},
        headers=hdr,
    )
    assert agent_pull.status_code == 202, agent_pull.text
    assert agent_pull.json()["code"] == "approval_pending"
    approval_detail = client.get(agent_pull.headers["Location"], headers=hdr)
    assert approval_detail.status_code == 200, approval_detail.text
    assert approval_detail.json()["sends_out"] is True
    assert approval_detail.json()["label"] == (
        "hente tolldeklarasjoner (TVINN) fra Altinn og Tolletaten"
    )

    get_settings.cache_clear()
