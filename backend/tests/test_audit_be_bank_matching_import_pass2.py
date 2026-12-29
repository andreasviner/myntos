"""Pass 2 audit regression tests for be-bank-matching-import."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1.bank.helpers import _parse_dimension_ids_form
from myntos.domain.bank import (
    _ocr_parsers,
    account_booking,
    camt,
    csv_import,
    errors,
    pdf_import,
)
from myntos.domain.bank.errors import InvalidBankStatementError, InvalidOcrFileError
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import CREDIT_CARD_ACCOUNT
from myntos.domain.ledger.dimensions import InvalidDimensionError
from myntos.domain.ledger.errors import AccountNotFoundError
from tests.conftest import register, write
from tests.test_bank_pdf_import import _make_pdf, _post_pdf

ACCOUNT = "15062033158"
YEAR = 2026
HUGE_ID = 9_999_999_999


def _company(client: TestClient, *, orgnr: str = "910000004") -> dict[str, Any]:
    session = register(client)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Bank Audit Pass2 AS",
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- Handoff #1: camt.py & errors.py docstrings ------------------------------------


def test_camt_and_error_docstrings_reflect_fx_support() -> None:
    assert camt.__doc__ is not None
    assert "Kroner only" not in camt.__doc__
    assert "SUPPORTED_STATEMENT_CURRENCIES" in camt.__doc__
    assert "convert_statement_to_nok" in camt.__doc__
    assert errors.UnsupportedStatementCurrencyError.__doc__ is not None
    assert "something other than kroner" not in errors.UnsupportedStatementCurrencyError.__doc__


# --- Handoff #2: reject CREDIT_CARD_ACCOUNT (2385) in GL mapping & overpayment -----


def test_gl_mapping_and_overpayment_reject_credit_card_account(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    # Ensure account 2385 exists on the company chart (standard credit card liability).
    cc_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": CREDIT_CARD_ACCOUNT, "description": "Kredittkortgjeld"},
    )
    assert cc_create.status_code in (201, 409), cc_create.text

    # Mapping a physical bank account to 2385 must be refused and must NOT set is_bank_account.
    bad_map = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{ba_id}/hovedbokskonto",
        json={"ledger_account_number": CREDIT_CARD_ACCOUNT},
    )
    assert bad_map.status_code == 422, bad_map.text
    assert bad_map.json()["code"] == "invalid_bank_statement"

    accounts = client.get(f"/api/v1/companies/{cid}/kontoplan?year={YEAR}").json()["accounts"]
    cc_row = next(a for a in accounts if a["number"] == CREDIT_CARD_ACCOUNT)
    assert cc_row["is_bank_account"] is False

    # Mapping with NUL byte in ledger_account_number returns 404, not 500.
    nul_map = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{ba_id}/hovedbokskonto",
        json={"ledger_account_number": "1920\x00"},
    )
    assert nul_map.status_code == 404, nul_map.text
    assert nul_map.json()["code"] == "account_not_found"

    # Overpayment remainder account also refuses 2385.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "orgnr": "910000012"},
    )
    assert party.status_code == 201, party.text
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": party.json()["id"],
            "issue_date": f"{YEAR}-03-01",
            "due_date": f"{YEAR}-03-15",
            "delivery_date": f"{YEAR}-03-01",
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert inv.status_code == 201, inv.text
    doc_id = inv.json()["id"]
    issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted")
    assert issued.status_code == 201, issued.text

    pdf = _make_pdf(
        [
            "Folio AS",
            "Kontonummer: 1506.20.33158",
            "Inngående saldo: 0,00",
            "Dato  Tekst  Beløp",
            f"10.03.{YEAR}  Innbetaling Kunde AS  +1 200,00",
            "Utgående saldo: 1 200,00",
        ]
    )
    imp = _post_pdf(client, f"/api/v1/companies/{cid}/bank/pdf", pdf)
    assert imp.status_code == 201, imp.text
    line_id = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()[0]["id"]

    bad_overpay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_id}/flere-fakturaer",
        json={
            "allocations": [{"document_id": doc_id, "amount": "1000.00"}],
            "allow_overpayment": True,
            "overpayment_account_number": CREDIT_CARD_ACCOUNT,
        },
    )
    assert bad_overpay.status_code == 422, bad_overpay.text
    assert bad_overpay.json()["code"] == "invalid_account_number"


# --- Handoff #3: Foreign-currency PDF preview/import never double-converts FX ------


def test_foreign_pdf_preview_and_import_prevent_double_fx(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    eur_pdf = _make_pdf(
        f"""
