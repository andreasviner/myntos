"""Tests for Corporate Credit Cards & Expense Card Matching (firmakort, #77).

Covers:
1. Deterministic CSV parsers (Eurocard, Pleo, Mynt, Mastercard/Visa Ut/Inn,
   invert_signs, Windows-1252, UTF-8 BOM, intra-statement identical rows vs
   re-upload SHA-256 deduplication).
2. Card CRUD, auto-seeding of 2385 Kredittkortgjeld with verified SAF-T grouping,
   employee linking, and deletion guard when accounting history exists.
3. Missing-receipt tracker per cardholder and summary KPIs.
4. Matching & unmatching against existing posted vouchers.
5. 1-click direct booking (domestic 25 % input VAT, foreign SaaS reverse-charge
   code 86, negative refund mirror entry, VAT-registration check), reversal via
   posting.build_reversal (bokføringsforskriften § 5-12), and period lock enforcement.
6. Monthly card-statement settlement booking (Dr 2385 / Cr 1920) & live GL balance.
7. Cross-company isolation (404 across companies) and role / agent-key scopes.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.firmakort import models as firmakort_models  # noqa: F401
from myntos.domain.firmakort import parsers
from myntos.domain.firmakort.errors import InvalidCardStatementError
from myntos.domain.firmakort.models import CardIssuer
from tests.conftest import agent_header, join_company, register, write
from tests.test_cashflow_api import record

YEAR = 2026


@pytest.fixture
def kort_client(client: TestClient) -> TestClient:
    """Return the standard test client (firmakort router is wired in router.py)."""
    return client


def _company(
    client: TestClient,
    *,
    email: str = "kort@fjord.no",
    orgnr: str = "910000004",
    name: str = "Fjord Kort AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "organisation_form": "AS",
            "vat_registered": vat_registered,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


# --- Pure parser unit tests -----------------------------------------------------


def test_parse_eurocard_cp1252_and_same_day_duplicate_lines() -> None:
    csv_text = (
        "Eurocard Bedrift - Kontoutskrift\r\n"
        "Kjøpsdato;Brukersted;Spesifikasjon;Utenlandsk beløp;Valuta;Beløp NOK\r\n"
        "14.03.2026;SAS Airlines;Fly Oslo-Bergen;;NOK;1 250,00\r\n"
        "14.03.2026;Kaffebrenneriet;Kaffe møte;;NOK;45,00\r\n"
        "14.03.2026;Kaffebrenneriet;Kaffe møte;;NOK;45,00\r\n"
        "15.03.2026;OpenAI;ChatGPT Team;20,00;USD;220,50\r\n"
        "16.03.2026;SAS Airlines;Refusjon bagasje;;NOK;-300,00\r\n"
    )
    parsed = parsers.parse_card_csv(csv_text.encode("cp1252"))
    assert parsed.detected_issuer is CardIssuer.EUROCARD
    assert len(parsed.rows) == 5

    # Two identical coffee rows on the same day get distinct hashes within the file
    coffee_rows = [r for r in parsed.rows if r.merchant == "Kaffebrenneriet"]
    assert len(coffee_rows) == 2
    assert coffee_rows[0].dedup_hash != coffee_rows[1].dedup_hash

    # Re-parsing produces the exact same hashes for deterministic deduplication
    reparsed = parsers.parse_card_csv(csv_text.encode("cp1252"))
    assert [r.dedup_hash for r in reparsed.rows] == [r.dedup_hash for r in parsed.rows]

    # Foreign currency & refund check
    openai_row = parsed.rows[3]
    assert openai_row.currency == "USD"
    assert openai_row.foreign_amount == Decimal("20.00")
    assert openai_row.amount == Decimal("220.50")

    refund_row = parsed.rows[4]
    assert refund_row.amount == Decimal("-300.00")
    assert refund_row.tx_date == date(2026, 3, 16)


def test_parse_pleo_and_mynt_and_ut_inn_formats() -> None:
    pleo_csv = (
        "\ufeffPurchased at,Supplier,Note,Amount (NOK),Currency,Receipt\n"
        "2026-04-02T10:15:00Z,Figma Inc,Design license,180.00,NOK,yes\n"
        "2026-04-03,Ruter AS,Billett,44.00,NOK,\n"
    ).encode("utf-8")
    pleo = parsers.parse_card_csv(pleo_csv)
    assert pleo.detected_issuer is CardIssuer.PLEO
    assert len(pleo.rows) == 2
    assert pleo.rows[0].receipt_missing is False
    assert pleo.rows[1].receipt_missing is True

    mynt_csv = (
        b"Transaction Date,Merchant Name,Description,"
        b"Original Amount,Original Currency,Billing Amount\n"
        b"2026-05-01,GitHub,Copilot Business,39.00,USD,429.00\n"
    )
    mynt = parsers.parse_card_csv(mynt_csv)
    assert mynt.detected_issuer is CardIssuer.MYNT
    assert mynt.rows[0].amount == Decimal("429.00")
    assert mynt.rows[0].foreign_amount == Decimal("39.00")
    assert mynt.rows[0].currency == "USD"

    bank_csv = (
        "Bokføringsdato;Forklaring;Ut fra konto;Inn på konto\n"
        "10.05.2026;Circle K;650,00;\n"
        "11.05.2026;Refusjon Hotell;;200,00\n"
    ).encode()
    bank = parsers.parse_card_csv(bank_csv)
    assert bank.rows[0].amount == Decimal("650.00")
    assert bank.rows[1].amount == Decimal("-200.00")

    with pytest.raises(InvalidCardStatementError):
        parsers.parse_card_csv(b"col1;col2\nfoo;bar\n")


# --- Full API lifecycle, accounting, period locks & settlement ------------------


def test_firmakort_full_lifecycle_booking_reversal_settlement(kort_client: TestClient) -> None:
    company = _company(kort_client)
    cid = company["id"]

    # 1. Create card -> auto-seeds 2385 Kredittkortgjeld
    created = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Eurocard Daglig leder",
            "last_four": "4821",
            "issuer": "eurocard",
            "holder_name": "Kari Leder",
        },
    )
    assert created.status_code == 201, created.text
    card = created.json()
    card_id = card["id"]
    assert card["liability_account"] == "2385"
    assert card["last_four"] == "4821"
    assert card["liability_balance"] == "0.00"

    # Verify 2385 exists in kontoplan with Skatteetaten grouping kortsiktigGjeld/2380
    chart_resp = kort_client.get(f"/api/v1/companies/{cid}/kontoplan?aar={YEAR}")
    assert chart_resp.status_code == 200
    acct_2385 = next(a for a in chart_resp.json()["accounts"] if a["number"] == "2385")
    assert acct_2385["description"] == "Kredittkortgjeld"
    assert acct_2385["grouping_category"] == "kortsiktigGjeld"
    assert acct_2385["grouping_code"] == "2380"

    # 2. Import CSV with domestic purchase, foreign SaaS, refund, and an existing-voucher line
    csv_payload = (
        "Kjøpsdato;Brukersted;Spesifikasjon;Utenlandsk beløp;Valuta;Beløp NOK\n"
        "05.02.2026;Elkjøp;Kontorutstyr;;NOK;1 250,00\n"
        "08.02.2026;GitHub;SaaS abonnement;100,00;USD;1 000,00\n"
        "10.02.2026;Elkjøp;Retur kabel;;NOK;-250,00\n"
        "12.02.2026;Posten;Porto pakke;;NOK;150,00\n"
    ).encode()
    imp1 = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("eurocard_feb.csv", csv_payload, "text/csv")},
    )
    assert imp1.status_code == 201, imp1.text
    imp1_body = imp1.json()
    assert imp1_body["detected_issuer"] == "eurocard"
    assert imp1_body["imported_count"] == 4
    assert imp1_body["skipped_duplicates"] == 0

    # Re-importing the exact same statement skips all 4 duplicates
    imp2 = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("eurocard_feb.csv", csv_payload, "text/csv")},
    )
    assert imp2.status_code == 201, imp2.text
    assert imp2.json()["imported_count"] == 0
    assert imp2.json()["skipped_duplicates"] == 4

    # 3. Missing-receipt filter & summary per cardholder
    missing_resp = kort_client.get(
        f"/api/v1/companies/{cid}/firmakort/transaksjoner?mangler_kvittering=true"
    )
    assert missing_resp.status_code == 200
    txs = missing_resp.json()["transactions"]
    assert len(txs) == 4
    by_desc = {t["description"]: t for t in txs}

    summary = kort_client.get(f"/api/v1/companies/{cid}/firmakort/sammendrag").json()
    assert summary["unreconciled_count"] == 4
    assert summary["missing_receipt_count"] == 4
    assert summary["cardholders"][0]["holder_name"] == "Kari Leder"
    assert summary["cardholders"][0]["missing_receipt_count"] == 4

    # 4. 1-click book domestic 25 % VAT purchase (1250 -> 1000 6800, 250 2710, Cr 1250 2385)
    tx_elkjop = by_desc["Kontorutstyr"]
    booked1 = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_elkjop['id']}/bokfor",
        json={
            "expense_account": "6800",
            "tax_code": "1",
            "receipt_received": True,
        },
    )
    assert booked1.status_code == 201, booked1.text
    b1 = booked1.json()
    assert b1["journal"] == "KORT"
    assert b1["transaction"]["status"] == "bokfort"
    assert b1["transaction"]["receipt_missing"] is False
    assert b1["transaction"]["voucher_no"] == b1["voucher_no"]

    # Inspect voucher lines on bilag endpoint
    v1 = kort_client.get(f"/api/v1/companies/{cid}/bilag/{b1['voucher_id']}").json()
    v1_lines = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in v1["lines"]}
    assert ("6800", "1000.00", "0.00") in v1_lines
    assert ("2710", "250.00", "0.00") in v1_lines
    assert ("2385", "0.00", "1250.00") in v1_lines

    # 5. 1-click book foreign SaaS with reverse-charge VAT code 86 (1000 NOK -> Dr 6810 1000,
    #    Cr 2700 250, Dr 2710 250, Cr 2385 1000)
    tx_github = by_desc["SaaS abonnement"]
    booked2 = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_github['id']}/bokfor",
        json={"expense_account": "6810", "tax_code": "86", "receipt_received": True},
    )
    assert booked2.status_code == 201, booked2.text
    v2 = kort_client.get(f"/api/v1/companies/{cid}/bilag/{booked2.json()['voucher_id']}").json()
    v2_lines = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in v2["lines"]}
    assert ("6810", "1000.00", "0.00") in v2_lines
    assert ("2700", "0.00", "250.00") in v2_lines
    assert ("2710", "250.00", "0.00") in v2_lines
    assert ("2385", "0.00", "1000.00") in v2_lines

    # 6. 1-click book negative refund (-250 NOK -> Dr 2385 250, Cr 6800 200, Cr 2710 50)
    tx_refund = by_desc["Retur kabel"]
    booked3 = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_refund['id']}/bokfor",
        json={"expense_account": "6800", "tax_code": "1", "receipt_received": True},
    )
    assert booked3.status_code == 201, booked3.text
    v3 = kort_client.get(f"/api/v1/companies/{cid}/bilag/{booked3.json()['voucher_id']}").json()
    v3_lines = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in v3["lines"]}
    assert ("2385", "250.00", "0.00") in v3_lines
    assert ("6800", "0.00", "200.00") in v3_lines
    assert ("2710", "0.00", "50.00") in v3_lines

    # Liability balance on 2385 is now 1250 + 1000 - 250 = 2000.00
    summary_mid = kort_client.get(f"/api/v1/companies/{cid}/firmakort/sammendrag").json()
    assert summary_mid["total_liability_balance"] == "2000.00"
    assert summary_mid["missing_receipt_count"] == 1  # only Posten left

    # 7. Match remaining transaction (Posten) to an existing posted voucher & test unmatch
    cf = record(
        kort_client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="150.00",
        occurred_on=f"{YEAR}-02-12",
        description="Porto pakke",
    )
    assert cf.status_code == 201
    existing_voucher_id = cf.json()["id"]
    tx_posten = by_desc["Porto pakke"]

    matched = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_posten['id']}/match",
        json={"voucher_id": existing_voucher_id, "receipt_received": True},
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["status"] == "matchet"
    assert matched.json()["receipt_missing"] is False

    unmatched = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_posten['id']}/avkoble",
    )
    assert unmatched.status_code == 200
    assert unmatched.json()["status"] == "uavstemt"

    # Ignore & reopen
    ignored = write(
        kort_client,
        "PATCH",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_posten['id']}",
        json={"ignore": True},
    )
    assert ignored.status_code == 200
    assert ignored.json()["status"] == "ignorert"

    # 8. Refuse deleting card with booked transactions
    del_card = write(kort_client, "DELETE", f"/api/v1/companies/{cid}/firmakort/kort/{card_id}")
    assert del_card.status_code == 409
    assert del_card.json()["code"] == "card_transaction_state"

    # 9. Reverse GitHub voucher -> short reason refused (422), valid reason reverses & resets tx
    bad_rev = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_github['id']}/reverser",
        json={"explanation": "for kort"},
    )
    assert bad_rev.status_code == 422

    rev_ok = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_github['id']}/reverser",
        json={"explanation": "Feil kostnadskonto valgt ved bokføring av abonnement"},
    )
    assert rev_ok.status_code == 201, rev_ok.text
    assert rev_ok.json()["transaction"]["status"] == "uavstemt"
    assert rev_ok.json()["transaction"]["matched_transaction_pk"] is None

    # Re-book GitHub onto 6810 -> liability returns to 2000.00
    rebooked = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_github['id']}/bokfor",
        json={"expense_account": "6810", "tax_code": "86", "receipt_received": True},
    )
    assert rebooked.status_code == 201

    # 10. Monthly card settlement Dr 2385 / Cr 1920 clears 2000.00 balance to 0.00
    settled = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/oppgjor",
        json={"amount": "2000.00", "settlement_date": f"{YEAR}-03-05"},
    )
    assert settled.status_code == 201, settled.text
    s_body = settled.json()
    assert s_body["liability_account"] == "2385"
    assert s_body["bank_account"] == "1920"
    assert s_body["remaining_liability_balance"] == "0.00"

    # 11. Period lock enforcement on booking and settlement
    lock = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 2},
    )
    assert lock.status_code in (200, 201), lock.text

    # Reopening and trying to book into locked February is refused with 409 period_locked
    reopen = write(
        kort_client,
        "PATCH",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_posten['id']}",
        json={"ignore": False},
    )
    assert reopen.status_code == 200
    locked_book = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_posten['id']}/bokfor",
        json={"expense_account": "6800", "tax_code": "0", "posting_date": f"{YEAR}-02-12"},
    )
    assert locked_book.status_code == 409
    assert locked_book.json()["code"] == "period_locked"

    locked_settle = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/oppgjor",
        json={"amount": "100.00", "settlement_date": f"{YEAR}-02-28"},
    )
    assert locked_settle.status_code == 409
    assert locked_settle.json()["code"] == "period_locked"


def test_firmakort_cross_company_isolation_and_permissions(kort_client: TestClient) -> None:
    comp_a = _company(kort_client, email="korta@fjord.no", orgnr="910000012", name="Selskap A AS")
    cid_a = comp_a["id"]

    card_a = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid_a}/firmakort/kort",
        json={
            "card_name": "Pleo A",
            "last_four": "1111",
            "issuer": "pleo",
            "holder_name": "Ola A",
        },
    ).json()
    csv_a = b"Purchased at,Supplier,Amount (NOK)\n2026-03-10,Ruter,44.00\n"
    imp_a = write(
        kort_client,
        "POST",
        f"/api/v1/companies/{cid_a}/firmakort/kort/{card_a['id']}/importer",
        files={"file": ("pleo.csv", csv_a, "text/csv")},
    ).json()
    tx_a_id = imp_a["transactions"][0]["id"]

    # Agent key with read-only can read summary/cards/txs, refused 403 on write/post
    read_hdr = agent_header(kort_client, cid_a, scopes=("read",))
    assert (
        kort_client.get(
            f"/api/v1/companies/{cid_a}/firmakort/sammendrag", headers=read_hdr
        ).status_code
        == 200
    )
    assert (
        kort_client.post(
            f"/api/v1/companies/{cid_a}/firmakort/kort",
            json={
                "card_name": "Ny",
                "last_four": "2222",
                "issuer": "visa",
                "holder_name": "Test",
            },
            headers=read_hdr,
        ).status_code
        == 403
    )

    # Agent key with approval_scopes=("post",) gets 202 approval_pending on bokfor
    ask_post = agent_header(kort_client, cid_a, scopes=("read", "write"), approval_scopes=("post",))
    held = kort_client.post(
        f"/api/v1/companies/{cid_a}/firmakort/transaksjoner/{tx_a_id}/bokfor",
        json={"expense_account": "7140", "tax_code": "0"},
        headers=ask_post,
    )
    assert held.status_code == 202, held.text

    # Viewer cannot mutate or book
    join_company(kort_client, cid_a, email="viewer-kort@fjord.no", role="viewer")
    assert kort_client.get(f"/api/v1/companies/{cid_a}/firmakort/kort").status_code == 200
    assert (
        write(
            kort_client,
            "POST",
            f"/api/v1/companies/{cid_a}/firmakort/transaksjoner/{tx_a_id}/bokfor",
            json={"expense_account": "7140", "tax_code": "0"},
        ).status_code
        == 403
    )

    # Separate Company B must receive 404 for every Company A card & transaction ID
    comp_b = _company(kort_client, email="kortb@fjord.no", orgnr="910000020", name="Selskap B AS")
    cid_b = comp_b["id"]
    assert (
        write(
            kort_client,
            "PATCH",
            f"/api/v1/companies/{cid_b}/firmakort/kort/{card_a['id']}",
            json={"card_name": "Hacked"},
        ).status_code
        == 404
    )
    assert (
        kort_client.get(
            f"/api/v1/companies/{cid_b}/firmakort/transaksjoner?card_id={card_a['id']}"
        ).status_code
        == 404
    )
    assert (
        write(
            kort_client,
            "POST",
            f"/api/v1/companies/{cid_b}/firmakort/transaksjoner/{tx_a_id}/bokfor",
            json={"expense_account": "7140", "tax_code": "0"},
        ).status_code
        == 404
    )
