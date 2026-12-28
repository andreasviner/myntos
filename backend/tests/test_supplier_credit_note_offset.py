"""End-to-end tests for supplier credit-note offsets (avregning on 2400).

Covers:
- Full offset closing both an overdue supplier invoice and a supplier credit note
  (``payment_state == "betalt"``, ``overdue_count == 0``, ``unpaid_total == "0.00"``,
  open invoices list empty, liquidity forecast cleared, balanced VAT-free KJOP voucher).
- Default ``applied_amount`` (omitted -> ``min(credit_note_remaining, invoice_outstanding)``).
- Partial offset leaving net remainder payable, followed by bank payment of the net
  remainder closing the invoice and zeroing 2400.
- Splitting a single credit note across two open supplier invoices.
- Reversing an offset with written reason: reopens both credit note and invoice,
  restores overdue/unpaid/liquidity totals, and refuses double reversal.
- Blocking reversal of a supplier credit note or invoice while non-reversed offset
  applications exist (409 ``credit_note_has_offset_applications``), then permitting
  reversal once the offset is reversed.
- Guardrails: cross-supplier mismatch (422), exceeding credit-note remaining (422),
  exceeding invoice outstanding (422), non-credit-note source (422), credit-note
  target (422), currency mismatch (422), already settled/reversed document (409),
  period lock (409), closed financial year (409), cashflow-register reversal refusal
  for KJOP offset vouchers, and cross-company isolation (404).
- Same-currency foreign-currency offset with differing carrying rates posting
  realized FX gain/loss on 8060/8160 and reversing cleanly.
"""

from __future__ import annotations