Nordea Bank Abp, filial i Norge
Kontonummer: 1506.20.33158
Valuta: EUR
Periode: {YEAR}-03-01 - {YEAR}-03-31
Inngående saldo: 1 000,00 EUR
Bokføringsdato  Tekst  Beløp
{YEAR}-03-10  Innbetaling kunde  +100,00
Utgående saldo: 1 100,00 EUR
"""
    )

    # 1) Preview converts amounts/balances to NOK and tags transactions[].currency as NOK
    # while keeping top-level currency="EUR" and preserving original_currency/original_amount.
    prev = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf/forhandsvis",
        eur_pdf,
        name="eur-mars.pdf",
        data={"bank_account_id": str(ba_id), "exchange_rate": "11.50"},
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["currency"] == "EUR"
    assert p["opening_balance"] == "11500.00"
    assert p["closing_balance"] == "12650.00"
    assert p["has_verified_balance"] is True
    assert len(p["transactions"]) == 1
    tx0 = p["transactions"][0]
    assert tx0["amount"] == "1150.00"
    assert tx0["currency"] == "NOK"
    assert tx0["original_currency"] == "EUR"
    assert tx0["original_amount"] == "100.00"

    # 2) Echoing preview transactions + balances + exchange_rate verbatim back to POST /bank/pdf
    # must NOT double-convert FX.
    imp_echo = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf",
        eur_pdf,
        name="eur-mars.pdf",
        data={
            "bank_account_id": str(ba_id),
            "transactions_json": json.dumps(p["transactions"]),
            "opening_balance": p["opening_balance"],
            "closing_balance": p["closing_balance"],
            "exchange_rate": "11.50",
        },
    )
    assert imp_echo.status_code == 201, imp_echo.text
    stmt = imp_echo.json()["statements"][0]
    assert stmt["opening_balance"] == "11500.00"
    assert stmt["closing_balance"] == "12650.00"
    assert stmt["has_verified_balance"] is True
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    assert len(lines) == 1
    assert lines[0]["amount"] == "1150.00"
    assert (lines[0]["additional_info"] or "").count("EUR 100.00 @ 11.50") == 1

    # 3) Echoing preview NOK balances WITHOUT transactions_json on a second EUR PDF
    # also converts FX strictly once.
    eur_pdf_2 = _make_pdf(
        f"""
