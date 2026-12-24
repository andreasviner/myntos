"""End-to-end tests for Tier 3 #28 (foreign-currency invoicing, Norges Bank rates,
§ 5-1-1 nr. 6 NOK VAT restatement, IBAN/BIC, SAF-T FX export, and agio/disagio
8060/8160 settlement) and Tier 1 #6 kundereskontro gaps (overpayments to 2900
and credit-note refunds).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from myntos.domain.faktura import compliance, ehf, pdf
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.ledger.bankkonto import (
    format_iban,
    validate_bic,
    validate_iban,
)
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.integrations import norgesbank
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_faktura_domain import make_document
from tests.test_faktura_pdf import XREF_ENTRY, content_streams

SAFT_XSD = (
    Path(__file__).parent / "fixtures" / "saft" / "Norwegian_SAF-T_Financial_Schema_v_1.30.xsd"
)


def _check_xref(raw: bytes) -> None:
    assert raw.startswith(b"%PDF-1.4")
    startxref = int(raw.rsplit(b"startxref", maxsplit=1)[1].split(b"%%EOF")[0].strip())
    assert raw[startxref : startxref + 4] == b"xref"
    entries = XREF_ENTRY.findall(raw[startxref:])
    assert entries[0][2] == b"f"
    for number, (offset, _generation, kind) in enumerate(entries[1:], start=1):
        assert kind == b"n"
        assert raw[int(offset) :].startswith(b"%d 0 obj" % number), f"object {number}"


def _stream_text(raw: bytes) -> str:
    text = content_streams(raw).decode("cp1252", errors="replace")
    return text.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")


def _today_iso() -> str:
    return date.today().isoformat()


def _voucher_lines(client: TestClient, company_id: int, voucher_id: int) -> list[dict[str, Any]]:
    resp = client.get(
        f"/api/v1/companies/{company_id}/bilag",
        params={"aar": date.today().year},
    )
    assert resp.status_code == 200, resp.text
    for voucher in resp.json()["vouchers"]:
        if voucher["id"] == voucher_id:
            lines: list[dict[str, Any]] = voucher["lines"]
            return lines
    raise AssertionError(f"Voucher {voucher_id} not found in bilag listing")


def _create_customer(client: TestClient, company_id: int, name: str = "Berlin GmbH") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "address_line": "Friedrichstrasse 10",
            "postal_code": "10117",
            "city": "Berlin",
            "country": "DE",
        },
    )
    assert resp.status_code == 201, resp.text
    party_id: int = resp.json()["id"]
    return party_id


# --- IBAN and BIC validation & snapshotting -------------------------------------------


def test_iban_and_bic_validation_rules() -> None:
    """ISO 13616 mod-97 IBAN and ISO 9362 BIC accept valid codes and reject typos."""
    assert validate_iban("NO93 8601 1117 947") == "NO9386011117947"
    assert validate_iban("de89 3704 0044 0532 0130 00") == "DE89370400440532013000"
    assert format_iban("NO9386011117947") == "NO93 8601 1117 947"
    assert validate_bic("dnbanokk") == "DNBANOKK"
    assert validate_bic("DNBANOKKXXX") == "DNBANOKKXXX"

    # Bad mod-97 check digit.
    with pytest.raises(InvalidBankAccountError):
        validate_iban("NO9486011117947")
    # Wrong country-specific length for NO (16 instead of 15).
    with pytest.raises(InvalidBankAccountError):
        validate_iban("NO93860111179470")
    # Bad BIC length / format.
    with pytest.raises(InvalidBankAccountError):
        validate_bic("DNB123")
    with pytest.raises(InvalidBankAccountError):
        validate_bic("1234NOKK")


def test_bank_account_iban_bic_persisted_and_snapshotted_immutably(client: TestClient) -> None:
    """IBAN and BIC on CompanyBankAccount snapshot onto issued invoices immutably."""
    company = signed_in_company(client)
    bank_id = company["bank_accounts"][0]["id"]

    bad_iban = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"iban": "NO0086011117947"},
    )
    assert bad_iban.status_code == 422
    assert bad_iban.json()["code"] == "invalid_bank_account"

    bad_bic = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"bic": "INVALID"},
    )
    assert bad_bic.status_code == 422
    assert bad_bic.json()["code"] == "invalid_bank_account"

    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"iban": "NO93 8601 1117 947", "bic": "dnbanokk"},
    )
    assert updated.status_code == 200, updated.text
    acct = updated.json()["bank_accounts"][0]
    assert acct["iban"] == "NO9386011117947"
    assert acct["bic"] == "DNBANOKK"

    draft = create_draft(
        client,
        company["id"],
        currency_code="EUR",
        exchange_rate="11.50",
        exchange_rate_date="2026-03-10",
    )
    issued = issue(client, company["id"], draft["id"])
    assert issued.status_code == 201, issued.text
    assert issued.json()["seller_iban"] == "NO9386011117947"
    assert issued.json()["seller_bic"] == "DNBANOKK"

    # Clearing IBAN/BIC on the company account later must not alter the issued invoice.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"iban": "", "bic": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["bank_accounts"][0]["iban"] is None
    assert cleared.json()["bank_accounts"][0]["bic"] is None

    reloaded = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}")
    assert reloaded.status_code == 200
    assert reloaded.json()["seller_iban"] == "NO9386011117947"
    assert reloaded.json()["seller_bic"] == "DNBANOKK"


# --- Exchange rate lookup endpoint ----------------------------------------------------


def test_exchange_rate_lookup_endpoint_and_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET .../faktura/valutakurs returns stubbed Norges Bank rates and maps failures."""
    company = signed_in_company(client)

    async def fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        code = currency_code.upper()
        if code == "EUR":
            # Weekend lookback example: asked Sunday 2026-03-15, quoted Friday 2026-03-13.
            return norgesbank.Rate("EUR", date(2026, 3, 13), Decimal("11.6250"))
        if code == "JPY":
            # UNIT_MULT=2 already divided out by norgesbank.rate_for (per 1 JPY).
            return norgesbank.Rate("JPY", on, Decimal("0.072540"))
        raise norgesbank.RateUnavailableError("no quote")

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate_for)

    eur = client.get(
        f"/api/v1/companies/{company['id']}/faktura/valutakurs",
        params={"valuta": "eur", "dato": "2026-03-15"},
    )
    assert eur.status_code == 200, eur.text
    assert eur.json() == {
        "currency_code": "EUR",
        "quoted_on": "2026-03-13",
        "exchange_rate": "11.6250",
        "source": "Norges Bank",
    }

    jpy = client.get(
        f"/api/v1/companies/{company['id']}/faktura/valutakurs",
        params={"valuta": "JPY", "dato": "2026-03-12"},
    )
    assert jpy.status_code == 200
    assert jpy.json()["exchange_rate"] == "0.072540"

    nok = client.get(
        f"/api/v1/companies/{company['id']}/faktura/valutakurs",
        params={"valuta": "NOK", "dato": "2026-03-12"},
    )
    assert nok.status_code == 200
    assert nok.json()["exchange_rate"] == "1"

    bad = client.get(
        f"/api/v1/companies/{company['id']}/faktura/valutakurs",
        params={"valuta": "ZZZ", "dato": "2026-03-12"},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "unsupported_currency"

    unavailable = client.get(
        f"/api/v1/companies/{company['id']}/faktura/valutakurs",
        params={"valuta": "CHF", "dato": "2026-03-12"},
    )
    assert unavailable.status_code == 502
    assert unavailable.json()["code"] == "exchange_rate_unavailable"


# --- Auto-fetch on issue, refusal when unavailable, and NOK VAT restatement -----------


def test_fx_issue_autofetches_norges_bank_rate_and_refuses_when_unavailable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Omitting exchange_rate fetches Norges Bank midkurs at issue or blocks under § 5-1-1 nr. 6."""
    company = signed_in_company(client)
    draft = create_draft(
        client,
        company["id"],
        currency_code="EUR",
        lines=[
            {"description": "Consulting", "quantity": "1", "unit_price": "1000.00", "tax_code": "3"}
        ],
    )
    assert draft["currency_code"] == "EUR"
    assert draft["exchange_rate"] is None

    # Default conftest monkeypatch makes Norges Bank unavailable -> blocked under § 5-1-1 nr. 6.
    blocked = issue(client, company["id"], draft["id"])
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "invoice_not_compliant"
    assert "valutakurs" in blocked.json()["detail"]

    # Non-blocking warning when seller_iban is missing.
    checks = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/kontroll").json()
    by_field = {v["field"]: v for v in checks}
    assert by_field["exchange_rate"]["severity"] == "blokkerende"
    assert by_field["exchange_rate"]["rule"] == "bokføringsforskriften § 5-1-1 nr. 6"
    assert by_field["seller_iban"]["severity"] == "advarsel"

    # Once Norges Bank responds, issue locks the rate and quote date automatically.
    async def fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        assert currency_code == "EUR"
        return norgesbank.Rate("EUR", on - timedelta(days=1), Decimal("11.4500"))

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate_for)
    issued = issue(client, company["id"], draft["id"])
    assert issued.status_code == 201, issued.text
    body = issued.json()
    assert Decimal(body["exchange_rate"]) == Decimal("11.4500")
    assert body["exchange_rate_date"] is not None
    assert Decimal(body["net_total"]) == Decimal("1000.00")
    assert Decimal(body["vat_total"]) == Decimal("250.00")
    assert Decimal(body["gross_total"]) == Decimal("1250.00")
    assert Decimal(body["net_total_nok"]) == Decimal("11450.00")
    assert Decimal(body["vat_total_nok"]) == Decimal("2862.50")
    assert Decimal(body["gross_total_nok"]) == Decimal("14312.50")


def test_nok_vat_restatement_rounding_absorption_and_saft_export(client: TestClient) -> None:
    """0.01 kr FX rounding gap is absorbed deterministically so GL balances and SAF-T validates."""
    # EUR 33.33 net @ 25% VAT = EUR 8.33 VAT, gross = EUR 41.66, rate = 11.5432:
    # 33.33 * 11.5432 = 384.734856 -> 384.73
    #  8.33 * 11.5432 =  96.154856 ->  96.15
    # 41.66 * 11.5432 = 480.889712 -> 480.89 (diff = +0.01 absorbed into taxable_nok -> 384.74)
    doc = make_document(
        currency_code="EUR",
        exchange_rate=Decimal("11.5432"),
    )
    doc.lines[0].quantity = Decimal("1")
    doc.lines[0].unit_price = Decimal("33.33")
    doc.lines[0].net_amount = Decimal("33.33")
    doc.lines[0].vat_amount = Decimal("8.33")
    computed = totals(doc)
    nok = nok_restatement(doc, computed)
    assert nok is not None
    assert nok.tax_total_nok == Decimal("96.15")
    assert nok.tax_exclusive_nok == Decimal("384.74")
    assert nok.payable_nok == Decimal("480.89")
    assert nok.tax_exclusive_nok + nok.tax_total_nok == nok.payable_nok

    # Issue the exact same invoice through the API and verify GL, EHF, and SAF-T XSD!
    company = signed_in_company(client)
    draft = create_draft(
        client,
        company["id"],
        currency_code="EUR",
        exchange_rate="11.5432",
        exchange_rate_date="2026-03-10",
        lines=[
            {
                "description": "Advisory rounding check",
                "quantity": "1",
                "unit_price": "33.33",
                "tax_code": "3",
            }
        ],
    )
    issued = issue(client, company["id"], draft["id"])
    assert issued.status_code == 201, issued.text
    inv = issued.json()

    lines = _voucher_lines(client, company["id"], inv["voucher_id"])
    by_acct = {line["account_number"]: line for line in lines}
    assert Decimal(by_acct["1500"]["debit"]) == Decimal("480.89")
    assert Decimal(by_acct["3000"]["credit"]) == Decimal("384.74")
    assert Decimal(by_acct["2700"]["credit"]) == Decimal("96.15")
    assert sum(Decimal(line["debit"]) for line in lines) == sum(
        Decimal(line["credit"]) for line in lines
    )

    # EHF second TaxTotal[NOK] matches GL 2700 to the exact øre.
    xml = client.get(f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/ehf").text
    assert '<cbc:TaxAmount currencyID="NOK">96.15</cbc:TaxAmount>' in xml

    # SAF-T export (1.30 up to 2026, 1.40 from 2027) carries <CurrencyCode>EUR</CurrencyCode>,
    # <CurrencyAmount>, <ExchangeRate> and passes the official Norwegian SAF-T XSD!
    year = date.fromisoformat(inv["issue_date"]).year
    saft_version = "1.30" if year <= 2026 else "1.40"
    saft_xsd = (
        Path(__file__).parent
        / "fixtures"
        / "saft"
        / f"Norwegian_SAF-T_Financial_Schema_v_{saft_version}.xsd"
    )
    saft_resp = client.get(
        f"/api/v1/companies/{company['id']}/saft/fil",
        params={"aar": year, "versjon": saft_version},
    )
    assert saft_resp.status_code == 200, saft_resp.text
    saft_xml = saft_resp.text
    assert "<CurrencyCode>EUR</CurrencyCode>" in saft_xml
    assert "<CurrencyAmount>41.66</CurrencyAmount>" in saft_xml
    assert "<CurrencyAmount>33.33</CurrencyAmount>" in saft_xml
    assert "<ExchangeRate>11.5432" in saft_xml

    schema = etree.XMLSchema(etree.parse(str(saft_xsd)))
    parsed = etree.fromstring(saft_xml.encode("utf-8"))
    assert schema.validate(parsed), schema.error_log


def test_patch_currency_clears_stale_exchange_rate(client: TestClient) -> None:
    """Switching a draft from EUR to USD without passing a new rate drops the old EUR rate."""
    company = signed_in_company(client)
    draft = create_draft(
        client,
        company["id"],
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date="2026-03-10",
    )
    assert Decimal(draft["exchange_rate"]) == Decimal("11.5000")

    switched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}",
        json={"currency_code": "USD"},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["currency_code"] == "USD"
    assert switched.json()["exchange_rate"] is None
    assert switched.json()["exchange_rate_date"] is None

    back_to_nok = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}",
        json={"currency_code": "NOK"},
    )
    assert back_to_nok.status_code == 200
    assert Decimal(back_to_nok.json()["exchange_rate"]) == Decimal("1")


# --- PDF rendering in nb and en -------------------------------------------------------


def test_fx_pdf_prints_currency_exchange_rate_nok_vat_block_and_iban_bic() -> None:
    """Foreign-currency PDF renders currency prefix, § 5-1-1 nr. 6 block, IBAN/BIC, valid xref."""
    doc_nb = make_document(
        currency_code="EUR",
        exchange_rate=Decimal("11.5000"),
        exchange_rate_date=date(2026, 3, 10),
        seller_iban="NO9386011117947",
        seller_bic="DNBANOKK",
        language="nb",
    )
    doc_nb.lines[0].quantity = Decimal("1")
    doc_nb.lines[0].unit_price = Decimal("1000.00")
    doc_nb.lines[0].net_amount = Decimal("1000.00")
    doc_nb.lines[0].vat_amount = Decimal("250.00")

    raw_nb = pdf.render(doc_nb)
    _check_xref(raw_nb)
    text_nb = _stream_text(raw_nb)
    assert "Beløp EUR" in text_nb
    assert "EUR 1 250,00" in text_nb
    assert "Mva i NOK (bokføringsforskriften § 5-1-1 nr. 6)" in text_nb
    assert "1 EUR = 11,5000 NOK (kursdato 10.03.2026)" in text_nb
    assert "2 875,00 kr" in text_nb
    assert "14 375,00 kr" in text_nb
    assert "IBAN NO93 8601 1117 947" in text_nb
    assert "BIC/SWIFT DNBANOKK" in text_nb

    doc_en = make_document(
        currency_code="EUR",
        exchange_rate=Decimal("11.5000"),
        exchange_rate_date=date(2026, 3, 10),
        seller_iban="NO9386011117947",
        seller_bic="DNBANOKK",
        language="en",
    )
    doc_en.lines[0].quantity = Decimal("1")
    doc_en.lines[0].unit_price = Decimal("1000.00")
    doc_en.lines[0].net_amount = Decimal("1000.00")
    doc_en.lines[0].vat_amount = Decimal("250.00")

    raw_en = pdf.render(doc_en)
    _check_xref(raw_en)
    text_en = _stream_text(raw_en)
    assert "Amount EUR" in text_en
    assert "EUR 1 250,00" in text_en
    assert "VAT in NOK (Norwegian Bookkeeping Regulation § 5-1-1 nr. 6)" in text_en
    assert "NOK 2 875,00" in text_en
    assert "NOK 14 375,00" in text_en
    assert "IBAN NO93 8601 1117 947" in text_en
    assert "BIC/SWIFT DNBANOKK" in text_en

    # EHF unit check: fallback to Norwegian BBAN when IBAN absent, IBAN+BIC when present.
    xml_with_iban = ehf.render(doc_nb)
    root = etree.fromstring(xml_with_iban.encode("utf-8"))
    assert "NO9386011117947" in xml_with_iban
    assert "DNBANOKK" in xml_with_iban
    assert root.tag.endswith("Invoice")


# --- FX settlement: agio (8060), disagio (8160), partial + exact 1500 zeroing ---------


def test_fx_settlement_agio_8060_and_disagio_8160_and_reversal(client: TestClient) -> None:
    """Agio posts Cr 8060, disagio posts Dr 8160 (without clobbering 1920), reversal reopens."""
    company = signed_in_company(client)
    party_id = _create_customer(client, company["id"], "Euro Buyer GmbH")

    # Invoice 1: EUR 1 000 gross at 11.50 -> 11 500.00 NOK on 1500.
    d1 = create_draft(
        client,
        company["id"],
        party_id=party_id,
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date="2026-03-10",
        lines=[
            {
                "description": "Export SaaS",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "52",
            }
        ],
    )
    inv1 = issue(client, company["id"], d1["id"]).json()
    assert Decimal(inv1["gross_total"]) == Decimal("1000.00")
    assert Decimal(inv1["gross_total_nok"]) == Decimal("11500.00")

    # Paid 11 850.00 NOK -> Agio +350.00 Cr 8060, VAT-free!
    paid1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv1['id']}/innbetalinger",
        json={"paid_on": _today_iso(), "paid_nok": "11850.00", "payment_method": "bank"},
    )
    assert paid1.status_code == 201, paid1.text
    b1 = paid1.json()
    assert b1["payment_state"] == "betalt"
    assert Decimal(b1["outstanding"]) == Decimal("0.00")
    assert Decimal(b1["outstanding_nok"]) == Decimal("0.00")
    p1 = b1["payments"][0]
    assert p1["payment_account"] == "1920"
    assert Decimal(p1["amount"]) == Decimal("1000.00")
    assert Decimal(p1["paid_nok"]) == Decimal("11850.00")
    assert Decimal(p1["settled_nok"]) == Decimal("11500.00")
    assert Decimal(p1["fx_gain_loss"]) == Decimal("350.00")

    v1_lines = {
        line["account_number"]: line
        for line in _voucher_lines(client, company["id"], p1["voucher_id"])
    }
    assert Decimal(v1_lines["1920"]["debit"]) == Decimal("11850.00")
    assert Decimal(v1_lines["1500"]["credit"]) == Decimal("11500.00")
    assert Decimal(v1_lines["8060"]["credit"]) == Decimal("350.00")
    assert v1_lines["8060"]["tax_code"] is None

    # Cashflow listing shows VAT = 0.00 (agio is NOT misreported as VAT).
    cf = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    cf_entry = next(entry for entry in cf if entry["id"] == p1["voucher_id"])
    assert Decimal(cf_entry["gross_amount"]) == Decimal("11850.00")
    assert Decimal(cf_entry["vat_amount"]) == Decimal("0.00")

    # Invoice 2: partial payment + final payment with disagio (Dr 8160), exact 1500 zeroing!
    # EUR 300 gross at 11.333333 -> 3 400.00 NOK on 1500.
    d2 = create_draft(
        client,
        company["id"],
        party_id=party_id,
        currency_code="EUR",
        exchange_rate="11.333333",
        exchange_rate_date="2026-03-10",
        lines=[
            {
                "description": "Export tranche",
                "quantity": "1",
                "unit_price": "300.00",
                "tax_code": "52",
            }
        ],
    )
    inv2 = issue(client, company["id"], d2["id"]).json()
    assert Decimal(inv2["gross_total_nok"]) == Decimal("3400.00")

    # Part 1: settle EUR 100.00 for 1 100.00 NOK (carrying 1 133.33 -> disagio 33.33 Dr 8160).
    part1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv2['id']}/innbetalinger",
        json={
            "paid_on": _today_iso(),
            "paid_nok": "1100.00",
            "settled_foreign_amount": "100.00",
            "payment_method": "bank",
        },
    )
    assert part1.status_code == 201, part1.text
    p2a = part1.json()["payments"][0]
    assert part1.json()["payment_state"] == "delvis_betalt"
    assert Decimal(part1.json()["outstanding"]) == Decimal("200.00")
    assert Decimal(part1.json()["outstanding_nok"]) == Decimal("2266.67")
    # Critical check: 8160 is also debited on this voucher, so 1920 must NOT be clobbered!
    assert p2a["payment_account"] == "1920"
    assert Decimal(p2a["fx_gain_loss"]) == Decimal("-33.33")

    v2a_lines = {
        line["account_number"]: line
        for line in _voucher_lines(client, company["id"], p2a["voucher_id"])
    }
    assert Decimal(v2a_lines["1920"]["debit"]) == Decimal("1100.00")
    assert Decimal(v2a_lines["8160"]["debit"]) == Decimal("33.33")
    assert Decimal(v2a_lines["1500"]["credit"]) == Decimal("1133.33")
    assert v2a_lines["8160"]["tax_code"] is None

    # Part 2 (final): settle remaining EUR 200.00 for 2 200.00 NOK -> relieves exact 2 266.67 NOK!
    part2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv2['id']}/innbetalinger",
        json={"paid_on": _today_iso(), "paid_nok": "2200.00", "payment_method": "bank"},
    )
    assert part2.status_code == 201, part2.text
    b2 = part2.json()
    assert b2["payment_state"] == "betalt"
    assert Decimal(b2["outstanding"]) == Decimal("0.00")
    assert Decimal(b2["outstanding_nok"]) == Decimal("0.00")
    p2b = b2["payments"][1]
    assert Decimal(p2b["settled_nok"]) == Decimal("2266.67")
    assert Decimal(p2b["fx_gain_loss"]) == Decimal("-66.67")

    # Reversing part 2 reopens exact EUR 200.00 and NOK 2 266.67!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/cashflow/{p2b['voucher_id']}/reversal",
    )
    assert rev.status_code == 201, rev.text
    after_rev = client.get(f"/api/v1/companies/{company['id']}/faktura/{inv2['id']}").json()
    assert after_rev["payment_state"] == "delvis_betalt"
    assert Decimal(after_rev["outstanding"]) == Decimal("200.00")
    assert Decimal(after_rev["outstanding_nok"]) == Decimal("2266.67")


# --- Tier 1 #6: Overpayment handling (2900 Forskudd fra kunder) -----------------------


def test_overpayment_refused_by_default_and_booked_to_2900_when_allowed(
    client: TestClient,
) -> None:
    """allow_overpayment=False refuses excess; True credits 1500 + excess to auto-seeded 2900."""
    company = signed_in_company(client)
    party_id = _create_customer(client, company["id"], "Overpay Kunde AS")

    draft = create_draft(
        client,
        company["id"],
        party_id=party_id,
        lines=[
            {"description": "Konsulent", "quantity": "1", "unit_price": "1000.00", "tax_code": "3"}
        ],
    )
    inv = issue(client, company["id"], draft["id"]).json()
    assert Decimal(inv["gross_total"]) == Decimal("1250.00")

    # Default (allow_overpayment omitted / False) still refuses overpayment.
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": _today_iso(), "amount": "1500.00", "payment_method": "bank"},
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "payment_exceeds_outstanding"

    # Explicit allow_overpayment=True closes 1500 at 1 250.00 and books 250.00 to 2900 with party.
    accepted = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/innbetalinger",
        json={
            "paid_on": _today_iso(),
            "amount": "1500.00",
            "allow_overpayment": True,
            "payment_method": "bank",
        },
    )
    assert accepted.status_code == 201, accepted.text
    body = accepted.json()
    assert body["payment_state"] == "betalt"
    assert Decimal(body["outstanding"]) == Decimal("0.00")
    assert Decimal(body["overpayment_amount"]) == Decimal("250.00")
    pmt = body["payments"][0]
    assert Decimal(pmt["amount"]) == Decimal("1250.00")
    assert Decimal(pmt["paid_nok"]) == Decimal("1500.00")
    assert Decimal(pmt["overpayment_amount"]) == Decimal("250.00")

    v_lines = {
        line["account_number"]: line
        for line in _voucher_lines(client, company["id"], pmt["voucher_id"])
    }
    assert Decimal(v_lines["1920"]["debit"]) == Decimal("1500.00")
    assert Decimal(v_lines["1500"]["credit"]) == Decimal("1250.00")
    assert Decimal(v_lines["2900"]["credit"]) == Decimal("250.00")
    assert v_lines["2900"]["party_name"] == "Overpay Kunde AS"
    assert v_lines["2900"]["tax_code"] is None

    # Paying an already-paid invoice is still refused even with allow_overpayment=True.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/innbetalinger",
        json={
            "paid_on": _today_iso(),
            "amount": "100.00",
            "allow_overpayment": True,
            "payment_method": "bank",
        },
    )
    assert again.status_code == 422
    assert again.json()["code"] == "payment_exceeds_outstanding"

    # Reversing the payment restores the open receivable and clears overpayment_amount.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/cashflow/{pmt['voucher_id']}/reversal",
    )
    assert rev.status_code == 201
    reopened = client.get(f"/api/v1/companies/{company['id']}/faktura/{inv['id']}").json()
    assert reopened["payment_state"] == "ubetalt"
    assert Decimal(reopened["outstanding"]) == Decimal("1250.00")
    assert Decimal(reopened["overpayment_amount"]) == Decimal("0.00")


# --- Tier 1 #6: Credit-note refund (POST .../faktura/{credit_note_id}/refusjon) -------


def test_credit_note_refund_nok_and_fx_with_cap_and_reversal(client: TestClient) -> None:
    """Credit-note refunds book Dr 1500 / Cr 1920 (+8060/8160 for FX), capped and reversible."""
    company = signed_in_company(client)
    party_id = _create_customer(client, company["id"], "Refusjon Kunde AS")

    # 1. NOK invoice -> paid -> credited -> partial + final refund.
    draft = create_draft(
        client,
        company["id"],
        party_id=party_id,
        lines=[
            {"description": "Prosjekt", "quantity": "1", "unit_price": "2000.00", "tax_code": "3"}
        ],
    )
    # Refusing refund on a draft.
    draft_ref = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/refusjon",
        json={"refunded_on": _today_iso(), "amount": "500.00"},
    )
    assert draft_ref.status_code == 409
    assert draft_ref.json()["code"] == "not_refundable"

    inv = issue(client, company["id"], draft["id"]).json()
    # Refusing refund on a sales invoice (must credit first).
    inv_ref = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/refusjon",
        json={"refunded_on": _today_iso(), "amount": "500.00"},
    )
    assert inv_ref.status_code == 409
    assert inv_ref.json()["code"] == "not_refundable"

    # Pay invoice in full (2 500 NOK), then issue full credit note.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/innbetalinger",
            json={"paid_on": _today_iso(), "amount": "2500.00"},
        ).status_code
        == 201
    )
    cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv['id']}/kreditnota",
        json={"note": "Avbestilt"},
    )
    assert cn_resp.status_code == 201, cn_resp.text
    cn = cn_resp.json()
    assert Decimal(cn["refunded_amount"]) == Decimal("0.00")
    assert Decimal(cn["remaining_refundable"]) == Decimal("2500.00")

    # Future date refused.
    future = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{cn['id']}/refusjon",
        json={"refunded_on": (date.today() + timedelta(days=5)).isoformat(), "amount": "1000.00"},
    )
    assert future.status_code == 422
    assert future.json()["code"] == "payment_in_future"

    # Partial refund of 1 000 NOK.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{cn['id']}/refusjon",
        json={"refunded_on": _today_iso(), "amount": "1000.00", "payment_method": "bank"},
    )
    assert r1.status_code == 201, r1.text
    assert Decimal(r1.json()["refunded_amount"]) == Decimal("1000.00")
    assert Decimal(r1.json()["remaining_refundable"]) == Decimal("1500.00")
    refund1 = r1.json()["refunds"][0]
    assert refund1["payment_account"] == "1920"

    r1_lines = {
        line["account_number"]: line
        for line in _voucher_lines(client, company["id"], refund1["voucher_id"])
    }
    assert Decimal(r1_lines["1500"]["debit"]) == Decimal("1000.00")
    assert r1_lines["1500"]["party_name"] == "Refusjon Kunde AS"
    assert Decimal(r1_lines["1920"]["credit"]) == Decimal("1000.00")

    # Exceeding remaining 1 500 NOK is refused.
    too_much = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{cn['id']}/refusjon",
        json={"refunded_on": _today_iso(), "amount": "1500.01"},
    )
    assert too_much.status_code == 422
    assert too_much.json()["code"] == "refund_exceeds_credit_note"

    # Final refund of 1 500 NOK completes it.
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{cn['id']}/refusjon",
        json={"refunded_on": _today_iso(), "amount": "1500.00", "payment_method": "bank"},
    )
    assert r2.status_code == 201
    assert Decimal(r2.json()["refunded_amount"]) == Decimal("2500.00")
    assert Decimal(r2.json()["remaining_refundable"]) == Decimal("0.00")

    # Reversing r2 restores 1 500 NOK remaining refundable!
    r2_voucher = r2.json()["refunds"][1]["voucher_id"]
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/cashflow/{r2_voucher}/reversal",
    )
    assert rev.status_code == 201
    after_rev = client.get(f"/api/v1/companies/{company['id']}/faktura/{cn['id']}").json()
    assert Decimal(after_rev["refunded_amount"]) == Decimal("1000.00")
    assert Decimal(after_rev["remaining_refundable"]) == Decimal("1500.00")

    # 2. Foreign-currency credit-note refund with disagio (paid more NOK than carried on 1500).
    fx_draft = create_draft(
        client,
        company["id"],
        party_id=party_id,
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date="2026-03-10",
        lines=[
            {"description": "FX export", "quantity": "1", "unit_price": "500.00", "tax_code": "52"}
        ],
    )
    fx_inv = issue(client, company["id"], fx_draft["id"]).json()
    # Customer pays EUR 500 before the invoice is credited and refunded.
    fx_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{fx_inv['id']}/innbetalinger",
        json={"paid_on": _today_iso(), "paid_nok": "5750.00", "payment_method": "bank"},
    )
    assert fx_paid.status_code == 201, fx_paid.text
    fx_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{fx_inv['id']}/kreditnota",
        json={"note": "Refund EUR"},
    ).json()
    assert Decimal(fx_cn["gross_total"]) == Decimal("500.00")
    assert Decimal(fx_cn["gross_total_nok"]) == Decimal("5750.00")

    # Refund EUR 500 cost us 5 900.00 NOK out of 1920 -> Dr 1500 5750, Dr 8160 150, Cr 1920 5900!
    fx_ref = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{fx_cn['id']}/refusjon",
        json={"refunded_on": _today_iso(), "paid_nok": "5900.00", "payment_method": "bank"},
    )
    assert fx_ref.status_code == 201, fx_ref.text
    fx_body = fx_ref.json()
    assert Decimal(fx_body["remaining_refundable"]) == Decimal("0.00")
    assert Decimal(fx_body["remaining_refundable_nok"]) == Decimal("0.00")
    fx_entry = fx_body["refunds"][0]
    assert Decimal(fx_entry["paid_nok"]) == Decimal("5900.00")
    assert Decimal(fx_entry["settled_nok"]) == Decimal("5750.00")
    assert Decimal(fx_entry["fx_gain_loss"]) == Decimal("-150.00")

    fx_lines = {
        line["account_number"]: line
        for line in _voucher_lines(client, company["id"], fx_entry["voucher_id"])
    }
    assert Decimal(fx_lines["1500"]["debit"]) == Decimal("5750.00")
    assert Decimal(fx_lines["8160"]["debit"]) == Decimal("150.00")
    assert Decimal(fx_lines["1920"]["credit"]) == Decimal("5900.00")
    assert fx_lines["8160"]["tax_code"] is None


def test_fx_overpayment_and_partial_fx_credit_note(client: TestClient) -> None:
    """FX overpayment splits advance onto 2900 with agio, and partial FX credit reduces 1500."""
    company = signed_in_company(client)
    party_id = _create_customer(client, company["id"], "Nordic FX AB")

    # 1. Partial EUR credit note reduces both EUR and NOK open receivable cleanly.
    d1 = create_draft(
        client,
        company["id"],
        party_id=party_id,
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date="2026-03-10",
        lines=[
            {
                "description": "License seats",
                "quantity": "4",
                "unit_price": "250.00",
                "tax_code": "52",
            }
        ],
    )
    inv1 = issue(client, company["id"], d1["id"]).json()
    assert Decimal(inv1["gross_total"]) == Decimal("1000.00")
    assert Decimal(inv1["gross_total_nok"]) == Decimal("11500.00")

    partial_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv1['id']}/kreditnota",
        json={
            "note": "Removed 1 seat",
            "lines": [
                {
                    "description": "License seats",
                    "quantity": "1",
                    "unit_price": "250.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert partial_cn.status_code == 201, partial_cn.text
    after_cn = client.get(f"/api/v1/companies/{company['id']}/faktura/{inv1['id']}").json()
    assert Decimal(after_cn["outstanding"]) == Decimal("750.00")
    assert Decimal(after_cn["outstanding_nok"]) == Decimal("8625.00")

    # 2. FX overpayment: customer pays EUR 850 (10 200 NOK) against remaining EUR 750 (8 625 NOK).
    # Overpayment = EUR 100 -> 10 200 * 100 / 850 = 1 200.00 NOK credited to 2900;
    # Invoice portion = 9 000.00 NOK vs carrying 8 625.00 NOK -> agio +375.00 NOK Cr 8060!
    over = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv1['id']}/innbetalinger",
        json={
            "paid_on": _today_iso(),
            "paid_nok": "10200.00",
            "settled_foreign_amount": "850.00",
            "allow_overpayment": True,
            "payment_method": "bank",
        },
    )
    assert over.status_code == 201, over.text
    body = over.json()
    assert body["payment_state"] == "betalt"
    assert Decimal(body["outstanding"]) == Decimal("0.00")
    assert Decimal(body["outstanding_nok"]) == Decimal("0.00")
    assert Decimal(body["overpayment_amount"]) == Decimal("1200.00")
    pmt = body["payments"][0]
    assert Decimal(pmt["settled_nok"]) == Decimal("8625.00")
    assert Decimal(pmt["fx_gain_loss"]) == Decimal("375.00")
    assert Decimal(pmt["overpayment_amount"]) == Decimal("1200.00")

    v_lines = {
        line["account_number"]: line
        for line in _voucher_lines(client, company["id"], pmt["voucher_id"])
    }
    assert Decimal(v_lines["1920"]["debit"]) == Decimal("10200.00")
    assert Decimal(v_lines["1500"]["credit"]) == Decimal("8625.00")
    assert Decimal(v_lines["2900"]["credit"]) == Decimal("1200.00")
    assert Decimal(v_lines["8060"]["credit"]) == Decimal("375.00")


def test_compliance_fx_checks_summary() -> None:
    """Pure compliance checks accept valid FX with rate and warn when IBAN is absent."""
    doc = make_document(
        currency_code="USD",
        exchange_rate=Decimal("10.80"),
        seller_iban=None,
    )
    findings = compliance.check(doc, today=date(2026, 3, 15))
    assert compliance.blocking(findings) == []
    assert any(
        v.field == "seller_iban" and v.severity == compliance.Severity.ADVARSEL for v in findings
    )


def test_international_invoice_warns_on_kid_and_defaults_auto_kid_off(client: TestClient) -> None:
    """Foreign-currency or foreign-buyer invoices default KID off and warn if KID is forced."""
    # Pure compliance warning when KID is turned on for FX or foreign buyer.
    fx_with_kid = make_document(
        currency_code="EUR",
        exchange_rate=Decimal("11.50"),
        seller_iban="NO9386011117947",
        payment_reference_auto=True,
    )
    fx_findings = compliance.check(
        fx_with_kid, today=date(2026, 3, 15), seller_bank_account_ocr_enabled=True
    )
    assert compliance.blocking(fx_findings) == []
    assert any(
        v.field == "payment_reference"
        and v.severity == compliance.Severity.ADVARSEL
        and "IBAN" in v.message
        for v in fx_findings
    )

    foreign_buyer_with_kid = make_document(
        currency_code="NOK",
        buyer_country="SE",
        payment_reference="5200546959",
    )
    se_findings = compliance.check(
        foreign_buyer_with_kid, today=date(2026, 3, 15), seller_bank_account_ocr_enabled=True
    )
    assert any(
        v.field == "payment_reference"
        and v.severity == compliance.Severity.ADVARSEL
        and "IBAN" in v.message
        for v in se_findings
    )

    # Draft creation defaults payment_reference_auto=False for EUR / foreign buyer
    # even when the company's primary bank account has ocr_enabled=True.
    company = signed_in_company(client)
    bank_id = company["bank_accounts"][0]["id"]
    upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"ocr_enabled": True, "iban": "NO9386011117947", "bic": "DNBANOKK"},
    )
    assert upd.status_code == 200, upd.text

    domestic_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json={
            "buyer_name": "Norsk Kunde AS",
            "buyer_country": "NO",
            "currency_code": "NOK",
            "lines": [
                {
                    "description": "Konsulent",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert domestic_draft.status_code == 201, domestic_draft.text
    assert domestic_draft.json()["payment_reference_auto"] is True

    eur_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json={
            "buyer_name": "Norsk Kunde AS",
            "buyer_country": "NO",
            "currency_code": "EUR",
            "exchange_rate": "11.50",
            "lines": [
                {
                    "description": "Consulting",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert eur_draft.status_code == 201, eur_draft.text
    assert eur_draft.json()["payment_reference_auto"] is False

    se_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json={
            "buyer_name": "Svenska Kunden AB",
            "buyer_country": "SE",
            "currency_code": "NOK",
            "lines": [
                {
                    "description": "Export",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert se_draft.status_code == 201, se_draft.text
    assert se_draft.json()["payment_reference_auto"] is False