from datetime import date, timedelta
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
    email: str = "avregning@example.no",
    orgnr: str = ORG_A,
    name: str = "Avregning Drift AS",
    first_year: int = THIS_YEAR,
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
            "first_financial_year": first_year,
            "organisation_form": "AS",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _create_supplier(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Leverandør Nord AS",
    orgnr: str | None = SUPPLIER_A_ORGNR,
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


def _create_supplier_doc(
    client: TestClient,
    company_id: int,
    party_id: int,
    *,
    invoice_number: str,
    gross_amount: str,
    invoice_date: str | None = None,
    due_date: str | None = None,
    is_credit_note: bool = False,
    currency: str = "NOK",
    exchange_rate: str | None = None,
    tax_code: str = "1",
) -> dict[str, Any]:
    today = today_in_norway()
    payload: dict[str, Any] = {
        "party_id": party_id,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date or today.isoformat(),
        "due_date": due_date or (today + timedelta(days=14)).isoformat(),
        "is_credit_note": is_credit_note,
        "currency": currency,
        "lines": [{"type_code": "varekjop", "gross_amount": gross_amount, "tax_code": tax_code}],
    }
    if exchange_rate is not None:
        payload["exchange_rate"] = exchange_rate
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json=payload,
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _voucher_lines(
    client: TestClient, company_id: int, voucher_id: int, *, year: int = THIS_YEAR
) -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": year})
    assert res.status_code == 200, res.text
    for row in res.json()["vouchers"]:
        if row["id"] == voucher_id:
            return list(row["lines"])
    raise AssertionError(f"voucher {voucher_id} not found in bilag")


def _account_net_balance(
    client: TestClient, company_id: int, account_number: str, *, year: int = THIS_YEAR
) -> Decimal:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": year})
    assert res.status_code == 200, res.text
    net = Decimal("0.00")
    for voucher in res.json()["vouchers"]:
        for ln in voucher["lines"]:
            if ln["account_number"] == account_number:
                net += Decimal(ln["debit"]) - Decimal(ln["credit"])
    return net


def test_full_offset_closes_overdue_invoice_credit_note_and_liquidity(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_supplier(client, cid, name="Grossist Nord AS")
    today = today_in_norway()
    past_inv_date = date(THIS_YEAR, 1, 5)
    past_due_date = min(today - timedelta(days=2), date(THIS_YEAR, 1, 20))
    if past_due_date < past_inv_date:
        past_inv_date = past_due_date

    inv = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="LEV-5001",
        gross_amount="5000.00",
        invoice_date=past_inv_date.isoformat(),
        due_date=past_due_date.isoformat(),
    )
    cn = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="KN-5001",
        gross_amount="5000.00",
        invoice_date=past_inv_date.isoformat(),
        due_date=past_due_date.isoformat(),
        is_credit_note=True,
    )

    # Before offset: invoice is overdue (5 000 kr), credit note is open (-5 000 kr).
    before_list = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer").json()
    assert before_list["unpaid_total"] == "0.00"
    assert before_list["unpaid_count"] == 2
    assert before_list["overdue_total"] == "5000.00"
    assert before_list["overdue_count"] == 1

    # Omit applied_amount -> defaults automatically to min(5000.00, 5000.00) = 5000.00.
    offset_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregn",
        json={
            "supplier_invoice_id": inv["id"],
            "applied_date": today.isoformat(),
        },
    )
    assert offset_res.status_code == 201, offset_res.text
    body = offset_res.json()
    assert body["company_id"] == cid
    app = body["application"]
    assert app["credit_note_id"] == cn["id"]
    assert app["credit_note_number"] == "KN-5001"
    assert app["supplier_invoice_id"] == inv["id"]
    assert app["supplier_invoice_number"] == "LEV-5001"
    assert app["applied_amount"] == "5000.00"
    assert app["applied_date"] == today.isoformat()
    assert app["reversed_by_voucher_id"] is None
    assert body["credit_note_paid_amount"] == "5000.00"
    assert body["credit_note_outstanding"] == "0.00"
    assert body["credit_note_payment_state"] == "betalt"
    assert body["invoice_paid_amount"] == "5000.00"
    assert body["invoice_outstanding"] == "0.00"
    assert body["invoice_payment_state"] == "betalt"

    # Verify balanced, VAT-free KJOP double-entry: Dr 2400 / Cr 2400 with supplier party.
    lines = _voucher_lines(client, cid, app["voucher_id"])
    assert len(lines) == 2
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines} == {
        ("2400", "5000.00", "0.00"),
        ("2400", "0.00", "5000.00"),
    }
    assert all(ln["party_name"] == "Grossist Nord AS" for ln in lines)
    assert all(ln["tax_code"] is None for ln in lines)

    # Net GL balance on 2400 is 0.00 and bank 1920 was never touched.
    assert _account_net_balance(client, cid, "2400") == Decimal("0.00")
    assert _account_net_balance(client, cid, "1920") == Decimal("0.00")

    # Both documents are now betalt; overdue_count == 0, unpaid_total == 0.00, unpaid_count == 0.
    after_list = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer").json()
    assert after_list["unpaid_total"] == "0.00"
    assert after_list["unpaid_count"] == 0
    assert after_list["overdue_total"] == "0.00"
    assert after_list["overdue_count"] == 0

    inv_detail = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}").json()
    assert inv_detail["payment_state"] == "betalt"
    assert inv_detail["overdue"] is False
    assert inv_detail["outstanding"] == "0.00"
    assert inv_detail["payments"][0]["payment_account"] == "2400"
    assert len(inv_detail["credit_note_applications"]) == 1

    cn_detail = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}").json()
    assert cn_detail["payment_state"] == "betalt"
    assert cn_detail["outstanding"] == "0.00"
    assert cn_detail["payments"][0]["payment_account"] == "2400"
    assert len(cn_detail["credit_note_applications"]) == 1

    # /likviditet/ has no open supplier invoice or credit note events left.
    liq = client.get(f"/api/v1/companies/{cid}/likviditet")
    assert liq.status_code == 200, liq.text
    liq_body = liq.json()
    all_events = liq_body.get("events", []) + liq_body.get("overdue_events", [])
    supplier_events = [e for e in all_events if e.get("source_id") in {inv["id"], cn["id"]}]
    assert supplier_events == []

    # Direct reversal of KJOP offset voucher via /cashflow/{id}/reversal is refused.
    cf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{app['voucher_id']}/reversal",
    )
    assert cf_rev.status_code == 409
    assert cf_rev.json()["code"] == "cannot_reverse_here"