Nordea Bank Abp, filial i Norge
Kontonummer: 1506.20.33158
Valuta: EUR
Periode: {YEAR}-04-01 - {YEAR}-04-30
Inngående saldo: 1 100,00 EUR
Bokføringsdato  Tekst  Beløp
{YEAR}-04-12  Innbetaling kunde april  +200,00
Utgående saldo: 1 300,00 EUR
"""
    )
    imp_bal = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf",
        eur_pdf_2,
        name="eur-april.pdf",
        data={
            "bank_account_id": str(ba_id),
            "opening_balance": "12650.00",
            "closing_balance": "14950.00",
            "exchange_rate": "11.50",
        },
    )
    assert imp_bal.status_code == 201, imp_bal.text
    stmt2 = imp_bal.json()["statements"][0]
    assert stmt2["opening_balance"] == "12650.00"
    assert stmt2["closing_balance"] == "14950.00"
    assert stmt2["has_verified_balance"] is True
    april_line = next(
        ln
        for ln in client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
        if ln["booking_date"] == f"{YEAR}-04-12"
    )
    assert april_line["amount"] == "2300.00"

    # 4) Contradictory override (foreign currency + original_currency) and fractional øre balance
    # and NUL byte in transactions_json are refused with 422.
    bad_combo = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf",
        _make_pdf(["Folio AS", "Tom"]),
        data={
            "bank_account_id": str(ba_id),
            "transactions_json": json.dumps(
                [
                    {
                        "booking_date": f"{YEAR}-05-01",
                        "direction": "inn",
                        "amount": "100.00",
                        "currency": "EUR",
                        "original_currency": "EUR",
                    }
                ]
            ),
        },
    )
    assert bad_combo.status_code == 422

    bad_bal = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf",
        _make_pdf(["Folio AS", "Tom 2"]),
        data={"bank_account_id": str(ba_id), "opening_balance": "100.005"},
    )
    assert bad_bal.status_code == 422

    bad_nul = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf",
        _make_pdf(["Folio AS", "Tom 3"]),
        data={
            "bank_account_id": str(ba_id),
            "transactions_json": json.dumps(
                [
                    {
                        "booking_date": f"{YEAR}-05-02",
                        "direction": "inn",
                        "amount": "100.00",
                        "remittance": "Bad\x00Text",
                    }
                ]
            ),
        },
    )
    assert bad_nul.status_code == 422


def test_foreign_csv_preview_reports_nok_currency_with_original_fx(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]
    csv_bytes = f"Dato;Tekst;Beløp;Valuta\n{YEAR}-03-10;Kunde EUR;100,00;EUR\n".encode()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/forhandsvis-csv",
        data={"bank_account_id": str(ba_id), "exchange_rate": "11.50"},
        files={"file": ("eur.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["currency"] == "EUR"
    row = body["sample_lines"][0]
    assert row["amount"] == "1150.00"
    assert row["currency"] == "NOK"
    assert row["original_currency"] == "EUR"
    assert row["original_amount"] == "100.00"


# --- PostgreSQL int32 bounds & NUL byte / Unicode digit guards ---------------------


def test_bank_routes_guard_pg_int32_bounds_and_nul_bytes(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    # Import one real line so sub-resource lookups hit the inner int32 checks too.
    pdf = _make_pdf(
        [
            "Folio AS",
            "Kontonummer: 1506.20.33158",
            "Dato  Tekst  Beløp",
            f"10.03.{YEAR}  Testpost  -500,00",
        ]
    )
    assert _post_pdf(client, f"/api/v1/companies/{cid}/bank/pdf", pdf).status_code == 201
    line_id = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()[0]["id"]

    assert (
        client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter/{HUGE_ID}/fil").status_code == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/bank/linjer?bank_account_id={HUGE_ID}").json() == []
    assert client.get(f"/api/v1/companies/{cid}/bank/linjer?sok=test%00nul").json() == []
    assert client.get(f"/api/v1/companies/{cid}/bank/linjer?offset={HUGE_ID}").status_code == 422
    assert (
        client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter?offset={HUGE_ID}").status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/bank/regler/forslag?offset={HUGE_ID}").status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{HUGE_ID}/avstemming",
            json={"voucher_id": 1},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/bank/linjer/{HUGE_ID}/avstemming",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line_id}/ehf/{HUGE_ID}",
            json={"type_code": "annen_kostnad"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line_id}/mottak/{HUGE_ID}",
            json={"type_code": "annen_kostnad"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line_id}/flere-fakturaer",
            json={"allocations": [{"document_id": HUGE_ID, "amount": "500.00"}]},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line_id}/flere-fakturaer",
            json={"supplier_allocations": [{"supplier_invoice_id": HUGE_ID, "amount": "500.00"}]},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/bank/regler/{HUGE_ID}",
            json={"name": "Oppdatert"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/bank/regler/{HUGE_ID}").status_code == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
            json={"items": [{"line_id": HUGE_ID, "rule_id": 1}]},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
            json={"items": [{"line_id": line_id, "rule_id": HUGE_ID}]},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/overforinger/masse",
            json={"pairs": [{"from_line_id": HUGE_ID, "to_line_id": line_id}]},
        ).status_code
        == 404
    )
    huge_map = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{HUGE_ID}/hovedbokskonto",
        json={"ledger_account_number": "1920"},
    )
    assert huge_map.status_code == 404 and huge_map.json()["code"] == "bank_account_not_found"
    huge_ocr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/{HUGE_ID}/bokfor",
        json={},
    )
    assert huge_ocr.status_code == 404 and huge_ocr.json()["code"] == "ocr_import_not_found"

    # Rule creation strips NUL bytes cleanly rather than sending \x00 to PG.
    created_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Gebyr\x00Test",
            "direction": "ut",
            "match_text": "gebyr\x00tekst",
            "type_code": "bankgebyr",
        },
    )
    assert created_rule.status_code == 201, created_rule.text
    assert "\x00" not in created_rule.json()["name"]
    assert "\x00" not in (created_rule.json()["match_text"] or "")


def test_parse_dimension_ids_rejects_unicode_superscript_digits() -> None:
    with pytest.raises(InvalidDimensionError):
        _parse_dimension_ids_form("²")
    assert _parse_dimension_ids_form("1, 2") == [1, 2]


async def test_account_booking_rejects_nul_byte_without_db_query() -> None:
    with pytest.raises(AccountNotFoundError):
        await account_booking.ensure_eligible_account(
            None,  # type: ignore[arg-type]
            company=None,  # type: ignore[arg-type]
            account_number="6000\x00",
            segments=frozenset(),
        )


# --- Parser arithmetic, overflow & DoS limits --------------------------------------


def test_csv_parse_decimal_handles_thousands_vs_three_decimals() -> None:
    assert csv_import._parse_decimal("0.500") == Decimal("0.50")
    assert csv_import._parse_decimal("0,500") == Decimal("0.50")
    assert csv_import._parse_decimal("1000.500") == Decimal("1000.50")
    assert csv_import._parse_decimal("1000,500") == Decimal("1000.50")
    assert csv_import._parse_decimal("1.234") == Decimal("1234.00")
    assert csv_import._parse_decimal("1,234") == Decimal("1234.00")
    assert csv_import._parse_decimal("1.234.567") == Decimal("1234567.00")
    assert csv_import._parse_decimal("1,234,567") == Decimal("1234567.00")
    assert csv_import._parse_decimal("1.2.3") is None
    assert csv_import._parse_decimal("1,2,3") is None


def test_camt_fx_overflow_and_entry_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = camt.ParsedEntry(
        booking_date=date(YEAR, 3, 10),
        value_date=None,
        amount=Decimal("1000000000000.00"),
        direction=CashFlowDirection.INN,
        currency="EUR",
        counterparty_name=None,
        remittance=None,
        kid=None,
        end_to_end_id=None,
        bank_reference=None,
        additional_info=None,
        original_currency="EUR",
        original_amount=Decimal("1000000000000.00"),
    )
    with pytest.raises(InvalidBankStatementError, match="ugyldig omregnet beløp"):
        camt.convert_entry_to_nok(entry, exchange_rate=Decimal("1000000"))

    stmt = camt.ParsedStatement(
        statement_id="S1",
        account_number=ACCOUNT,
        from_date=date(YEAR, 3, 1),
        to_date=date(YEAR, 3, 31),
        opening_balance=Decimal("1000000000000.00"),
        closing_balance=Decimal("1000000000000.00"),
        entries=(),
        currency="EUR",
    )
    with pytest.raises(InvalidBankStatementError, match="ugyldig omregnet saldo"):
        camt.convert_statement_to_nok(stmt, default_rate=Decimal("1000000"))

    monkeypatch.setattr(camt, "MAX_CAMT_ENTRIES", 1)
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">
  <BkToCstmrStmt>
    <Stmt>
      <Id>S1</Id>
      <Acct><Id><Othr><Id>{ACCOUNT}</Id></Othr></Id><Ccy>NOK</Ccy></Acct>
      <Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="NOK">0.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>{YEAR}-03-01</Dt></Dt></Bal>
      <Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="NOK">20.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>{YEAR}-03-31</Dt></Dt></Bal>
      <Ntry><Amt Ccy="NOK">10.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>
        <BookgDt><Dt>{YEAR}-03-10</Dt></BookgDt></Ntry>
      <Ntry><Amt Ccy="NOK">10.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>
        <BookgDt><Dt>{YEAR}-03-11</Dt></BookgDt></Ntry>
    </Stmt>
  </BkToCstmrStmt>
</Document>""".encode()
    with pytest.raises(InvalidBankStatementError, match="flere enn 1 posteringer"):
        camt.parse(xml)


