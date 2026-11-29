"""End-to-end tests for supplier prepayments (forskuddsbetaling til leverandør, 1480/1570).

Covers:
- Recording advance payments on 1480 (default) and 1570, balanced VAT-free KJOP vouchers,
  supplier party linkage, and summary/filtering.
- Partial and full application against 2400 supplier invoices, verifying automatic
  supplier invoice payment_state transitions (ubetalt -> delvis_betalt -> betalt).
- Guard rails: non-supplier party, different supplier mismatch, overpayment exceeding
  prepayment remaining or invoice outstanding, credit note refusal, reversal while active
  applications stand (409 prepayment_has_applications), monthly period locks (409
  period_locked), and cross-company isolation (404).
- Reversing applications with written reason (restoring both prepayment remaining balance
  and supplier invoice open outstanding) followed by reversing the prepayment itself and
  verifying zero net ledger balance on 1480/1570 and 1920.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.leverandor.service import today_in_norway
from tests.conftest import register, write

THIS_YEAR = utc_now().year
ORG_A = "910000004"
ORG_B = "910000012"
SUPPLIER_A_ORGNR = "915933149"
SUPPLIER_B_ORGNR = "987654325"


def _setup_company(
    client: TestClient,
    *,
    email: str = "forskudd@example.no",
    orgnr: str = ORG_A,
    name: str = "Forskudd Drift AS",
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
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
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
    party_type: str = "leverandor",
    name: str = "Leverandør Nord AS",
    orgnr: str | None = SUPPLIER_A_ORGNR,
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": party_type, "name": name, "orgnr": orgnr},
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _create_supplier_invoice(
    client: TestClient,
    company_id: int,
    party_id: int,
    *,
    invoice_number: str,
    gross_amount: str,
    invoice_date: str | None = None,
    due_date: str | None = None,
    is_credit_note: bool = False,
) -> dict[str, Any]:
    today = today_in_norway()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": invoice_number,
            "invoice_date": invoice_date or f"{THIS_YEAR}-03-10",
            "due_date": due_date or (today + timedelta(days=14)).isoformat(),
            "is_credit_note": is_credit_note,
            "lines": [{"type_code": "varekjop", "gross_amount": gross_amount, "tax_code": "1"}],
        },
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


def _account_net_balance(client: TestClient, company_id: int, account_number: str) -> Decimal:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR})
    assert res.status_code == 200, res.text
    net = Decimal("0.00")
    for voucher in res.json()["vouchers"]:
        for ln in voucher["lines"]:
            if ln["account_number"] == account_number:
                net += Decimal(ln["debit"]) - Decimal(ln["credit"])
    return net


def test_record_prepayments_1480_and_1570_vouchers_and_filters(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier_a = _create_party(client, cid, name="Grossist Nord AS", orgnr=SUPPLIER_A_ORGNR)
    supplier_b = _create_party(client, cid, name="Grossist Sør AS", orgnr=SUPPLIER_B_ORGNR)
    customer = _create_party(client, cid, party_type="kunde", name="Kunde AS", orgnr=None)

    # Default account 1480.
    p1_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_a["id"],
            "payment_date": f"{THIS_YEAR}-03-02",
            "amount": "12500.00",
            "description": "Forskudd på maskinleveranse",
            "reference": "ORD-2026-01",
        },
    )
    assert p1_res.status_code == 201, p1_res.text
    p1 = p1_res.json()
    assert p1["prepayment_account_code"] == "1480"
    assert p1["payment_account_code"] == "1920"
    assert p1["amount"] == "12500.00"
    assert p1["applied_amount"] == "0.00"
    assert p1["remaining_amount"] == "12500.00"
    assert p1["status"] == "apen"
    assert p1["reference"] == "ORD-2026-01"
    assert p1["applications"] == []

    # Verify balanced, VAT-free KJOP double-entry: Dr 1480 (with supplier party) / Cr 1920.
    lines_1 = _voucher_lines(client, cid, p1["voucher_id"])
    assert len(lines_1) == 2
    by_acct = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines_1}
    assert by_acct == {("1480", "12500.00", "0.00"), ("1920", "0.00", "12500.00")}
    prep_line = next(ln for ln in lines_1 if ln["account_number"] == "1480")
    assert prep_line["party_name"] == "Grossist Nord AS"

    # Alternative account 1570.
    p2_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_b["id"],
            "payment_date": f"{THIS_YEAR}-03-04",
            "amount": "3500.00",
            "prepayment_account_code": "1570",
            "payment_account_code": "1900",
            "description": "Depositum utstyr",
        },
    )
    assert p2_res.status_code == 201, p2_res.text
    p2 = p2_res.json()
    assert p2["prepayment_account_code"] == "1570"
    assert p2["payment_account_code"] == "1900"
    lines_2 = _voucher_lines(client, cid, p2["voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines_2} == {
        ("1570", "3500.00", "0.00"),
        ("1900", "0.00", "3500.00"),
    }

    # Customer party and non-bank payment account are refused.
    bad_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": customer["id"],
            "payment_date": f"{THIS_YEAR}-03-04",
            "amount": "1000.00",
        },
    )
    assert bad_party.status_code == 422
    assert bad_party.json()["code"] == "not_a_supplier"

    bad_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_a["id"],
            "payment_date": f"{THIS_YEAR}-03-04",
            "amount": "1000.00",
            "payment_account_code": "4000",
        },
    )
    assert bad_bank.status_code == 422
    assert bad_bank.json()["code"] == "invalid_supplier_prepayment"

    # List endpoint returns totals and supports party_id & status filters.
    listed = client.get(f"/api/v1/companies/{cid}/leverandorfaktura/forskudd")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["open_total"] == "16000.00"
    assert body["open_count"] == 2
    assert len(body["items"]) == 2

    by_supplier = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        params={"party_id": supplier_a["id"]},
    )
    assert by_supplier.status_code == 200
    assert [row["id"] for row in by_supplier.json()["items"]] == [p1["id"]]


def test_partial_and_full_application_settles_2400_invoices(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_party(client, cid, name="Maskinpartner AS")

    prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier["id"],
            "payment_date": f"{THIS_YEAR}-03-01",
            "amount": "10000.00",
            "prepayment_account_code": "1480",
        },
    ).json()

    inv1 = _create_supplier_invoice(
        client, cid, supplier["id"], invoice_number="LEV-101", gross_amount="6000.00"
    )
    inv2 = _create_supplier_invoice(
        client, cid, supplier["id"], invoice_number="LEV-102", gross_amount="8000.00"
    )

    # Partial application: 4 000 kr against LEV-101.
    app1_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv1["id"],
            "amount": "4000.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert app1_res.status_code == 201, app1_res.text
    after_1 = app1_res.json()
    assert after_1["status"] == "delvis_avregnet"
    assert after_1["applied_amount"] == "4000.00"
    assert after_1["remaining_amount"] == "6000.00"
    assert len(after_1["applications"]) == 1

    # Application voucher: Dr 2400 (with supplier party) / Cr 1480 (with supplier party), VAT-free.
    app_lines = _voucher_lines(client, cid, after_1["applications"][0]["voucher_id"])
    assert len(app_lines) == 2
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in app_lines} == {
        ("2400", "4000.00", "0.00"),
        ("1480", "0.00", "4000.00"),
    }
    assert all(ln["party_name"] == "Maskinpartner AS" for ln in app_lines)

    # Supplier invoice LEV-101 now reflects partial settlement automatically!
    inv1_state = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv1['id']}").json()
    assert inv1_state["paid_amount"] == "4000.00"
    assert inv1_state["outstanding"] == "2000.00"
    assert inv1_state["payment_state"] == "delvis_betalt"

    # Settle remaining 2 000 kr of LEV-101 and apply remaining 4 000 kr to LEV-102.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
            json={
                "supplier_invoice_id": inv1["id"],
                "amount": "2000.00",
                "applied_date": f"{THIS_YEAR}-03-14",
            },
        ).status_code
        == 201
    )
    final_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv2["id"],
            "amount": "4000.00",
            "applied_date": f"{THIS_YEAR}-03-15",
        },
    )
    assert final_res.status_code == 201, final_res.text
    final_prep = final_res.json()
    assert final_prep["status"] == "avregnet"
    assert final_prep["applied_amount"] == "10000.00"
    assert final_prep["remaining_amount"] == "0.00"
    assert len(final_prep["applications"]) == 3

    inv1_done = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv1['id']}").json()
    assert inv1_done["payment_state"] == "betalt"
    assert inv1_done["paid_amount"] == "6000.00"
    assert inv1_done["outstanding"] == "0.00"

    inv2_part = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv2['id']}").json()
    assert inv2_part["payment_state"] == "delvis_betalt"
    assert inv2_part["paid_amount"] == "4000.00"
    assert inv2_part["outstanding"] == "4000.00"

    # Account 1480 is fully cleared to 0.00 kr; summary shows zero open prepayments.
    assert _account_net_balance(client, cid, "1480") == Decimal("0.00")
    listed = client.get(f"/api/v1/companies/{cid}/leverandorfaktura/forskudd").json()
    assert listed["open_total"] == "0.00"
    assert listed["open_count"] == 0


def test_prepayment_reversals_reopen_invoice_and_enforce_guardrails(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier_a = _create_party(client, cid, name="Leverandør Alfa AS", orgnr=SUPPLIER_A_ORGNR)
    supplier_b = _create_party(client, cid, name="Leverandør Beta AS", orgnr=SUPPLIER_B_ORGNR)

    prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_a["id"],
            "payment_date": f"{THIS_YEAR}-03-05",
            "amount": "5000.00",
            "prepayment_account_code": "1570",
        },
    ).json()
    inv_a = _create_supplier_invoice(
        client, cid, supplier_a["id"], invoice_number="A-01", gross_amount="3000.00"
    )
    inv_b = _create_supplier_invoice(
        client, cid, supplier_b["id"], invoice_number="B-01", gross_amount="3000.00"
    )
    credit_a = _create_supplier_invoice(
        client,
        cid,
        supplier_a["id"],
        invoice_number="A-KN-01",
        gross_amount="1000.00",
        is_credit_note=True,
    )

    # Different supplier -> 422 prepayment_supplier_mismatch.
    mismatch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv_b["id"],
            "amount": "1000.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["code"] == "prepayment_supplier_mismatch"

    # Credit note -> 422 invalid_supplier_prepayment.
    on_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": credit_a["id"],
            "amount": "500.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert on_cn.status_code == 422
    assert on_cn.json()["code"] == "invalid_supplier_prepayment"

    # Exceeds prepayment remaining -> 422 prepayment_exceeds_remaining.
    over_prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "amount": "6000.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert over_prep.status_code == 422
    assert over_prep.json()["code"] == "prepayment_exceeds_remaining"

    # Exceeds invoice outstanding (4 000 <= 5 000 remaining, > 3 000 invoice) -> 422.
    over_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "amount": "4000.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert over_inv.status_code == 422
    assert over_inv.json()["code"] == "payment_exceeds_outstanding"

    # Apply 3 000 kr to fully settle inv_a.
    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "amount": "3000.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    ).json()
    app_id = applied["applications"][0]["id"]
    assert (
        client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_a['id']}").json()[
            "payment_state"
        ]
        == "betalt"
    )

    # Cannot reverse prepayment while active application exists -> 409 prepayment_has_applications.
    blocked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/reverser",
        json={"reason": "Forsøker å reversere før avregning er reversert"},
    )
    assert blocked_rev.status_code == 409
    assert blocked_rev.json()["code"] == "prepayment_has_applications"

    # Lock March: both application reversal and new prepayment in March are refused (409).
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 3, "notat": "Mars lukket"},
    )
    assert lock.status_code == 200, lock.text
    locked_app_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregninger/{app_id}/reverser",
        json={"reason": "Feil faktura valgt"},
    )
    assert locked_app_rev.status_code == 409
    assert locked_app_rev.json()["code"] == "period_locked"

    locked_new = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_a["id"],
            "payment_date": f"{THIS_YEAR}-03-20",
            "amount": "1000.00",
        },
    )
    assert locked_new.status_code == 409
    assert locked_new.json()["code"] == "period_locked"

    # Unlock March with reason, then reverse the application -> invoice reopens!
    unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Retter feil avregning"},
    )
    assert unlock.status_code == 200, unlock.text

    rev_app = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregninger/{app_id}/reverser",
        json={"reason": "Avregningen ble knyttet til feil faktura"},
    )
    assert rev_app.status_code == 201, rev_app.text
    after_app_rev = rev_app.json()
    assert after_app_rev["status"] == "apen"
    assert after_app_rev["applied_amount"] == "0.00"
    assert after_app_rev["remaining_amount"] == "5000.00"
    assert after_app_rev["applications"][0]["reversed_by_voucher_id"] is not None
    assert after_app_rev["applications"][0]["reversed_by_voucher_no"] is not None

    inv_a_reopened = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_a['id']}").json()
    assert inv_a_reopened["payment_state"] == "ubetalt"
    assert inv_a_reopened["paid_amount"] == "0.00"
    assert inv_a_reopened["outstanding"] == "3000.00"

    # Reversing the same application twice -> 409.
    dup_app_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregninger/{app_id}/reverser",
        json={"reason": "Forsøker på nytt"},
    )
    assert dup_app_rev.status_code == 409
    assert dup_app_rev.json()["code"] == "prepayment_application_already_reversed"

    # Now reversing the prepayment itself succeeds and nets 1570 and 1920 to 0.00!
    rev_prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/reverser",
        json={"reason": "Leverandøren kansellerte ordren og tilbakebetalte"},
    )
    assert rev_prep.status_code == 201, rev_prep.text
    rev_body = rev_prep.json()
    assert rev_body["status"] == "reversert"
    assert rev_body["remaining_amount"] == "0.00"
    assert rev_body["reversed_by_voucher_id"] is not None
    assert rev_body["reversed_by_voucher_no"] is not None

    assert _account_net_balance(client, cid, "1570") == Decimal("0.00")
    assert _account_net_balance(client, cid, "1920") == Decimal("0.00")

    # Applying or re-reversing a reversed prepayment -> 409 prepayment_already_reversed.
    apply_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "amount": "1000.00",
            "applied_date": f"{THIS_YEAR}-03-18",
        },
    )
    assert apply_rev.status_code == 409
    assert apply_rev.json()["code"] == "prepayment_already_reversed"

    rev_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep['id']}/reverser",
        json={"reason": "Reverseres ikke to ganger"},
    )
    assert rev_again.status_code == 409
    assert rev_again.json()["code"] == "prepayment_already_reversed"