def test_partial_offset_then_pay_net_remainder_via_bank(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_supplier(client, cid, name="Teknologi AS")
    today = today_in_norway()
    due = (today + timedelta(days=14)).isoformat()

    inv = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="F-100",
        gross_amount="10000.00",
        invoice_date=today.isoformat(),
        due_date=due,
    )
    cn = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="K-100",
        gross_amount="3000.00",
        invoice_date=today.isoformat(),
        due_date=due,
        is_credit_note=True,
    )

    # Apply credit note (default amount = min(3000, 10000) = 3000.00).
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregn",
        json={"supplier_invoice_id": inv["id"], "applied_date": today.isoformat()},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["application"]["applied_amount"] == "3000.00"
    assert data["credit_note_payment_state"] == "betalt"
    assert data["credit_note_outstanding"] == "0.00"
    assert data["invoice_payment_state"] == "delvis_betalt"
    assert data["invoice_paid_amount"] == "3000.00"
    assert data["invoice_outstanding"] == "7000.00"

    # Liquidity forecast now shows only the net -7 000.00 outflow for F-100 (and nothing for K-100).
    liq = client.get(f"/api/v1/companies/{cid}/likviditet").json()
    all_events = liq.get("events", []) + liq.get("overdue_events", [])
    inv_events = [e for e in all_events if e.get("source_id") == inv["id"]]
    cn_events = [e for e in all_events if e.get("source_id") == cn["id"]]
    assert cn_events == []
    assert len(inv_events) == 1
    assert Decimal(inv_events[0]["amount"]) == Decimal("-7000.00")

    # Trying to pay the full original 10 000 kr via bank is refused (only 7 000 kr left!).
    overpay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "10000.00", "payment_method": "bank"},
    )
    assert overpay.status_code == 422
    assert overpay.json()["code"] == "payment_exceeds_outstanding"

    # Paying the net 7 000 kr via bank settles the invoice and zeroes 2400.
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "7000.00", "payment_method": "bank"},
    )
    assert pay.status_code == 201, pay.text
    paid_inv = pay.json()
    assert paid_inv["payment_state"] == "betalt"
    assert paid_inv["paid_amount"] == "10000.00"
    assert paid_inv["outstanding"] == "0.00"
    assert len(paid_inv["payments"]) == 2
    assert len(paid_inv["credit_note_applications"]) == 1

    assert _account_net_balance(client, cid, "2400") == Decimal("0.00")
    assert _account_net_balance(client, cid, "1920") == Decimal("-7000.00")


def test_split_one_credit_note_across_two_invoices_and_list_endpoint(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_supplier(client, cid, name="Materialer AS")
    today = today_in_norway()

    inv1 = _create_supplier_doc(
        client, cid, supplier["id"], invoice_number="M-1", gross_amount="3000.00"
    )
    inv2 = _create_supplier_doc(
        client, cid, supplier["id"], invoice_number="M-2", gross_amount="4000.00"
    )
    cn = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="M-KN-1",
        gross_amount="5000.00",
        is_credit_note=True,
    )

    # First offset: 3 000 kr to M-1 (closes M-1, leaves 2 000 kr on credit note).
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregn",
        json={
            "supplier_invoice_id": inv1["id"],
            "applied_amount": "3000.00",
            "applied_date": today.isoformat(),
        },
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["credit_note_payment_state"] == "delvis_betalt"
    assert r1.json()["credit_note_outstanding"] == "2000.00"
    assert r1.json()["invoice_payment_state"] == "betalt"

    # Second offset: remaining 2 000 kr (default) to M-2 (closes credit note, M-2 has 2 000 left).
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregn",
        json={"supplier_invoice_id": inv2["id"], "applied_date": today.isoformat()},
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["application"]["applied_amount"] == "2000.00"
    assert r2.json()["credit_note_payment_state"] == "betalt"
    assert r2.json()["credit_note_outstanding"] == "0.00"
    assert r2.json()["invoice_payment_state"] == "delvis_betalt"
    assert r2.json()["invoice_outstanding"] == "2000.00"

    # GET .../avregninger on the credit note lists both offset applications.
    listed_cn = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregninger")
    assert listed_cn.status_code == 200, listed_cn.text
    lbody = listed_cn.json()
    assert lbody["document_id"] == cn["id"]
    assert lbody["is_credit_note"] is True
    assert lbody["gross_amount"] == "5000.00"
    assert lbody["applied_amount"] == "5000.00"
    assert lbody["remaining_amount"] == "0.00"
    assert lbody["payment_state"] == "betalt"
    assert [it["supplier_invoice_number"] for it in lbody["items"]] == ["M-1", "M-2"]

    # GET .../avregninger on inv2 lists the single 2 000 kr offset applied to M-2.
    listed_inv2 = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv2['id']}/avregninger"
    )
    assert listed_inv2.status_code == 200, listed_inv2.text
    ibody = listed_inv2.json()
    assert ibody["is_credit_note"] is False
    assert ibody["applied_amount"] == "2000.00"
    assert ibody["remaining_amount"] == "2000.00"
    assert len(ibody["items"]) == 1