def test_ocr_parsers_reject_nul_bytes_and_enforce_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(InvalidOcrFileError, match="binærfil"):
        _ocr_parsers.parse_nets_ocr(b"NY000010\x00test\n")

    line30 = (
        "NY091030"
        + "0000001"
        + "100326"
        + " " * 10
        + " "
        + "00000000000010000"
        + "123456".ljust(25)
    )
    monkeypatch.setattr(_ocr_parsers, "MAX_OCR_PAYMENTS", 1)
    with pytest.raises(InvalidOcrFileError, match="flere enn 1 betalinger"):
        _ocr_parsers.parse_nets_ocr(f"NY000010\n{line30}\n{line30}\n".encode())


def test_pdf_ai_json_handles_recursion_and_nul_bytes() -> None:
    deep = "[" * 5000 + "]" * 5000
    assert (
        pdf_import._parse_ai_json(deep, bank="DNB", acct=None, ccy_fb="NOK", page_count=1) is None
    )
    with_nul = json.dumps(
        {
            "bank": "DNB\x00Bank",
            "currency": "NOK",
            "transactions": [
                {
                    "booking_date": f"{YEAR}-03-10",
                    "direction": "ut",
                    "amount": "100.00",
                    "remittance": "Betaling\x00test",
                }
            ],
        }
    )
    parsed = pdf_import._parse_ai_json(with_nul, bank="DNB", acct=None, ccy_fb="NOK", page_count=1)
    assert parsed is not None
    assert "\x00" not in parsed.detected_bank
    assert "\x00" not in (parsed.entries[0].remittance or "")


