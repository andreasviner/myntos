"""Regression tests for be-ledger-cashflow pass 4 audit fixes.

Covers:
- Bulk cash-flow import rejecting foreign currency amounts ($, €, £, USD, EUR, GBP, SEK, DKK)
  instead of silently stripping currency symbols and booking 1:1 as NOK
- Bulk cash-flow import rejecting foreign VAT/org prefixes and corrupted orgnr strings
  (e.g. "DE 910 000 004", "SE910000004", "abc910000004xyz") while still accepting valid
  Norwegian orgnr spellings ("910 000 004", "NO 910 000 004 MVA")
- Bulk cash-flow import header discovery when 1..14 leading blank rows precede a 2-row banner
  and column headers (exact 1-based row numbers preserved)
- Autopost rule schemas accepting formatted Norwegian VAT orgnr ("NO 915 933 149 MVA", 18 chars)
  while rejecting malformed/bad-check-digit orgnr immediately with 422 (including at the
  agent approval gate instead of queueing doomed 202 approval cards)
- English Excel import template translating every standard SAF-T VAT code on Sheet 3
  (including codes 12, 32, and 51) without leaking Norwegian descriptions
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.domain.ledger.cashflow_import.parsing import _extract_from_row_iter, _parse_money
from myntos.saft.xlsx_reader import read_xlsx
from tests.conftest import agent_header, register, write
from tests.test_autopost import SUPPLIER_VAT_ORGNR
from tests.test_cashflow_api import THIS_YEAR

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass4 AS",
    organisation_form: str = "AS",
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
            "first_financial_year": THIS_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Bulk import rejects foreign currency strings instead of booking 1:1 NOK -----


def test_cashflow_import_rejects_foreign_currencies_and_accepts_nok_spellings(
    client: TestClient,
) -> None:
    # Valid Norwegian spellings still parse to exact Decimal øre.
    assert _parse_money("1 250,00") == Decimal("1250.00")
    assert _parse_money("1 250,00 kr") == Decimal("1250.00")
    assert _parse_money("kr. 50") == Decimal("50.00")
    assert _parse_money("NOK 500,00") == Decimal("500.00")
    assert _parse_money("-NOK 100,00") == Decimal("-100.00")
    assert _parse_money("(kr 250,00)") == Decimal("-250.00")

    # Foreign currency symbols & ISO codes must NEVER silently strip to NOK!
    for foreign in (
        "$100.00",
        "100.00 USD",
        "USD 100",
        "€250,00",
        "250 EUR",
        "£80.00",
        "80 GBP",
        "1000 SEK",
        "500 DKK",
        "($100.00)",
        "-€50,00",
    ):
        assert _parse_money(foreign) is None, f"Foreign currency should be rejected: {foreign!r}"

    cid = _setup_company(client, email="p4-fx-money@example.no")["id"]
    csv_data = (
        "Date,Direction,Category,Description,Amount incl. VAT,VAT code,VAT amount,Payment method\n"
        f"{THIS_YEAR}-04-01,Out,Software and IT expenses,USD bill,$100.00,0,,Bank\n"
        f"{THIS_YEAR}-04-02,Out,Software and IT expenses,EUR bill,250 EUR,0,,Bank\n"
        f"{THIS_YEAR}-04-03,Out,Software and IT expenses,SEK bill,1000 SEK,0,,Bank\n"
        f"{THIS_YEAR}-04-04,Out,Software and IT expenses,EUR VAT,1000.00,1,€200,Bank\n"
        f"{THIS_YEAR}-04-05,Out,Software and IT expenses,NOK bill,NOK 1250.00,1,,Bank\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("fx.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    body = prev.json()
    assert body["valid_count"] == 1
    assert body["error_count"] == 4
    rows = body["rows"]
    assert all(rows[i]["status"] == "error" for i in range(4))
    assert rows[4]["status"] == "preview"
    assert Decimal(rows[4]["gross_amount"]) == Decimal("1250.00")


# --- 2. Bulk import rejects foreign/corrupted orgnr prefixes ------------------------


def test_cashflow_import_rejects_foreign_orgnr_prefixes_and_accepts_norwegian_mva_format(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p4-orgnr@example.no")["id"]
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Orgnr;Betalt via\n"
        f"{THIS_YEAR}-04-01;Ut;Programvare;Tysk leverandør;500,00;0;GmbH;DE {ORGNR};Bankkonto\n"
        f"{THIS_YEAR}-04-02;Ut;Programvare;Svensk leverandør;500,00;0;AB;SE{ORGNR};Bankkonto\n"
        f"{THIS_YEAR}-04-03;Ut;Programvare;Støy i orgnr;500,00;0;Junk AS;abc{ORGNR}xyz;Bankkonto\n"
        f"{THIS_YEAR}-04-04;Ut;Programvare;Norsk MVA-format;500,00;1;"
        "Norsk Leverandør AS;NO 915 933 149 MVA;Bankkonto\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("orgnr.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    body = prev.json()
    assert body["valid_count"] == 1
    assert body["error_count"] == 3
    for idx in range(3):
        assert body["rows"][idx]["status"] == "error"
        assert "ugyldig organisasjonsnummer" in body["rows"][idx]["message"]
    assert body["rows"][3]["status"] == "preview"


# --- 3. Header discovery after 1..14 leading blank rows + banner --------------------


def test_extract_from_row_iter_finds_header_after_13_leading_blanks_and_banner() -> None:
    rows = [[""] for _ in range(13)] + [
        ["Importmal for Inn og ut"],
        ["Tips: ikke endre kolonneoverskriftene"],
        ["Dato", "Retning", "Kategori", "Beløp inkl. mva"],
        [f"{THIS_YEAR}-05-01", "Ut", "Varekjøp", "500,00"],
    ]
    headers, parsed = _extract_from_row_iter(rows)
    assert "dato" in headers
    assert len(parsed) == 1
    assert parsed[0][0] == 17


# --- 4. Autopost rule supplier_orgnr formatting & agent approval gate ---------------


def test_autopost_rule_supplier_orgnr_accepts_mva_format_and_rejects_bad_orgnr_at_gate(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p4-ap-orgnr@example.no")["id"]
    formatted = (
        f"NO {SUPPLIER_VAT_ORGNR[:3]} {SUPPLIER_VAT_ORGNR[3:6]} {SUPPLIER_VAT_ORGNR[6:]} MVA"
    )
    assert len(formatted) == 18

    # Creating a rule with an 18-char formatted Norwegian VAT orgnr succeeds and normalises it.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_orgnr": formatted,
            "account_number": "6810",
            "tax_code": "1",
        },
    )
    assert created.status_code == 201, created.text
    rule_id = created.json()["id"]
    assert created.json()["supplier_orgnr"] == SUPPLIER_VAT_ORGNR

    # Patching with a formatted Norwegian VAT orgnr also succeeds and normalises cleanly.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
        json={"supplier_orgnr": f"NO {ORGNR[:3]} {ORGNR[3:6]} {ORGNR[6:]} MVA"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["supplier_orgnr"] == ORGNR

    # Agent key with write scope (always_approve=True) must get immediate 422 (NOT 202
    # approval_pending) for malformed or invalid check-digit supplier_orgnr on POST and PATCH.
    hdr = agent_header(client, cid, scopes=("read", "write"))
    for bad_orgnr in ("123456789", "not-an-orgnr", "DE 910 000 004", "910000005"):
        res_post = client.post(
            f"/api/v1/companies/{cid}/autopost/regler",
            headers=hdr,
            json={"supplier_orgnr": bad_orgnr, "account_number": "6800", "tax_code": "1"},
        )
        assert res_post.status_code == 422, (
            f"POST should reject bad orgnr {bad_orgnr!r} immediately: {res_post.text}"
        )
        res_patch = client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json={"supplier_orgnr": bad_orgnr},
        )
        assert res_patch.status_code == 422, (
            f"PATCH should reject bad orgnr {bad_orgnr!r} immediately: {res_patch.text}"
        )


# --- 5. English Excel template translates all standard VAT codes (12, 32, 51) -------


def test_english_excel_template_translates_all_vat_code_descriptions(client: TestClient) -> None:
    cid = _setup_company(client, email="p4-en-vat-tpl@example.no", vat_registered=True)["id"]
    res = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx", params={"lang": "en"})
    assert res.status_code == 200, res.text
    sheets = read_xlsx(res.content)
    vat_sheet = {row[0]: row[3] for row in sheets[2].rows[1:]}

    assert vat_sheet["12"] == "Input VAT, purchase of fish and marine resources (11.11%)"
    assert vat_sheet["32"] == "Output VAT, sale of fish and marine resources (11.11%)"
    assert vat_sheet["51"] == "Sales of emissions allowances and gold to businesses (0%)"
    # No Norwegian leak across the entire VAT codes sheet.
    joined = " ".join(vat_sheet.values()).lower()
    for nb_word in ("inngående", "utgående", "næringsdrivende", "klimakvoter", "kjøp av fisk"):
        assert nb_word not in joined