def test_reverse_offset_reopens_both_and_blocks_doc_reversal_while_active(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_supplier(client, cid, name="Leverandør Alfa AS")
    today = today_in_norway()

    inv = _create_supplier_doc(
        client, cid, supplier["id"], invoice_number="A-1", gross_amount="4000.00"
    )
    cn = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="A-KN-1",
        gross_amount="4000.00",
        is_credit_note=True,
    )

    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregn",
        json={"supplier_invoice_id": inv["id"], "applied_date": today.isoformat()},
    ).json()
    app_id = applied["application"]["id"]

    # Blocking reversal of the credit note while an active offset exists -> 409.
    rev_cn_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/reversering",
    )
    assert rev_cn_blocked.status_code == 409
    assert rev_cn_blocked.json()["code"] == "credit_note_has_offset_applications"

    # Blocking reversal of the target invoice while an active offset exists -> 409.
    rev_inv_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}/reversering",
    )
    assert rev_inv_blocked.status_code == 409
    assert rev_inv_blocked.json()["code"] == "credit_note_has_offset_applications"

    # Short reason rejected (422).
    bad_reason = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{app_id}/reversering",
        json={"reason": "feil"},
    )
    assert bad_reason.status_code == 422

    # Reverse the offset with a valid written reason -> reopens BOTH credit note and invoice!
    rev_offset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{app_id}/reversering",
        json={"reason": "Kreditnotaen skal avregnes mot en annen faktura"},
    )
    assert rev_offset.status_code == 201, rev_offset.text
    rbody = rev_offset.json()
    assert rbody["application"]["reversed_by_voucher_id"] is not None
    assert rbody["application"]["reversed_by_voucher_no"] is not None
    assert rbody["credit_note_paid_amount"] == "0.00"
    assert rbody["credit_note_outstanding"] == "4000.00"
    assert rbody["credit_note_payment_state"] == "ubetalt"
    assert rbody["invoice_paid_amount"] == "0.00"
    assert rbody["invoice_outstanding"] == "4000.00"
    assert rbody["invoice_payment_state"] == "ubetalt"

    # Reversing the same offset twice -> 409 credit_note_offset_already_reversed.
    rev_twice = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{app_id}/reversering",
        json={"reason": "Forsøker å reversere på nytt"},
    )
    assert rev_twice.status_code == 409
    assert rev_twice.json()["code"] == "credit_note_offset_already_reversed"

    # Now that the offset is reversed, reversing the credit note itself succeeds!
    rev_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/reversering",
    )
    assert rev_cn.status_code == 201, rev_cn.text
    assert rev_cn.json()["payment_state"] == "reversert"


