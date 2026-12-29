"""Regression tests for be-ledger-cashflow pass 5 audit fixes.

Covers:
- Live cross-part handoff from be-ledger-core pass 2: ``_label_for`` maps
  ``TAX_SETTLEMENT_VOUCHER_TYPE`` (``"skatteoppgjor"``) to ``"Skatteoppgjør"``
  so bank-settled tax settlement vouchers carry ``type_label="Skatteoppgjør"``
  in ``GET /cashflow/summary`` (``by_type``) and ``POST /cashflow/{id}/reversal``.
- Bulk cash-flow import refusal for ``refusjon_mva_innforsel`` on an unregistered
  company uses ``entry.books_as`` (purchase side) instead of ``entry.direction``
  (money in), so it never tells an unregistered importer to book an import-VAT
  refund as taxable sales («Salg uten mva» on 3100), and translates cleanly in EN.
- Bulk cash-flow CSV delimiter detection probes ``_EXPECTED_HEADERS`` across the
  header-discovery window so semicolon/tab/comma CSVs preceded by 1-column prose
  banners containing commas or semicolons (including Myntos's own template banner
  text) parse cleanly instead of failing with 422 missing headers.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.api.v1.cashflow.helpers import _label_for
from myntos.domain.ledger.cashflow_import.parsing import _extract_rows_with_numbers
from myntos.domain.ledger.chart import TAX_SETTLEMENT_VOUCHER_TYPE
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass5 AS",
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


# --- 1. TAX_SETTLEMENT_VOUCHER_TYPE ("skatteoppgjor") label in summary & reversal ---


def test_skatteoppgjor_voucher_label_in_helper_summary_and_reversal(client: TestClient) -> None:
    assert _label_for(TAX_SETTLEMENT_VOUCHER_TYPE) == "Skatteoppgjør"

    cid = _setup_company(client, email="p5-skatteoppgjor-label@example.no")["id"]
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
        json={
            "income_year": THIS_YEAR,
            "settlement_date": f"{THIS_YEAR}-10-15",
            "assessed_tax": "5000.00",
            "advance_tax_paid": "0.00",
            "provision_booked": "0.00",
            "book_bank_settlement": True,
        },
    )
    assert booked.status_code == 201, booked.text
    voucher_id = booked.json()["voucher_id"]

    summary = client.get(
        f"/api/v1/companies/{cid}/cashflow/summary",
        params={"financial_year": THIS_YEAR},
    )
    assert summary.status_code == 200, summary.text
    by_type = {item["type_code"]: item for item in summary.json()["by_type"]}
    assert TAX_SETTLEMENT_VOUCHER_TYPE in by_type
    assert by_type[TAX_SETTLEMENT_VOUCHER_TYPE]["type_label"] == "Skatteoppgjør"

    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev.status_code == 201, rev.text
    rev_body = rev.json()
    assert rev_body["type_code"] == TAX_SETTLEMENT_VOUCHER_TYPE
    assert rev_body["type_label"] == "Skatteoppgjør"


# --- 2. Unregistered refusjon_mva_innforsel never advises «Salg uten mva» -----------


def test_unregistered_refusjon_mva_innforsel_refusal_never_advises_sales_category(
    client: TestClient,
) -> None:
    cid = _setup_company(
        client,
        email="p5-refusjon-toll@example.no",
        vat_registered=False,
    )["id"]
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-04-10;Inn;refusjon_mva_innforsel;Refusjon tollpass;1000,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-11;Inn;Refusjon: mva betalt ved innførsel (tollpass);"
        "Refusjon tollpass 2;500,00;0;Bankkonto\n"
    ).encode()

    prev_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("toll-ref.csv", csv_data, "text/csv")},
    )
    assert prev_nb.status_code == 200, prev_nb.text
    body_nb = prev_nb.json()
    assert body_nb["error_count"] == 2
    for row in body_nb["rows"]:
        assert row["status"] == "error"
        assert "Salg uten mva" not in row["message"]
        assert "varekjøp eller vanlig kostnad med mva-kode 0" in row["message"]

    prev_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        headers={"Accept-Language": "en"},
        files={"file": ("toll-ref.csv", csv_data, "text/csv")},
    )
    assert prev_en.status_code == 200, prev_en.text
    for row in prev_en.json()["rows"]:
        assert row["status"] == "error"
        assert "Sales without VAT" not in row["message"]
        assert "VAT code 0" in row["message"]


# --- 3. CSV delimiter detection with prose banners containing commas/semicolons -----


def test_csv_delimiter_detection_handles_prose_banners_with_commas_or_semicolons(
    client: TestClient,
) -> None:
    # Semicolon CSV preceded by Myntos's own template banner (commas, no semicolons)
    semi_csv = (
        "Myntos importmal for Inn og ut. Ikke endre, flytt eller slett kolonneoverskriftene "
        "i rad 3, ellers kan importen feile.\n"
        "Dato: ÅÅÅÅ-MM-DD. Retning: Inn eller Ut. Beløp: inkl. mva, med komma.\n"
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-05-01;Ut;Programvare;Skyhosting;1 250,00;1;Bankkonto\n"
    ).encode()
    headers, rows = _extract_rows_with_numbers(semi_csv)
    assert "dato" in headers
    assert len(rows) == 1
    assert rows[0][0] == 4
    assert rows[0][1]["belop_inkl_mva"] == "1 250,00"

    # Comma CSV preceded by a 1-column banner containing semicolons
    comma_csv = (
        "Exported from spreadsheet; Q2 summary; reviewed\n"
        "Date,Direction,Category,Description,Amount incl. VAT,VAT code,Payment method\n"
        f"{THIS_YEAR}-05-02,Out,Software and IT expenses,Cloud bill,500.00,1,Bank\n"
    ).encode()
    c_headers, c_rows = _extract_rows_with_numbers(comma_csv)
    assert "date" in c_headers
    assert len(c_rows) == 1
    assert c_rows[0][0] == 3

    # Tab CSV preceded by leading blank lines and a banner with commas & semicolons
    tab_csv = (
        "\n\n\n"
        "Eksport, mai; 2026\n"
        "Dato\tRetning\tKategori\tBeskrivelse\tBeløp inkl. mva\tMVA-kode\tBetalt via\n"
        f"{THIS_YEAR}-05-03\tUt\tKontorrekvisita\tPapir\t250,00\t1\tBankkonto\n"
    ).encode()
    t_headers, t_rows = _extract_rows_with_numbers(tab_csv)
    assert "dato" in t_headers
    assert len(t_rows) == 1
    assert t_rows[0][0] == 6

    # End-to-end API preview with the bannered semicolon CSV
    cid = _setup_company(client, email="p5-csv-banner@example.no")["id"]
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("banner.csv", semi_csv, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    body = prev.json()
    assert body["valid_count"] == 1
    assert body["error_count"] == 0
    assert Decimal(body["rows"][0]["gross_amount"]) == Decimal("1250.00")
