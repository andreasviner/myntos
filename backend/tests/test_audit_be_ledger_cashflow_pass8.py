"""Regression tests for be-ledger-cashflow pass 8 audit fixes.

Covers:
- ``_label_for`` and ``GET /companies/{company_id}/cashflow/summary`` (``by_type``)
  providing the human-readable Norwegian label ``"Tolldeklarasjon"`` for bank-settled
  customs declaration vouchers (``voucher_type="tolldeklarasjon"``).
- Bank-statement refund twins ``refusjon_bankgebyr`` and ``refusjon_rentekostnad``
  included in ``NO_DOCUMENT_ALLOWED_TYPES`` so ``requires_bilag`` (domain, catalogue
  API, and bulk import ``missing_bilag_count``) stays consistent with ``bankgebyr``
  and ``rentekostnad`` while purchase refunds continue requiring bilag.
- Bulk cash-flow import preview-vs-booking parity for same-batch party creation
  (repeated party name, orgnr-only follow-up row, variant name with same orgnr,
  subledger 2400 row referencing a supplier created earlier in the same batch,
  invalid earlier row not leaking a planned party, and KUNDE/LEVERANDOR isolation).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.api.v1.cashflow.helpers import _label_for
from myntos.domain.ledger.cashflow import (
    CASH_FLOW_TYPES,
    NO_DOCUMENT_ALLOWED_TYPES,
    requires_bilag,
)
from myntos.domain.skatt_ekstra.toll.types import CUSTOMS_VOUCHER_TYPE
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR

ORGNR = "910000004"
OTHER_ORGNR = "910000012"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass8 AS",
    organisation_form: str = "AS",
    first_financial_year: int = THIS_YEAR,
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": organisation_form,
            "first_financial_year": first_financial_year,
            "vat_registered": vat_registered,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Tolldeklarasjon label in _label_for & GET /cashflow/summary ------------------


def test_tolldeklarasjon_label_in_helper_and_cashflow_summary(client: TestClient) -> None:
    assert _label_for(CUSTOMS_VOUCHER_TYPE) == "Tolldeklarasjon"

    cid = _setup_company(client, email="p8-toll-label@example.no", vat_registered=True)["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TVINN-2026-0001",
            "declaration_date": f"{THIS_YEAR}-04-10",
            "supplier_name": "Nordic Freight GmbH",
            "customs_value_nok": "10000.00",
            "mva_code": "81",
            "freight_duty_nok": "500.00",
            "import_charges_nok": "500.00",
        },
    )
    assert created.status_code == 201, created.text
    decl_id = created.json()["id"]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor",
        json={
            "cost_account_number": "4000",
            "contra_account_number": "1920",
            "book_freight_duty": True,
        },
    )
    assert booked.status_code == 200, booked.text

    summary = client.get(
        f"/api/v1/companies/{cid}/cashflow/summary",
        params={"financial_year": THIS_YEAR},
    )
    assert summary.status_code == 200, summary.text
    by_type = {item["type_code"]: item for item in summary.json()["by_type"]}
    assert CUSTOMS_VOUCHER_TYPE in by_type
    assert by_type[CUSTOMS_VOUCHER_TYPE]["type_label"] == "Tolldeklarasjon"
    assert Decimal(by_type[CUSTOMS_VOUCHER_TYPE]["total"]) == Decimal("500.00")


# --- 2. Bank-statement refund twins do not require bilag -----------------------------


def test_refusjon_bankgebyr_and_rentekostnad_do_not_require_bilag(client: TestClient) -> None:
    # Domain invariant: every reversal twin of a NO_DOCUMENT_ALLOWED_TYPES entry
    # also needs no external bilag, while purchase refunds still require bilag.
    assert "refusjon_bankgebyr" in NO_DOCUMENT_ALLOWED_TYPES
    assert "refusjon_rentekostnad" in NO_DOCUMENT_ALLOWED_TYPES
    assert requires_bilag("refusjon_bankgebyr") is False
    assert requires_bilag("refusjon_rentekostnad") is False
    assert requires_bilag("refusjon_varekjop") is True
    assert requires_bilag("refusjon_datakostnad") is True

    for entry in CASH_FLOW_TYPES.values():
        if entry.reverses in NO_DOCUMENT_ALLOWED_TYPES:
            assert requires_bilag(entry.code) is False, entry.code

    cid = _setup_company(client, email="p8-refusjon-bilag@example.no", vat_registered=True)["id"]
    for url in ("/api/v1/cashflow/types", f"/api/v1/companies/{cid}/cashflow/types"):
        res = client.get(url)
        assert res.status_code == 200, res.text
        by_code = {item["code"]: item for item in res.json()["types"]}
        assert by_code["refusjon_bankgebyr"]["requires_bilag"] is False
        assert by_code["refusjon_rentekostnad"]["requires_bilag"] is False
        assert by_code["refusjon_datakostnad"]["requires_bilag"] is True

    # Bulk import counts only the software refund as missing bilag (1 of 3).
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-04-10;Inn;refusjon_bankgebyr;Tilbakeført gebyr;50,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-11;Inn;refusjon_rentekostnad;Tilbakeført rente;120,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-12;Inn;refusjon_datakostnad;Refusjon lisens;500,00;1;Bankkonto\n"
    ).encode()
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("refunds.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    body = prev.json()
    assert body["valid_count"] == 3
    assert body["missing_bilag_count"] == 1
    assert [r["requires_bilag"] for r in body["rows"]] == [False, False, True]


# --- 3. Bulk import same-batch party creation preview-vs-booking parity --------------


def test_cashflow_import_same_batch_party_creation_preview_booking_parity(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p8-batch-parties@example.no", vat_registered=True)["id"]

    # Lock January so row 1 fails staging and must NOT pollute later rows' party resolution.
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 1},
    )
    assert lock.status_code == 200, lock.text

    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Orgnr;Betalt via\n"
        # Row 2 (idx 0): locked Jan -> error; must NOT register Feil Lev AS as planned party
        f"{THIS_YEAR}-01-15;Ut;Programvare;Låst måned;100,00;1;Feil Lev AS;"
        f"{OTHER_ORGNR};Bankkonto\n"
        # Row 3 (idx 1): valid Feil Lev AS -> will_create in preview, created on commit
        f"{THIS_YEAR}-04-01;Ut;Programvare;Gyldig Feil Lev;200,00;1;Feil Lev AS;"
        f"{OTHER_ORGNR};Bankkonto\n"
        # Row 4 (idx 2): new supplier Skyhost AS (ORGNR) -> will_create / created
        f"{THIS_YEAR}-04-02;Ut;Programvare;Skyhost 1;1000,00;1;Skyhost AS;{ORGNR};Bankkonto\n"
        # Row 5 (idx 3): repeated supplier name without orgnr -> existing in BOTH preview & commit
        f"{THIS_YEAR}-04-03;Ut;Programvare;Skyhost 2;500,00;1;Skyhost AS;;Bankkonto\n"
        # Row 6 (idx 4): blank name, orgnr only -> matches Skyhost AS in BOTH preview & commit
        f"{THIS_YEAR}-04-04;Ut;Programvare;Skyhost 3;300,00;1;;{ORGNR};Bankkonto\n"
        # Row 7 (idx 5): variant name, same orgnr -> matches Skyhost AS in BOTH preview & commit
        f"{THIS_YEAR}-04-05;Ut;Programvare;Skyhost 4;400,00;1;Skyhost Norge AS;{ORGNR};Bankkonto\n"
        # Row 8 (idx 6): 2400 subledger settlement with blank name & same orgnr -> valid in BOTH
        f"{THIS_YEAR}-04-06;Ut;leverandorgjeld_oppgjor;Oppgjør 2400;250,00;0;;{ORGNR};Bankkonto\n"
        # Row 9 (idx 7): KUNDE with same name/orgnr -> isolated from LEVERANDOR, will_create/created
        f"{THIS_YEAR}-04-07;Inn;Salg med 25 % mva;Salg til Skyhost;1250,00;3;Skyhost AS;"
        f"{ORGNR};Bankkonto\n"
    ).encode()

    # 3a. Preview (create_missing_parties=True)
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("parties.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pbody = prev.json()
    assert pbody["error_count"] == 1
    assert pbody["valid_count"] == 7
    prows = pbody["rows"]
    assert prows[0]["status"] == "error"
    assert prows[1]["party_action"] == "will_create"
    assert prows[1]["party_name"] == "Feil Lev AS"
    assert prows[2]["party_action"] == "will_create"
    assert prows[2]["party_name"] == "Skyhost AS"
    assert prows[3]["party_action"] == "existing"
    assert prows[3]["party_name"] == "Skyhost AS"
    assert prows[4]["party_action"] == "existing"
    assert prows[4]["party_name"] == "Skyhost AS"
    assert prows[5]["party_action"] == "existing"
    assert prows[5]["party_name"] == "Skyhost AS"
    assert prows[6]["status"] == "preview"
    assert prows[6]["party_action"] == "existing"
    assert prows[6]["party_name"] == "Skyhost AS"
    assert prows[7]["party_action"] == "will_create"
    assert prows[7]["party_name"] == "Skyhost AS"

    # 3b. Preview with create_missing_parties=False must NOT plan parties and must fail 2400 row
    prev_no_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll?create_missing_parties=false",
        files={"file": ("parties.csv", csv_data, "text/csv")},
    )
    assert prev_no_create.status_code == 200, prev_no_create.text
    nc_rows = prev_no_create.json()["rows"]
    assert prev_no_create.json()["error_count"] == 2
    assert nc_rows[2]["party_action"] == "none"
    assert nc_rows[4]["party_action"] == "none"
    assert nc_rows[4]["party_name"] is None
    assert nc_rows[6]["status"] == "error"
    assert "2400" in nc_rows[6]["message"]

    # 3c. Commit (create_missing_parties=True) matches preview 1-for-1!
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("parties.csv", csv_data, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    bbody = booked.json()
    assert bbody["error_count"] == 1
    assert bbody["booked_count"] == 7
    brows = bbody["rows"]
    assert [r["party_action"] for r in brows] == [
        "error",
        "created",
        "created",
        "existing",
        "existing",
        "existing",
        "existing",
        "created",
    ]
    assert [r["party_name"] for r in brows[1:]] == [r["party_name"] for r in prows[1:]]

    # Verify exact party count persisted: 2 suppliers (Feil Lev AS, Skyhost AS) + 1 customer.
    parties = client.get(f"/api/v1/companies/{cid}/parties").json()
    assert len(parties) == 3
    suppliers = [p for p in parties if p["party_type"] == "leverandor"]
    customers = [p for p in parties if p["party_type"] == "kunde"]
    assert sorted(p["name"] for p in suppliers) == ["Feil Lev AS", "Skyhost AS"]
    assert [p["name"] for p in customers] == ["Skyhost AS"]