def test_offset_guardrails_mismatches_overruns_period_lock_closed_year_and_isolation(
    client: TestClient,
) -> None:
    prior_year = THIS_YEAR - 1
    company = _setup_company(client, first_year=prior_year)
    cid = company["id"]
    supplier_a = _create_supplier(client, cid, name="Leverandør En AS", orgnr=SUPPLIER_A_ORGNR)
    supplier_b = _create_supplier(client, cid, name="Leverandør To AS", orgnr=SUPPLIER_B_ORGNR)

    inv_a = _create_supplier_doc(
        client,
        cid,
        supplier_a["id"],
        invoice_number="EN-1",
        gross_amount="2000.00",
        invoice_date=f"{THIS_YEAR}-03-01",
        due_date=f"{THIS_YEAR}-03-15",
    )
    inv_b = _create_supplier_doc(
        client,
        cid,
        supplier_b["id"],
        invoice_number="TO-1",
        gross_amount="2000.00",
        invoice_date=f"{THIS_YEAR}-03-01",
        due_date=f"{THIS_YEAR}-03-15",
    )
    cn_a = _create_supplier_doc(
        client,
        cid,
        supplier_a["id"],
        invoice_number="EN-KN-1",
        gross_amount="1500.00",
        invoice_date=f"{THIS_YEAR}-03-02",
        due_date=f"{THIS_YEAR}-03-16",
        is_credit_note=True,
    )
    cn_a2 = _create_supplier_doc(
        client,
        cid,
        supplier_a["id"],
        invoice_number="EN-KN-2",
        gross_amount="500.00",
        invoice_date=f"{THIS_YEAR}-03-02",
        due_date=f"{THIS_YEAR}-03-16",
        is_credit_note=True,
    )
    cn_eur = _create_supplier_doc(
        client,
        cid,
        supplier_a["id"],
        invoice_number="EN-KN-EUR",
        gross_amount="100.00",
        invoice_date=f"{THIS_YEAR}-03-02",
        due_date=f"{THIS_YEAR}-03-16",
        is_credit_note=True,
        currency="EUR",
        exchange_rate="11.5000",
        tax_code="0",
    )

    # 1. Cross-supplier mismatch -> 422 credit_note_offset_supplier_mismatch.
    mismatch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a['id']}/avregn",
        json={"supplier_invoice_id": inv_b["id"], "applied_date": f"{THIS_YEAR}-03-10"},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["code"] == "credit_note_offset_supplier_mismatch"

    # 2. Exceeds credit-note remaining -> 422 credit_note_offset_exceeds_remaining.
    over_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "applied_amount": "1600.00",
            "applied_date": f"{THIS_YEAR}-03-10",
        },
    )
    assert over_cn.status_code == 422
    assert over_cn.json()["code"] == "credit_note_offset_exceeds_remaining"

    # 3. Exceeds invoice outstanding (cn_big=3000 > inv_a=2000) -> 422 payment_exceeds_outstanding.
    cn_big = _create_supplier_doc(
        client,
        cid,
        supplier_a["id"],
        invoice_number="EN-KN-BIG",
        gross_amount="3000.00",
        invoice_date=f"{THIS_YEAR}-03-02",
        due_date=f"{THIS_YEAR}-03-16",
        is_credit_note=True,
    )
    over_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_big['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "applied_amount": "2500.00",
            "applied_date": f"{THIS_YEAR}-03-10",
        },
    )
    assert over_inv.status_code == 422
    assert over_inv.json()["code"] == "payment_exceeds_outstanding"

    # 4. Non-credit-note passed as source -> 422 invalid_credit_note_offset.
    not_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_a['id']}/avregn",
        json={"supplier_invoice_id": inv_b["id"], "applied_date": f"{THIS_YEAR}-03-10"},
    )
    assert not_cn.status_code == 422
    assert not_cn.json()["code"] == "invalid_credit_note_offset"

    # 5. Credit note passed as target -> 422 invalid_credit_note_offset.
    cn_to_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a['id']}/avregn",
        json={"supplier_invoice_id": cn_a2["id"], "applied_date": f"{THIS_YEAR}-03-10"},
    )
    assert cn_to_cn.status_code == 422
    assert cn_to_cn.json()["code"] == "invalid_credit_note_offset"

    # 6. Currency mismatch (EUR credit note vs NOK invoice) -> 422 invalid_credit_note_offset.
    curr_mismatch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_eur['id']}/avregn",
        json={"supplier_invoice_id": inv_a["id"], "applied_date": f"{THIS_YEAR}-03-10"},
    )
    assert curr_mismatch.status_code == 422
    assert curr_mismatch.json()["code"] == "invalid_credit_note_offset"

    # 7. Period lock on March blocks applying into March (409 period_locked).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": THIS_YEAR, "maaned": 3, "notat": "Mars stengt"},
        ).status_code
        == 200
    )
    locked_apply = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a['id']}/avregn",
        json={"supplier_invoice_id": inv_a["id"], "applied_date": f"{THIS_YEAR}-03-10"},
    )
    assert locked_apply.status_code == 409
    assert locked_apply.json()["code"] == "period_locked"

    # Unlock March, post the offset, re-lock March -> reversal in locked month is refused (409).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Åpner for avregning"},
        ).status_code
        == 200
    )
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a['id']}/avregn",
        json={"supplier_invoice_id": inv_a["id"], "applied_date": f"{THIS_YEAR}-03-10"},
    )
    assert posted.status_code == 201, posted.text
    app_id = posted.json()["application"]["id"]

    # Already fully settled credit note cannot be offset again -> 409 supplier_invoice_not_payable.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "applied_amount": "100.00",
            "applied_date": f"{THIS_YEAR}-03-11",
        },
    )
    assert again.status_code == 409
    assert again.json()["code"] == "supplier_invoice_not_payable"

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": THIS_YEAR, "maaned": 3, "notat": "Låser mars igjen"},
        ).status_code
        == 200
    )
    locked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{app_id}/reversering",
        json={"reason": "Kan ikke reverseres i låst måned"},
    )
    assert locked_rev.status_code == 409
    assert locked_rev.json()["code"] == "period_locked"

    # 8. Closed financial year blocks applying into that year -> 409 closed_financial_year.
    close_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": prior_year, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert close_res.status_code == 201, close_res.text
    closed_yr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a2['id']}/avregn",
        json={
            "supplier_invoice_id": inv_a["id"],
            "applied_amount": "500.00",
            "applied_date": f"{prior_year}-12-15",
        },
    )
    assert closed_yr.status_code == 409
    assert closed_yr.json()["code"] == "closed_financial_year"

    # 9. Cross-company isolation: second company in same account gets 404 on every endpoint.
    me = client.get("/api/v1/auth/me").json()
    org_id = me["memberships"][0]["organization_id"]
    other_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORG_B,
            "name": "Annet Selskap AS",
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert other_res.status_code == 201, other_res.text
    other_cid = other_res.json()["id"]
    other_supplier = _create_supplier(client, other_cid, name="Annen Lev AS")
    other_inv = _create_supplier_doc(
        client, other_cid, other_supplier["id"], invoice_number="OTHER-1", gross_amount="1000.00"
    )

    assert (
        client.get(
            f"/api/v1/companies/{other_cid}/leverandorfakturaer/{cn_a['id']}/avregninger"
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{other_cid}/leverandorfakturaer/{cn_a['id']}/avregn",
            json={"supplier_invoice_id": other_inv["id"], "applied_date": f"{THIS_YEAR}-04-01"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_a2['id']}/avregn",
            json={"supplier_invoice_id": other_inv["id"], "applied_date": f"{THIS_YEAR}-04-01"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{other_cid}/leverandorfakturaer/avregninger/{app_id}/reversering",
            json={"reason": "Forsøk på å reversere et annet selskaps avregning"},
        ).status_code
        == 404
    )


def test_same_currency_fx_offset_posts_realized_fx_difference_and_reverses_cleanly(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]
    supplier = _create_supplier(client, cid, name="Cloud GmbH", orgnr=None)
    today = today_in_norway()

    # Invoice: 100 EUR @ 11.80 = 1 180.00 NOK (Cr 2400)
    inv = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="EU-1",
        gross_amount="100.00",
        invoice_date=today.isoformat(),
        currency="EUR",
        exchange_rate="11.8000",
        tax_code="0",
    )
    # Credit note: 100 EUR @ 11.50 = 1 150.00 NOK (Dr 2400)
    cn = _create_supplier_doc(
        client,
        cid,
        supplier["id"],
        invoice_number="EU-KN-1",
        gross_amount="100.00",
        invoice_date=today.isoformat(),
        is_credit_note=True,
        currency="EUR",
        exchange_rate="11.5000",
        tax_code="0",
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn['id']}/avregn",
        json={"supplier_invoice_id": inv["id"], "applied_date": today.isoformat()},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["application"]["applied_amount"] == "100.00"
    assert body["application"]["currency"] == "EUR"
    assert body["invoice_payment_state"] == "betalt"
    assert body["credit_note_payment_state"] == "betalt"

    # Dr 2400 1 180.00 / Cr 2400 1 150.00 + Cr 8060 30.00 (FX gain).
    lines = _voucher_lines(client, cid, body["application"]["voucher_id"])
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines} == {
        ("2400", "1180.00", "0.00"),
        ("2400", "0.00", "1150.00"),
        ("8060", "0.00", "30.00"),
    }
    assert _account_net_balance(client, cid, "2400") == Decimal("0.00")
    assert _account_net_balance(client, cid, "8060") == Decimal("-30.00")

    # Reversing the FX offset restores both EUR and NOK carrying balances and zeroes 8060.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{body['application']['id']}/reversering",
        json={"reason": "Valutakreditnota ble avregnet mot feil faktura"},
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["invoice_outstanding"] == "100.00"
    assert rev.json()["credit_note_outstanding"] == "100.00"
    assert _account_net_balance(client, cid, "8060") == Decimal("0.00")
