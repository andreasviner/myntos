"""Supplier invoices & accounts payable (leverandørreskontro) end-to-end tests.

Covers single & multi-line booking onto 2400 in journal KJOP, VAT splits,
supplier credit notes, derived payment states (ubetalt, delvis_betalt, betalt,
forfalt, reversert), full and partial payments, overpayment and future-date
refusals, payment reversals automatically reopening bills, invoice reversals,
bilag attachment archiving, bank statement outgoing matching & settlement,
Mottatt EHF & email booking as unpaid supplier invoices, GDPR erasure
tombstone/has_books, and sibling-company isolation.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.leverandor.service import today_in_norway
from tests.conftest import (
    PASSWORD,
    insert_incoming_ehf,
    insert_incoming_mail,
    join_company,
    register,
    write,
)

THIS_YEAR = utc_now().year
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
CAMT_MARCH = (Path(__file__).parent / "fixtures" / "bank" / "camt053_v02_mars.xml").read_bytes()

ORG_A = "910000004"
ORG_B = "910000012"
SUPPLIER_ORGNR = "915933149"


def _setup_company(
    client: TestClient,
    *,
    email: str = "kari@example.no",
    orgnr: str = ORG_A,
    vat_registered: bool = True,
    bank_account: str | None = "15062033158",
    first_financial_year: int = THIS_YEAR,
) -> dict[str, Any]:
    session = register(client, email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    payload: dict[str, Any] = {
        "organization_id": org_id,
        "orgnr": orgnr,
        "name": "Nordmann Drift AS",
        "first_financial_year": first_financial_year,
        "vat_registered": vat_registered,
    }
    if bank_account is not None:
        payload["bank_account"] = bank_account
    res = write(client, "POST", "/api/v1/companies", json=payload)
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _create_supplier(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Kontorland AS",
    orgnr: str | None = SUPPLIER_ORGNR,
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": name, "orgnr": orgnr},
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _voucher_lines(client: TestClient, company_id: int, voucher_id: int) -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR})
    assert res.status_code == 200, res.text
    for row in res.json()["vouchers"]:
        if row["id"] == voucher_id:
            return list(row["lines"])
    raise AssertionError(f"voucher {voucher_id} not found in bilag")


# --- Registration, multi-line posting, VAT & bilag -------------------------------


def test_single_and_multiline_supplier_invoice_posting_and_bilag(client: TestClient) -> None:
    company = _setup_company(client)
    supplier = _create_supplier(client, company["id"], name="Leverandør Nord AS")
    today = today_in_norway()
    due = today + timedelta(days=14)

    # Multi-line supplier invoice: 1 250.00 (25% VAT -> 1000 net + 250 VAT)
    # + 500.00 (0% VAT -> 500 net) = 1 750.00 total credited to 2400.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "2026-4201",
            "invoice_date": today.isoformat(),
            "due_date": due.isoformat(),
            "payment_reference": "12345678901",
            "supplier_bank_account": "1506.20.33158",
            "lines": [
                {
                    "type_code": "varekjop",
                    "gross_amount": "1250.00",
                    "tax_code": "1",
                    "description": "Kontorutstyr",
                },
                {
                    "type_code": "forsikring",
                    "gross_amount": "500.00",
                    "tax_code": "0",
                    "description": "Forsikring",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    inv = created.json()
    assert inv["gross_amount"] == "1750.00"
    assert inv["paid_amount"] == "0.00"
    assert inv["outstanding"] == "1750.00"
    assert inv["payment_state"] == "ubetalt"
    assert inv["overdue"] is False
    assert inv["supplier_bank_account"] == "15062033158"
    assert inv["payment_reference"] == "12345678901"
    assert len(inv["lines"]) == 2

    # Verify double entry in bilagsjournal:
    # D 4000 (1000) + D 2710 (250) + D 7500 (500) / K 2400 (1750).
    lines = _voucher_lines(client, company["id"], inv["voucher_id"])
    by_acct = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines}
    assert ("2400", "0.00", "1750.00") in by_acct
    assert ("4000", "1000.00", "0.00") in by_acct
    assert ("2710", "250.00", "0.00") in by_acct
    assert ("7500", "500.00", "0.00") in by_acct
    payables_line = next(ln for ln in lines if ln["account_number"] == "2400")
    assert payables_line["party_name"] == "Leverandør Nord AS"

    # Cashflow summary reflects input VAT (250.00) immediately, while cash out stays 0.00.
    summary = client.get(
        f"/api/v1/companies/{company['id']}/cashflow/summary",
        params={"financial_year": THIS_YEAR},
    ).json()
    assert summary["input_vat"] == "250.00"
    assert summary["total_out"] == "0.00"

    # Attach PDF bilag to the supplier invoice and read it back.
    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/dokument",
        files={"file": ("faktura-4201.pdf", PDF_BYTES, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    att_id = uploaded.json()["id"]

    fetched = client.get(
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}"
    ).json()
    assert [a["id"] for a in fetched["attachments"]] == [att_id]
    downloaded = client.get(f"/api/v1/companies/{company['id']}/dokument/{att_id}")
    assert downloaded.status_code == 200
    assert downloaded.content == PDF_BYTES


def test_non_vat_registered_company_books_full_gross_without_2710(client: TestClient) -> None:
    company = _setup_company(client, vat_registered=False)
    supplier = _create_supplier(client, company["id"])
    today = today_in_norway()

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "NV-1",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "type_code": "varekjop",
            "gross_amount": "1250.00",
        },
    )
    assert res.status_code == 201, res.text
    lines = _voucher_lines(client, company["id"], res.json()["voucher_id"])
    accounts = {ln["account_number"] for ln in lines}
    assert "2710" not in accounts
    assert any(ln["account_number"] == "4000" and ln["debit"] == "1250.00" for ln in lines)
    assert any(ln["account_number"] == "2400" and ln["credit"] == "1250.00" for ln in lines)


def test_validation_refusals_on_register(client: TestClient) -> None:
    company = _setup_company(client)
    supplier = _create_supplier(client, company["id"])
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        json={"party_type": "kunde", "name": "Kunde AS"},
    ).json()
    today = today_in_norway()

    # Customer instead of supplier -> 422 not_a_supplier
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": customer["id"],
            "invoice_number": "1",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "type_code": "varekjop",
            "gross_amount": "100.00",
        },
    )
    assert r1.status_code == 422
    assert r1.json()["code"] == "not_a_supplier"

    # Bad mod-11 bank account -> 422 invalid_bank_account
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "2",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "supplier_bank_account": "15062033159",
            "type_code": "varekjop",
            "gross_amount": "100.00",
        },
    )
    assert r2.status_code == 422
    assert r2.json()["code"] == "invalid_bank_account"

    # due_date < invoice_date -> 422 invalid_supplier_invoice
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "3",
            "invoice_date": today.isoformat(),
            "due_date": (today - timedelta(days=1)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "100.00",
        },
    )
    assert r3.status_code == 422
    assert r3.json()["code"] == "invalid_supplier_invoice"

    # Unsupported currency -> 422 unsupported_currency
    r4 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "4",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "currency": "ZZZ",
            "type_code": "varekjop",
            "gross_amount": "100.00",
        },
    )
    assert r4.status_code == 422
    assert r4.json()["code"] == "unsupported_currency"

    # Sales category on supplier invoice -> 422 invalid_supplier_invoice
    r5 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "5",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "type_code": "salg_hoy_sats",
            "gross_amount": "100.00",
        },
    )
    assert r5.status_code == 422
    assert r5.json()["code"] == "invalid_supplier_invoice"


# --- Supplier credit notes -------------------------------------------------------


def test_supplier_credit_note_flips_debit_credit_and_refund_settles_it(client: TestClient) -> None:
    company = _setup_company(client)
    supplier = _create_supplier(client, company["id"])
    today = today_in_norway()

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "KN-99",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "is_credit_note": True,
            "lines": [{"type_code": "varekjop", "gross_amount": "625.00", "tax_code": "1"}],
        },
    )
    assert res.status_code == 201, res.text
    cn = res.json()
    assert cn["is_credit_note"] is True
    assert cn["payment_state"] == "ubetalt"

    # Flipped entry: D 2400 (625) / K 4000 (500) + K 2710 (125)
    lines = _voucher_lines(client, company["id"], cn["voucher_id"])
    by_acct = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines}
    assert ("2400", "625.00", "0.00") in by_acct
    assert ("4000", "0.00", "500.00") in by_acct
    assert ("2710", "0.00", "125.00") in by_acct

    # Summary nets the credit note against payables (-625.00).
    listed = client.get(f"/api/v1/companies/{company['id']}/leverandorfakturaer").json()
    assert listed["unpaid_total"] == "-625.00"

    # Supplier refunds 625.00 to bank (D 1920 / K 2400) -> settled.
    settled = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{cn['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "625.00", "payment_method": "bank"},
    )
    assert settled.status_code == 201, settled.text
    assert settled.json()["payment_state"] == "betalt"
    assert settled.json()["outstanding"] == "0.00"
    pay_voucher_id = settled.json()["payments"][0]["voucher_id"]
    pay_lines = _voucher_lines(client, company["id"], pay_voucher_id)
    assert any(ln["account_number"] == "1920" and ln["debit"] == "625.00" for ln in pay_lines)
    assert any(ln["account_number"] == "2400" and ln["credit"] == "625.00" for ln in pay_lines)


# --- Partial/full payments, overdue state, reversals -----------------------------


def test_payments_overdue_reversal_and_payment_reversal_reopens_bill(client: TestClient) -> None:
    today = today_in_norway()
    past_invoice = date(THIS_YEAR, 1, 5)
    past_due = date(THIS_YEAR, 1, 15)
    # Ensure due_date is strictly in the past relative to today_in_norway().
    if past_due >= today:
        past_invoice = today - timedelta(days=10)
        past_due = today - timedelta(days=2)
    company = _setup_company(client, first_financial_year=past_invoice.year)
    supplier = _create_supplier(client, company["id"])

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "OV-100",
            "invoice_date": past_invoice.isoformat(),
            "due_date": past_due.isoformat(),
            "type_code": "datakostnad",
            "gross_amount": "1000.00",
            "tax_code": "1",
        },
    ).json()
    assert inv["payment_state"] == "forfalt"
    assert inv["overdue"] is True

    # Appears in both ubetalt and forfalt filters with matching totals.
    for tab in ("ubetalt", "forfalt"):
        listing = client.get(
            f"/api/v1/companies/{company['id']}/leverandorfakturaer", params={"status": tab}
        ).json()
        assert [item["id"] for item in listing["items"]] == [inv["id"]]
        assert listing["unpaid_total"] == "1000.00"
        assert listing["overdue_total"] == "1000.00"
        assert listing["overdue_count"] == 1

    # Future payment date -> 422 payment_in_future.
    future = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": (today + timedelta(days=1)).isoformat(), "amount": "500.00"},
    )
    assert future.status_code == 422
    assert future.json()["code"] == "payment_in_future"

    # Overpayment -> 422 payment_exceeds_outstanding.
    over = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "1000.01"},
    )
    assert over.status_code == 422
    assert over.json()["code"] == "payment_exceeds_outstanding"

    # Partial payment of 400.00 -> still overdue with 600.00 outstanding.
    p1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "400.00", "payment_method": "bank"},
    )
    assert p1.status_code == 201, p1.text
    assert p1.json()["paid_amount"] == "400.00"
    assert p1.json()["outstanding"] == "600.00"
    pay1_voucher_id = p1.json()["payments"][0]["voucher_id"]

    # Cannot reverse supplier invoice while a payment stands -> 409 supplier_invoice_has_payments.
    blocked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/reversering",
    )
    assert blocked_rev.status_code == 409
    assert blocked_rev.json()["code"] == "supplier_invoice_has_payments"

    # Cannot edit/replace payment voucher in cashflow register -> 409 cannot_reverse_here.
    blocked_edit = write(
        client,
        "PUT",
        f"/api/v1/companies/{company['id']}/cashflow/{pay1_voucher_id}",
        json={
            "type_code": "datakostnad",
            "occurred_on": today.isoformat(),
            "gross_amount": "400.00",
            "description": "Prøver å endre",
        },
    )
    assert blocked_edit.status_code == 409
    assert blocked_edit.json()["code"] == "cannot_reverse_here"

    # Cannot reverse KJOP purchase voucher through /cashflow -> 409 cannot_reverse_here.
    blocked_kjop = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/cashflow/{inv['voucher_id']}/reversal",
    )
    assert blocked_kjop.status_code == 409
    assert blocked_kjop.json()["code"] == "cannot_reverse_here"

    # Pay remaining 600.00 -> betalt.
    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "600.00", "payment_method": "bank"},
    )
    assert p2.status_code == 201, p2.text
    assert p2.json()["payment_state"] == "betalt"
    assert p2.json()["outstanding"] == "0.00"
    pay2_voucher_id = p2.json()["payments"][1]["voucher_id"]

    # Paying already paid invoice -> 409 supplier_invoice_not_payable.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "1.00"},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "supplier_invoice_not_payable"

    # Reverse both payments via /cashflow/{voucher_id}/reversal -> bill becomes unpaid again!
    for vid in (pay1_voucher_id, pay2_voucher_id):
        rev_pay = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/cashflow/{vid}/reversal",
        )
        assert rev_pay.status_code == 201, rev_pay.text

    reopened = client.get(
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}"
    ).json()
    assert reopened["paid_amount"] == "0.00"
    assert reopened["outstanding"] == "1000.00"
    assert reopened["payments"] == []
    assert reopened["payment_state"] == "forfalt"

    # Now reversing the supplier invoice itself succeeds!
    rev_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/reversering",
    )
    assert rev_inv.status_code == 201, rev_inv.text
    assert rev_inv.json()["payment_state"] == "reversert"
    assert rev_inv.json()["outstanding"] == "0.00"
    assert rev_inv.json()["reversed_by_voucher_id"] is not None

    # Double reversal refused -> 409 supplier_invoice_already_reversed.
    rev_twice = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/reversering",
    )
    assert rev_twice.status_code == 409
    assert rev_twice.json()["code"] == "supplier_invoice_already_reversed"

    # Paying a reversed invoice refused -> 409 supplier_invoice_not_payable.
    pay_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "100.00"},
    )
    assert pay_rev.status_code == 409
    assert pay_rev.json()["code"] == "supplier_invoice_not_payable"


def test_partial_payment_before_due_date_has_delvis_betalt_state(client: TestClient) -> None:
    company = _setup_company(client)
    supplier = _create_supplier(client, company["id"])
    today = today_in_norway()
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "PART-1",
            "invoice_date": today.isoformat(),
            "due_date": (today + timedelta(days=30)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "1000.00",
        },
    ).json()
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "250.00"},
    )
    assert paid.status_code == 201, paid.text
    assert paid.json()["payment_state"] == "delvis_betalt"
    assert paid.json()["overdue"] is False
    assert paid.json()["outstanding"] == "750.00"


# --- Bank reconciliation integration ---------------------------------------------


def test_bank_outgoing_line_matches_and_settles_supplier_invoice(client: TestClient) -> None:
    company = _setup_company(client, bank_account="15062033158", first_financial_year=2026)
    # Import March camt.053 statement containing outgoing Kontorland AS line (1250.00, 2026-03-14)
    # and incoming Kunde AS line.
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/kontoutskrifter",
        files={"file": ("mars.xml", CAMT_MARCH, "application/xml")},
    )
    assert imported.status_code == 201, imported.text

    lines = client.get(f"/api/v1/companies/{company['id']}/bank/linjer").json()
    outgoing = next(ln for ln in lines if ln["direction"] == "ut" and ln["amount"] == "1250.00")
    incoming = next(ln for ln in lines if ln["direction"] == "inn")

    supplier = _create_supplier(client, company["id"], name="Kontorland AS")
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "KONTOR-77",
            "invoice_date": outgoing["booking_date"],
            "due_date": outgoing["booking_date"],
            "payment_reference": outgoing["kid"],
            "type_code": "kontorrekvisita",
            "gross_amount": "1250.00",
            "tax_code": "1",
        },
    ).json()

    # Listing unmatched bank lines proposes the open supplier invoice!
    refreshed = client.get(
        f"/api/v1/companies/{company['id']}/bank/linjer", params={"status": "uavstemt"}
    ).json()
    out_line = next(ln for ln in refreshed if ln["id"] == outgoing["id"])
    assert out_line["supplier_invoice_suggestions"], out_line
    top = out_line["supplier_invoice_suggestions"][0]
    assert top["supplier_invoice_id"] == inv["id"]
    assert top["confidence"] == "sterk"

    # Incoming line cannot pay a normal supplier invoice -> 422 bank_match_mismatch.
    wrong_dir = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{incoming['id']}/leverandorfaktura/{inv['id']}",
    )
    assert wrong_dir.status_code == 422
    assert wrong_dir.json()["code"] == "bank_match_mismatch"

    # Settle supplier invoice directly from the outgoing bank line!
    settled = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bank/linjer/{outgoing['id']}/leverandorfaktura/{inv['id']}",
    )
    assert settled.status_code == 201, settled.text
    assert settled.json()["match_kind"] == "opprettet"
    assert settled.json()["voucher_id"] is not None

    # Supplier invoice is now betalt with the bank line's booking date & amount.
    after = client.get(f"/api/v1/companies/{company['id']}/leverandorfakturaer/{inv['id']}").json()
    assert after["payment_state"] == "betalt"
    assert after["paid_amount"] == "1250.00"
    assert after["outstanding"] == "0.00"
    assert after["payments"][0]["paid_on"] == outgoing["booking_date"]


# --- Mottatt (EHF & email) -> unpaid supplier invoice ----------------------------


def test_mottatt_ehf_and_email_book_as_unpaid_supplier_invoice(client: TestClient) -> None:
    company = _setup_company(client, first_financial_year=2026)
    ehf_id = insert_incoming_ehf(client, company["id"])

    # Book received EHF as an unpaid supplier invoice onto 2400!
    booked_ehf = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/peppol/innkommende/{ehf_id}/bokfor",
        json={
            "type_code": "datakostnad",
            "as_supplier_invoice": True,
            "due_date": f"{THIS_YEAR}-12-15",
            "payment_reference": "00012345678",
        },
    )
    assert booked_ehf.status_code == 201, booked_ehf.text
    ehf_data = booked_ehf.json()
    assert ehf_data["status"] == "bokfort"
    assert ehf_data["supplier_invoice_id"] is not None

    ap_from_ehf = client.get(
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{ehf_data['supplier_invoice_id']}"
    ).json()
    assert ap_from_ehf["invoice_number"] == "LEV-2026-001"
    assert ap_from_ehf["supplier_name"] == "Hemmelig Leverandør AS"
    assert ap_from_ehf["due_date"] == f"{THIS_YEAR}-12-15"
    assert ap_from_ehf["payment_reference"] == "00012345678"
    assert ap_from_ehf["supplier_bank_account"] == "15062033158"
    assert ap_from_ehf["gross_amount"] == "1250.00"
    assert len(ap_from_ehf["attachments"]) == 1  # EHF PDF archived automatically!

    # Now test received email invoice booked as unpaid supplier invoice.
    mail_id = insert_incoming_mail(
        client,
        company["id"],
        sender_email="faktura@leverandor.no",
        subject="Faktura 8802",
        filename="faktura-8802.pdf",
        content=PDF_BYTES,
    )
    # Missing party_id/invoice_number rejected when as_supplier_invoice=True.
    missing = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-04-01",
            "gross_amount": "1250.00",
            "as_supplier_invoice": True,
        },
    )
    assert missing.status_code == 422
    assert missing.json()["code"] == "mail_document_invalid"

    supplier = _create_supplier(client, company["id"], name="Rådgiver AS", orgnr=None)
    booked_mail = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-04-01",
            "gross_amount": "1250.00",
            "party_id": supplier["id"],
            "as_supplier_invoice": True,
            "invoice_number": "8802",
            "due_date": f"{THIS_YEAR}-04-20",
            "payment_reference": "99887766",
        },
    )
    assert booked_mail.status_code == 201, booked_mail.text
    mail_data = booked_mail.json()
    assert mail_data["status"] == "bokfort"
    assert mail_data["supplier_invoice_id"] is not None

    ap_from_mail = client.get(
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{mail_data['supplier_invoice_id']}"
    ).json()
    assert ap_from_mail["invoice_number"] == "8802"
    assert ap_from_mail["due_date"] == f"{THIS_YEAR}-04-20"
    assert ap_from_mail["payment_reference"] == "99887766"
    assert len(ap_from_mail["attachments"]) == 1


# --- GDPR erasure tombstone & sibling company isolation --------------------------


def test_gdpr_erasure_keeps_tombstone_for_supplier_invoice_author(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="eier@example.no")
    supplier = _create_supplier(client, company["id"])
    join_company(client, company["id"], email="medlem@example.no", role="member")

    # Member creates a supplier invoice.
    today = today_in_norway()
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "GDPR-1",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "type_code": "varekjop",
            "gross_amount": "250.00",
        },
    )
    assert inv.status_code == 201, inv.text
    author_id = inv.json()["created_by_id"]

    # Member erases their account -> keeps_name=True (tombstone preserved).
    plan = client.get("/api/v1/account/erasure").json()
    assert plan["blocked"] is False
    assert plan["keeps_name"] is True
    erased = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased.status_code == 204

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT email, full_name, deleted_at FROM app_user WHERE id = :uid"),
                {"uid": author_id},
            ).one()
            assert row.email.endswith("@erased.invalid")
            assert row.full_name
            assert row.deleted_at is not None
    finally:
        engine.dispose()


def test_cross_company_party_rejected_on_supplier_invoice(client: TestClient) -> None:
    session = register(client, "regnskap@example.no")
    org_id = session["memberships"][0]["organization_id"]
    comp_a = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORG_A,
            "name": "Klient A AS",
            "first_financial_year": THIS_YEAR,
        },
    ).json()
    comp_b = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORG_B,
            "name": "Klient B AS",
            "first_financial_year": THIS_YEAR,
        },
    ).json()

    supplier_b = _create_supplier(client, comp_b["id"], name="B Leverandør AS")
    today = today_in_norway()
    smuggled = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/leverandorfakturaer",
        json={
            "party_id": supplier_b["id"],
            "invoice_number": "SMUGGLE-1",
            "invoice_date": today.isoformat(),
            "due_date": today.isoformat(),
            "type_code": "varekjop",
            "gross_amount": "500.00",
        },
    )
    assert smuggled.status_code == 404
    assert smuggled.json()["code"] == "party_not_found"