# --- Accounting invariant: bank rule refuses duplicate obligation payment ----------


def test_apply_rule_blocks_duplicate_obligation_payment(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    # Post an existing unmatched MVA payment voucher (2740 / 1920) on 2026-03-10.
    existing = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "mva_oppgjor",
            "occurred_on": f"{YEAR}-03-10",
            "gross_amount": "4500.00",
            "description": "MVA termin 1",
            "payment_method": "bank",
        },
    )
    assert existing.status_code == 201, existing.text

    # Create an active bank rule matching "Skatteetaten" -> mva_oppgjor.
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "MVA-betaling",
            "direction": "ut",
            "match_text": "skatteetaten",
            "type_code": "mva_oppgjor",
        },
    )
    assert rule.status_code == 201, rule.text
    rule_id = rule.json()["id"]

    # Import a matching bank line for the same 4500.00 on 2026-03-11.
    pdf = _make_pdf(
        [
            "Folio AS",
            "Kontonummer: 1506.20.33158",
            "Dato  Tekst  Beløp",
            f"11.03.{YEAR}  Skatteetaten MVA  -4 500,00",
        ]
    )
    assert _post_pdf(client, f"/api/v1/companies/{cid}/bank/pdf", pdf).status_code == 201
    line_id = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()[0]["id"]

    # Applying the bank rule must refuse with 409 bank_statement_conflict instead of double-booking!
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_id}/bokfor-regel",
        json={"rule_id": rule_id},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "bank_statement_conflict"
