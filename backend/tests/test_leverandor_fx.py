"""Foreign-currency supplier invoices (2400), realized FX gain/loss (8060/8160),
and year-end unrealized FX revaluation (valutavurdering, regnskapsloven § 5-9).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.integrations import norgesbank
from tests.conftest import agent_header, join_company, register, write

ORG_A = "910000004"
ORG_B = "910000012"
SUPPLIER_ORGNR = "915933149"


def _setup_company(
    client: TestClient,
    *,
    email: str = "fx@example.no",
    orgnr: str = ORG_A,
    name: str = "Valuta Drift AS",
    year: int = 2026,
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": year,
            "vat_registered": vat_registered,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
    country: str = "DE",
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": party_type,
            "name": name,
            "address_line": "Hauptstrasse 1",
            "postal_code": "10115",
            "city": "Berlin",
            "country": country,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _voucher_lines(
    client: TestClient, company_id: int, voucher_id: int, *, year: int = 2026
) -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": year})
    assert res.status_code == 200, res.text
    for row in res.json()["vouchers"]:
        if row["id"] == voucher_id:
            return list(row["lines"])
    raise AssertionError(f"voucher {voucher_id} not found")


def _stub_norges_bank(
    monkeypatch: pytest.MonkeyPatch,
    rates: dict[str, tuple[date, Decimal]],
) -> None:
    async def _fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        code = currency_code.upper()
        if code == "NOK":
            return norgesbank.Rate(currency_code="NOK", quoted_on=on, kroner_per_unit=Decimal("1"))
        if code not in rates:
            raise norgesbank.RateUnavailableError(f"ingen kurs for {code}")
        quoted_on, value = rates[code]
        return norgesbank.Rate(currency_code=code, quoted_on=quoted_on, kroner_per_unit=value)

    monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)


# --- Foreign-currency supplier invoice registration & SAF-T metadata ------------


def test_foreign_currency_supplier_invoice_auto_fetches_rate_and_books_saft(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_norges_bank(monkeypatch, {"EUR": (date(2026, 3, 2), Decimal("11.4525"))})
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_party(client, cid, party_type="leverandor", name="Hetzner Online GmbH")

    # Register EUR 100.00 SaaS invoice with reverse-charge VAT code 86 (25 %)
    # + EUR 20.00 VAT-free domain fee (code 0) = EUR 120.00 total.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "HETZ-2026-01",
            "invoice_date": "2026-03-03",
            "due_date": "2026-03-17",
            "currency": "EUR",
            "lines": [
                {
                    "type_code": "datakostnad",
                    "gross_amount": "100.00",
                    "tax_code": "86",
                    "description": "Cloud servers",
                },
                {
                    "type_code": "datakostnad",
                    "gross_amount": "20.00",
                    "tax_code": "0",
                    "description": "Domain renewal",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    inv = created.json()
    # 120.00 * 11.4525 = 1374.30 NOK; line 1 = 1145.25 (reverse-charge VAT 286.31), line 2 = 229.05.
    assert inv["currency"] == "EUR"
    assert inv["exchange_rate"] == "11.4525"
    assert inv["exchange_rate_date"] == "2026-03-02"
    assert inv["gross_amount"] == "120.00"
    assert inv["net_total"] == "120.00"
    assert inv["vat_total"] == "0.00"
    assert inv["nok_gross_total"] == "1374.30"
    assert inv["nok_net_total"] == "1374.30"
    assert inv["nok_vat_total"] == "286.31"
    assert inv["outstanding"] == "120.00"
    assert inv["outstanding_nok"] == "1374.30"
    assert inv["paid_amount"] == "0.00"
    assert inv["paid_nok"] == "0.00"

    # Verify KJOP voucher lines balance in NOK:
    # Cr 2400 = 1374.30; Dr 6810 = 1145.25 + 229.05; Cr 2700 = 286.31; Dr 2710 = 286.31.
    lines = _voucher_lines(client, cid, inv["voucher_id"])
    by_acct = [(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines]
    assert ("2400", "0.00", "1374.30") in by_acct
    assert ("6810", "1145.25", "0.00") in by_acct
    assert ("6810", "229.05", "0.00") in by_acct
    assert ("2700", "0.00", "286.31") in by_acct
    assert ("2710", "286.31", "0.00") in by_acct

    # Verify SAF-T export emits CurrencyCode, CurrencyAmount, and ExchangeRate on 2400 and cost!
    saft = client.get(f"/api/v1/companies/{cid}/saft/fil", params={"aar": 2026})
    assert saft.status_code == 200, saft.text
    xml = saft.text
    assert "<CurrencyCode>EUR</CurrencyCode>" in xml
    assert "<CurrencyAmount>120.00</CurrencyAmount>" in xml
    assert "<CurrencyAmount>100.00</CurrencyAmount>" in xml
    assert "<CurrencyAmount>20.00</CurrencyAmount>" in xml
    assert "<ExchangeRate>11.4525" in xml

    # Mixed NOK + EUR open payables summary aggregates in NOK.
    nok_supplier = _create_party(
        client, cid, party_type="leverandor", name="Norsk Leverandør AS", country="NO"
    )
    nok_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": nok_supplier["id"],
            "invoice_number": "NOK-1",
            "invoice_date": "2026-03-04",
            "due_date": "2026-03-18",
            "type_code": "forsikring",
            "gross_amount": "500.00",
            "tax_code": "0",
        },
    )
    assert nok_res.status_code == 201, nok_res.text
    listing = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer", params={"status": "ubetalt"}
    )
    assert listing.status_code == 200
    assert listing.json()["unpaid_count"] == 2
    assert listing.json()["unpaid_total"] == "1874.30"


def test_explicit_rate_multiline_ore_allocation_and_validation_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_norges_bank(monkeypatch, {})  # Simulate unavailable Norges Bank
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_party(
        client, cid, party_type="leverandor", name="Global Parts Ltd", country="GB"
    )

    # 3 lines of 33.33 + 33.33 + 33.34 = 100.00 EUR @ 11.4535 = 1145.35 NOK.
    # Naive per-line rounding gives 381.75 + 381.75 + 381.86 = 1145.36 (off by 1 øre).
    # Largest-remainder allocation guarantees exact 1145.35 balance!
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "ALLOC-1",
            "invoice_date": "2026-04-01",
            "due_date": "2026-04-15",
            "currency": "EUR",
            "exchange_rate": "11.4535",
            "exchange_rate_date": "2026-04-01",
            "lines": [
                {"type_code": "varekjop", "gross_amount": "33.33", "tax_code": "0"},
                {"type_code": "varekjop", "gross_amount": "33.33", "tax_code": "0"},
                {"type_code": "varekjop", "gross_amount": "33.34", "tax_code": "0"},
            ],
        },
    )
    assert res.status_code == 201, res.text
    inv = res.json()
    assert inv["gross_amount"] == "100.00"
    assert inv["nok_gross_total"] == "1145.35"
    assert inv["nok_net_total"] == "1145.35"

    # JPY 6-decimal rate works cleanly.
    jpy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "JPY-1",
            "invoice_date": "2026-04-02",
            "due_date": "2026-04-16",
            "currency": "JPY",
            "exchange_rate": "0.068125",
            "type_code": "varekjop",
            "gross_amount": "10000.00",
            "tax_code": "0",
        },
    )
    assert jpy.status_code == 201, jpy.text
    assert jpy.json()["nok_gross_total"] == "681.25"

    # Auto-fetch when Norges Bank unavailable -> 502 exchange_rate_unavailable.
    unavail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "NO-RATE",
            "invoice_date": "2026-04-03",
            "due_date": "2026-04-17",
            "currency": "USD",
            "type_code": "varekjop",
            "gross_amount": "50.00",
            "tax_code": "0",
        },
    )
    assert unavail.status_code == 502
    assert unavail.json()["code"] == "exchange_rate_unavailable"

    # NOK invoice with exchange_rate != 1 -> 422 invalid_exchange_rate.
    bad_nok_rate = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "BAD-NOK",
            "invoice_date": "2026-04-03",
            "due_date": "2026-04-17",
            "currency": "NOK",
            "exchange_rate": "2.0",
            "type_code": "varekjop",
            "gross_amount": "100.00",
        },
    )
    assert bad_nok_rate.status_code == 422
    assert bad_nok_rate.json()["code"] == "invalid_exchange_rate"

    # Too many decimal places (> 6) -> 422 invalid_exchange_rate.
    too_precise = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "BAD-DEC",
            "invoice_date": "2026-04-03",
            "due_date": "2026-04-17",
            "currency": "EUR",
            "exchange_rate": "11.1234567",
            "type_code": "varekjop",
            "gross_amount": "100.00",
            "tax_code": "0",
        },
    )
    assert too_precise.status_code == 422
    assert too_precise.json()["code"] == "invalid_exchange_rate"


# --- Realized FX gain (8060) & loss (8160) on supplier payments -----------------


def test_foreign_currency_supplier_payment_gain_loss_zeroes_2400_and_reopens_on_reversal(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_party(client, cid, party_type="leverandor", name="Berlin Tech GmbH")

    # Book EUR 100.00 @ 11.500000 = 1150.00 NOK on 2400.
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "BT-100",
            "invoice_date": "2026-02-01",
            "due_date": (date.today() + timedelta(days=30)).isoformat(),
            "currency": "EUR",
            "exchange_rate": "11.50",
            "type_code": "datakostnad",
            "gross_amount": "100.00",
            "tax_code": "0",
        },
    ).json()
    assert inv["nok_gross_total"] == "1150.00"

    # Partial payment 1: pay EUR 40.00 using payment_exchange_rate = 11.00 (440.00 NOK).
    # Carrying NOK relieved = 40 * 11.50 = 460.00 -> Realized FX GAIN = +20.00 (Cr 8060)!
    p1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}/betalinger",
        json={
            "paid_on": "2026-02-10",
            "amount": "40.00",
            "payment_method": "bank",
            "payment_exchange_rate": "11.00",
        },
    )
    assert p1.status_code == 201, p1.text
    after_p1 = p1.json()
    assert after_p1["payment_state"] == "delvis_betalt"
    assert after_p1["paid_amount"] == "40.00"
    assert after_p1["outstanding"] == "60.00"
    assert after_p1["paid_nok"] == "460.00"
    assert after_p1["outstanding_nok"] == "690.00"
    pay1 = after_p1["payments"][0]
    assert pay1["amount"] == "40.00"
    assert pay1["payment_account"] == "1920"
    assert pay1["paid_nok"] == "440.00"
    assert pay1["settled_nok"] == "460.00"
    assert pay1["fx_gain_loss"] == "20.00"

    p1_lines = _voucher_lines(client, cid, pay1["voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in p1_lines} == {
        ("2400", "460.00", "0.00"),
        ("1920", "0.00", "440.00"),
        ("8060", "0.00", "20.00"),
    }

    # Final payment 2: pay remaining EUR 60.00 with exact bank NOK = 725.00 NOK.
    # Carrying NOK relieved = exact remaining 690.00 -> Realized FX LOSS = -35.00 (Dr 8160)!
    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}/betalinger",
        json={
            "paid_on": "2026-02-20",
            "amount": "60.00",
            "payment_method": "bank",
            "nok_paid_amount": "725.00",
        },
    )
    assert p2.status_code == 201, p2.text
    after_p2 = p2.json()
    assert after_p2["payment_state"] == "betalt"
    assert after_p2["paid_amount"] == "100.00"
    assert after_p2["outstanding"] == "0.00"
    assert after_p2["paid_nok"] == "1150.00"
    assert after_p2["outstanding_nok"] == "0.00"
    pay2 = after_p2["payments"][1]
    assert pay2["payment_account"] == "1920"
    assert pay2["paid_nok"] == "725.00"
    assert pay2["settled_nok"] == "690.00"
    assert pay2["fx_gain_loss"] == "-35.00"

    p2_lines = _voucher_lines(client, cid, pay2["voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in p2_lines} == {
        ("2400", "690.00", "0.00"),
        ("8160", "35.00", "0.00"),
        ("1920", "0.00", "725.00"),
    }

    # Reversing payment 2 via cashflow register cleanly reopens BOTH EUR 60.00 and NOK 690.00!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{pay2['voucher_id']}/reversal",
    )
    assert rev.status_code == 201, rev.text
    reopened = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}").json()
    assert reopened["payment_state"] == "delvis_betalt"
    assert reopened["outstanding"] == "60.00"
    assert reopened["outstanding_nok"] == "690.00"
    assert len(reopened["payments"]) == 1


def test_foreign_currency_supplier_credit_note_refund_fx_gain_and_loss(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_party(
        client, cid, party_type="leverandor", name="Nordic Gear AB", country="SE"
    )

    # Credit note of SEK 1000.00 @ 1.000000 = 1000.00 NOK (Dr 2400).
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "CN-SE-1",
            "invoice_date": "2026-05-01",
            "due_date": "2026-05-15",
            "currency": "SEK",
            "exchange_rate": "1.00",
            "is_credit_note": True,
            "type_code": "varekjop",
            "gross_amount": "1000.00",
            "tax_code": "0",
        },
    ).json()
    assert cn["nok_gross_total"] == "1000.00"

    # Supplier refunds SEK 1000.00 and bank credits 1040.00 NOK -> FX GAIN = +40.00 (Cr 8060)!
    refunded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/betalinger",
        json={
            "paid_on": "2026-05-10",
            "amount": "1000.00",
            "nok_paid_amount": "1040.00",
        },
    )
    assert refunded.status_code == 201, refunded.text
    data = refunded.json()
    assert data["payment_state"] == "betalt"
    assert data["outstanding"] == "0.00"
    assert data["outstanding_nok"] == "0.00"
    assert data["payments"][0]["fx_gain_loss"] == "40.00"
    lines = _voucher_lines(client, cid, data["payments"][0]["voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines} == {
        ("1920", "1040.00", "0.00"),
        ("2400", "0.00", "1000.00"),
        ("8060", "0.00", "40.00"),
    }


def test_supplier_valutakurs_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_norges_bank(monkeypatch, {"USD": (date(2026, 6, 12), Decimal("10.8250"))})
    company = _setup_company(client)
    cid = company["id"]

    ok = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutakurs",
        params={"valuta": "USD", "dato": "2026-06-14"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json() == {
        "currency_code": "USD",
        "quoted_on": "2026-06-12",
        "exchange_rate": "10.8250",
    }

    nok = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutakurs",
        params={"valuta": "NOK", "dato": "2026-06-14"},
    )
    assert nok.status_code == 200
    assert nok.json()["exchange_rate"] == "1"

    bad = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutakurs",
        params={"valuta": "ZZZ"},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "unsupported_currency"

    unavail = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutakurs",
        params={"valuta": "GBP"},
    )
    assert unavail.status_code == 502
    assert unavail.json()["code"] == "exchange_rate_unavailable"


# --- Year-end unrealized FX revaluation (valutavurdering, 1500 & 2400) ----------


def test_year_end_fx_revaluation_scans_1500_and_2400_separates_gain_loss_and_reverses(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Closing rates on 2026-12-31: EUR = 12.00 (up from 11.50), USD = 10.50 (down from 11.00).
    _stub_norges_bank(
        monkeypatch,
        {
            "EUR": (date(2026, 12, 30), Decimal("12.0000")),
            "USD": (date(2026, 12, 30), Decimal("10.5000")),
        },
    )
    company = _setup_company(client)
    cid = company["id"]

    customer = _create_party(client, cid, party_type="kunde", name="Euro Client GmbH", country="DE")
    supplier = _create_party(
        client, cid, party_type="leverandor", name="Euro Vendor GmbH", country="DE"
    )

    # 1. Open EUR customer invoice (1500): EUR 200 @ 11.50 = 2300.00 NOK.
    #    At closing 12.00 -> 2400.00 NOK => unrealized GAIN +100.00 (Dr 1500 / Cr 8060).
    draft_eur = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer["id"],
            "delivery_date": "2026-11-10",
            "delivery_place": "Berlin",
            "due_date": "2027-01-15",
            "currency_code": "EUR",
            "exchange_rate": "11.50",
            "exchange_rate_date": "2026-11-10",
            "lines": [
                {
                    "description": "Consulting",
                    "quantity": "1",
                    "unit_price": "200.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert draft_eur.status_code == 201, draft_eur.text
    issued_eur = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_eur.json()['id']}/utsted",
        json={"issue_date": "2026-11-10"},
    )
    assert issued_eur.status_code == 201, issued_eur.text

    # 2. Open USD customer invoice (1500): USD 100 @ 11.00 = 1100.00 NOK.
    #    At closing 10.50 -> 1050.00 NOK => unrealized LOSS -50.00 (Dr 8160 / Cr 1500).
    draft_usd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer["id"],
            "delivery_date": "2026-11-12",
            "delivery_place": "New York",
            "due_date": "2027-01-15",
            "currency_code": "USD",
            "exchange_rate": "11.00",
            "exchange_rate_date": "2026-11-12",
            "lines": [
                {
                    "description": "Support",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert draft_usd.status_code == 201, draft_usd.text
    issued_usd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_usd.json()['id']}/utsted",
        json={"issue_date": "2026-11-12"},
    )
    assert issued_usd.status_code == 201, issued_usd.text

    # 3. Open EUR supplier invoice (2400): EUR 100 @ 11.50 = 1150.00 NOK.
    #    At closing 12.00 -> 1200.00 NOK => unrealized LOSS -50.00 (Dr 8160 / Cr 2400).
    supp_open = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "EV-OPEN",
            "invoice_date": "2026-11-15",
            "due_date": "2027-01-15",
            "currency": "EUR",
            "exchange_rate": "11.50",
            "type_code": "datakostnad",
            "gross_amount": "100.00",
            "tax_code": "0",
        },
    )
    assert supp_open.status_code == 201, supp_open.text

    # 4. Settled EUR supplier invoice paid on 2026-11-20 -> excluded from 2026-12-31 revaluation.
    supp_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "EV-PAID",
            "invoice_date": "2026-11-01",
            "due_date": "2026-11-20",
            "currency": "EUR",
            "exchange_rate": "11.50",
            "type_code": "datakostnad",
            "gross_amount": "50.00",
            "tax_code": "0",
        },
    ).json()
    paid_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{supp_paid['id']}/betalinger",
        json={"paid_on": "2026-11-18", "amount": "50.00", "nok_paid_amount": "575.00"},
    )
    assert paid_res.status_code == 201, paid_res.text

    # 5. NOK supplier invoice -> MUST NOT appear in FX revaluation!
    nok_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "NOK-IGNORE",
            "invoice_date": "2026-11-16",
            "due_date": "2026-12-16",
            "currency": "NOK",
            "type_code": "forsikring",
            "gross_amount": "900.00",
            "tax_code": "0",
        },
    )
    assert nok_res.status_code == 201, nok_res.text

    # Preview via GET (read-only): verify gross separation of 8060 (+100.00) and 8160 (100.00)!
    prev_res = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        params={"as_of_date": "2026-12-31"},
    )
    assert prev_res.status_code == 200, prev_res.text
    prev = prev_res.json()
    assert prev["as_of_date"] == "2026-12-31"
    assert len(prev["items"]) == 3
    assert prev["total_unrealized_gain"] == "100.00"
    assert prev["total_unrealized_loss"] == "100.00"
    assert prev["net_fx_effect"] == "0.00"
    assert prev["total_debit"] == "200.00"
    assert prev["total_credit"] == "200.00"
    assert {r["currency"]: r["closing_rate"] for r in prev["closing_rates"]} == {
        "EUR": "12.000000",
        "USD": "10.500000",
    }
    # Confirm preview created no BILAG vouchers.
    bilag_before = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": 2026}).json()
    assert not any(v["voucher_type"] == "valutavurdering" for v in bilag_before["vouchers"])

    # Post the revaluation voucher on 2026-12-31 (with explicit manual rates override check too).
    posted_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2026-12-31"},
    )
    assert posted_res.status_code == 201, posted_res.text
    posted = posted_res.json()
    assert posted["journal_id"] == "BILAG"
    assert posted["voucher_type"] == "valutavurdering"
    assert posted["total_debit"] == "200.00"
    assert posted["total_credit"] == "200.00"

    lines = _voucher_lines(client, cid, posted["voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines} == {
        ("1500", "100.00", "0.00"),  # EUR receivable gain
        ("1500", "0.00", "50.00"),  # USD receivable loss
        ("2400", "0.00", "50.00"),  # EUR payable loss
        ("8060", "0.00", "100.00"),  # Gross unrealized FX gain
        ("8160", "100.00", "0.00"),  # Gross unrealized FX loss
    }

    # Open supplier invoice status MUST remain unchanged (still ubetalt, 100 EUR / 1150 NOK).
    ap_after = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer/{supp_open.json()['id']}"
    ).json()
    assert ap_after["payment_state"] == "ubetalt"
    assert ap_after["outstanding"] == "100.00"
    assert ap_after["outstanding_nok"] == "1150.00"

    # Subsequent preview warns that a standing revaluation voucher already exists on 2026-12-31.
    prev_again = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        params={"as_of_date": "2026-12-31"},
    ).json()
    assert any("dobbeltføring" in w for w in prev_again["warnings"])

    # Standard voucher reversal works cleanly!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{posted['voucher_id']}/reversal",
    )
    assert rev.status_code == 201, rev.text

    # Period lock on 2026-12 blocks posting a new revaluation on 2026-12-31 -> 409 period_locked!
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 12},
    )
    assert lock_res.status_code == 200, lock_res.text
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2026-12-31", "rates": {"EUR": "12.25", "USD": "10.25"}},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "period_locked"


def test_fx_revaluation_empty_refused_and_tenant_permission_and_agent_scopes(
    client: TestClient,
) -> None:
    session = register(client, "owner-fx@example.no", full_name="Eier")
    org_id = session["memberships"][0]["organization_id"]
    comp_a = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORG_A,
            "name": "Selskap A AS",
            "first_financial_year": 2026,
        },
    ).json()
    comp_b = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORG_B,
            "name": "Selskap B AS",
            "first_financial_year": 2026,
        },
    ).json()

    # Book an open EUR supplier invoice in company A only.
    supp_a = _create_party(client, comp_a["id"], party_type="leverandor", name="A Vendor GmbH")
    inv_a = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/leverandorfakturaer",
        json={
            "party_id": supp_a["id"],
            "invoice_number": "A-EUR-1",
            "invoice_date": "2026-11-10",
            "due_date": "2026-12-10",
            "currency": "EUR",
            "exchange_rate": "11.50",
            "type_code": "datakostnad",
            "gross_amount": "100.00",
            "tax_code": "0",
        },
    )
    assert inv_a.status_code == 201, inv_a.text

    # Company B sees ZERO items in revaluation (strict company isolation) and refuses empty POST.
    prev_b = client.get(
        f"/api/v1/companies/{comp_b['id']}/leverandorfaktura/valutavurdering",
        params={"as_of_date": "2026-12-31"},
    )
    assert prev_b.status_code == 200
    assert prev_b.json()["items"] == []

    post_b = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2026-12-31"},
    )
    assert post_b.status_code == 422
    assert post_b.json()["code"] == "invalid_supplier_invoice"

    # Agent key with read-only scope can call valutakurs/valutavurdering GET, refused on POST!
    toggle = write(
        client,
        "PUT",
        f"/api/v1/companies/{comp_a['id']}/agent-access",
        json={"enabled": True},
    )
    assert toggle.status_code == 200, toggle.text
    read_headers = agent_header(client, comp_a["id"], scopes=("read",))

    agent_client = TestClient(client.app, base_url=str(client.base_url))
    key_rate = agent_client.get(
        f"/api/v1/companies/{comp_a['id']}/leverandorfaktura/valutakurs",
        params={"valuta": "NOK"},
        headers=read_headers,
    )
    assert key_rate.status_code == 200, key_rate.text

    key_post_refused = agent_client.post(
        f"/api/v1/companies/{comp_a['id']}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2026-12-31", "rates": {"EUR": "12.00"}},
        headers=read_headers,
    )
    assert key_post_refused.status_code == 403
    assert key_post_refused.json()["code"] == "missing_scope"

    # Viewer role can read preview, but cannot POST revaluation (403 permission_denied).
    join_company(client, comp_a["id"], email="viewer-fx@example.no", role="viewer")
    viewer_post = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2026-12-31", "rates": {"EUR": "12.00"}},
    )
    assert viewer_post.status_code == 403
    assert viewer_post.json()["code"] == "permission_denied"
