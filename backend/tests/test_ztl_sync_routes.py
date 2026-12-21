"""API route tests for ZTL bulk AIS sync, auto-sync toggles, and KID auto-settlement.

Covers ``PATCH .../samtykke/{consent_id}/autosynk`` and
``POST .../synkroniser-alle``: per-account error isolation,
``kid_invoice_matches_count``, exact KID + amount auto-settlement and safety
guards, ``only_if_stale_minutes``, company isolation (404 cross-company), role
permissions, and agent-key scopes / approval holds.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.domain.bank.payment_models import BankConnectedAccount
from tests.conftest import agent_header, join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_faktura_api import create_draft, issue
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    ORGNR_A,
    ORGNR_B,
    _create_company,
    _setup_ready_account,
)
from tests.test_ztl_sync import (
    ACCOUNT_SECOND,
    ACCOUNT_UNLINKED,
    CUSTOMER_ORGNR,
    ExtendedFakeZtlServer,
    _sessions_and_storage,
)
from tests.test_ztl_sync import ext_ztl as ext_ztl


def test_sync_all_accounts_isolation_errors_and_kid_invoice_matches(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]

    # Register a second bank account on the company
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": ACCOUNT_SECOND, "label": "Sparekonto"},
    )
    assert added.status_code == 201, added.text

    # Issue a real customer invoice so we have a valid KID matching an open invoice
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "party_id": "K-PSD2",
            "name": "Kunde PSD2 AS",
            "orgnr": CUSTOMER_ORGNR,
        },
    )
    assert party.status_code == 201, party.text
    draft = create_draft(
        client,
        cid,
        party_id=party.json()["id"],
        issue_date=f"{YEAR}-03-01",
        due_date=f"{YEAR}-03-15",
        payment_reference_auto=True,
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code in (200, 201), issued.text
    invoice_kid = issued.json()["payment_reference"]
    invoice_gross = issued.json()["gross_total"]

    # Bank returns 3 accounts under this consent:
    # 1) ztl-acct-1 (linked to ACCOUNT) -> succeeds with 1 matching KID payment + 1 regular payment
    # 2) ztl-acct-2 (linked to ACCOUNT_SECOND) -> fails upstream with HTTP 502
    # 3) ztl-acct-unlinked (not registered on company) -> skipped cleanly
    ext_ztl.accounts = [
        {
            "id": "ztl-acct-1",
            "name": "Driftskonto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT,
            "iban": f"NO65{ACCOUNT}",
            "country": "NO",
            "type": "CURRENT",
            "currency": "NOK",
            "ownerName": "PSD2 Test AS",
        },
        {
            "id": "ztl-acct-2",
            "name": "Sparekonto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT_SECOND,
            "iban": f"NO65{ACCOUNT_SECOND}",
            "country": "NO",
            "type": "SAVINGS",
            "currency": "NOK",
            "ownerName": "PSD2 Test AS",
        },
        {
            "id": "ztl-acct-unlinked",
            "name": "Uregistrert konto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT_UNLINKED,
            "country": "NO",
            "type": "CURRENT",
            "currency": "NOK",
            "ownerName": "PSD2 Test AS",
        },
    ]
    ext_ztl.entries_by_account_id["ztl-acct-1"] = [
        {
            "transactionId": "tx-kid-match",
            "postedAmount": {"amount": invoice_gross, "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-16T09:00:00Z",
            "valueDateTime": f"{YEAR}-03-16T09:00:00Z",
            "debtor": {"name": "Kunde PSD2 AS"},
            "remittanceInformation": {"reference": invoice_kid},
        },
        {
            "transactionId": "tx-no-kid",
            "postedAmount": {"amount": "450.00", "currency": "NOK"},
            "type": "Debit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-16T10:00:00Z",
            "valueDateTime": f"{YEAR}-03-16T10:00:00Z",
            "creditor": {"name": "Kontorrekvisita AS"},
            "remittanceInformation": {"unstructured": "Rekvisita"},
        },
    ]
    ext_ztl.fail_entries_for_account_ids.add("ztl-acct-2")

    # Onboard, grant consent, discover all 3 accounts
    ext_ztl.onboarding_status = "Accepted"
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding",
            json={"redirect_url": "https://myntos.no/betalinger/"},
            headers={"User-Agent": BROWSER_UA},
        ).status_code
        == 201
    )
    ext_ztl.consent_status = "VALID"
    consent_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "TX99999",
            "redirect_uri": "https://myntos.no/betalinger/",
            "valid_days": 180,
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert consent_resp.status_code == 201, consent_resp.text
    assert consent_resp.json()["auto_sync_enabled"] is True

    # Run POST .../synkroniser-alle
    sync_all = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_all.status_code == 200, sync_all.text
    body = sync_all.json()
    assert body["company_id"] == cid
    assert body["accounts_synced"] == 1
    assert body["accounts_skipped"] == 1
    assert body["accounts_failed"] == 1
    assert body["total_lines_new"] == 2
    assert body["total_lines_known"] == 0
    assert body["kid_invoice_matches_count"] == 1
    assert body["auto_settled_invoices_count"] == 1
    assert body["auto_settled_supplier_invoices_count"] == 0
    by_status = {r["status"]: r for r in body["results"]}
    assert set(by_status) == {"synced", "skipped", "error"}
    assert by_status["synced"]["auto_settled_invoices_count"] == 1
    assert by_status["error"]["error_code"] == "open_banking_remote"
    assert by_status["skipped"]["error_code"] == "unknown_statement_account"

    # The exact KID + exact amount invoice is immediately marked "betalt"
    inv_after = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}")
    assert inv_after.status_code == 200, inv_after.text
    assert inv_after.json()["payment_state"] == "betalt"
    assert Decimal(inv_after.json()["outstanding"]) == Decimal("0.00")

    # Re-running sync-all is idempotent: 0 new lines, 2 known lines, 0 newly settled
    ext_ztl.fail_entries_for_account_ids.clear()
    ext_ztl.entries_by_account_id["ztl-acct-2"] = [
        {
            "transactionId": "tx-acct2-1",
            "postedAmount": {"amount": "5000.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-17T10:00:00Z",
            "valueDateTime": f"{YEAR}-03-17T10:00:00Z",
            "debtor": {"name": "Renteinntekt"},
        }
    ]
    sync_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_again.status_code == 200, sync_again.text
    body2 = sync_again.json()
    assert body2["accounts_synced"] == 2
    assert body2["accounts_skipped"] == 1
    assert body2["accounts_failed"] == 0
    assert body2["total_lines_new"] == 1
    assert body2["total_lines_known"] == 2
    assert body2["auto_settled_invoices_count"] == 0


def test_autosynk_and_sync_all_company_isolation_roles_and_agent_keys(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    sess = register(client)
    company_a, _ = _create_company(client, orgnr=ORGNR_A, name="Selskap A AS", session=sess)
    company_b, _ = _create_company(client, orgnr=ORGNR_B, name="Selskap B AS", session=sess)
    cid_a = company_a["id"]
    cid_b = company_b["id"]

    consent_a, _ = _setup_ready_account(client, ext_ztl, company_id=cid_a)

    # Cross-company 404 isolation: toggling company A's consent through company B's URL -> 404
    cross = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
    )
    assert cross.status_code == 404, cross.text

    # Company B's synkroniser-alle sees zero accounts (never touches company A's accounts)
    sync_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_b.status_code == 200, sync_b.text
    assert sync_b.json()["accounts_synced"] == 0
    assert sync_b.json()["results"] == []

    # Agent key scopes & approval holds
    read_hdr = agent_header(client, cid_a, scopes=("read",))
    write_hdr = agent_header(client, cid_a, scopes=("read", "write"))
    post_hdr = agent_header(client, cid_a, scopes=("read", "write", "post"))
    ask_hdr = agent_header(client, cid_a, scopes=("read",), approval_scopes=("write", "post"))

    # Read-only key refused on both routes (403 missing_scope)
    r_auto_ro = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
        headers=read_hdr,
    )
    assert r_auto_ro.status_code == 403
    assert r_auto_ro.json()["code"] == "missing_scope"

    r_sync_ro = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers=read_hdr,
    )
    assert r_sync_ro.status_code == 403
    assert r_sync_ro.json()["code"] == "missing_scope"

    # Write key waits for PSD2 approval by default; once allowed for future, autosynk runs directly
    r_auto_w_held = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
        headers=write_hdr,
    )
    assert r_auto_w_held.status_code == 202, r_auto_w_held.text
    assert r_auto_w_held.json()["code"] == "approval_pending"
    r_auto_w_done = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/godkjenninger/{r_auto_w_held.json()['approval_id']}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert r_auto_w_done.status_code == 200, r_auto_w_done.text
    assert r_auto_w_done.json()["status"] == "done"
    assert r_auto_w_done.json()["result"]["auto_sync_enabled"] is False

    # Subsequent call with write key runs directly now that ongoing PSD2 access is enabled
    r_auto_w = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
        headers=write_hdr,
    )
    assert r_auto_w.status_code == 200, r_auto_w.text
    assert r_auto_w.json()["auto_sync_enabled"] is False

    r_sync_w = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers=write_hdr,
    )
    assert r_sync_w.status_code == 403
    assert r_sync_w.json()["code"] == "missing_scope"

    # Approval-gated key gets 202 approval_pending on both routes
    r_auto_ask = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": True},
        headers=ask_hdr,
    )
    assert r_auto_ask.status_code == 202, r_auto_ask.text
    assert r_auto_ask.json()["code"] == "approval_pending"

    r_sync_ask = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers=ask_hdr,
    )
    assert r_sync_ask.status_code == 202, r_sync_ask.text
    assert r_sync_ask.json()["code"] == "approval_pending"

    # Full post key waits for PSD2 approval by default; once allowed for future, runs directly
    r_sync_p_held = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={**post_hdr, "User-Agent": BROWSER_UA},
    )
    assert r_sync_p_held.status_code == 202, r_sync_p_held.text
    assert r_sync_p_held.json()["code"] == "approval_pending"
    r_sync_p_done = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/godkjenninger/{r_sync_p_held.json()['approval_id']}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert r_sync_p_done.status_code == 200, r_sync_p_done.text
    assert r_sync_p_done.json()["status"] == "done"
    assert r_sync_p_done.json()["result"]["accounts_synced"] == 1

    r_sync_p = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={**post_hdr, "User-Agent": BROWSER_UA},
    )
    assert r_sync_p.status_code == 200, r_sync_p.text
    assert r_sync_p.json()["accounts_synced"] == 1

    # Member role (ledger:write, no organization:manage) can synkroniser-alle, refused on autosynk
    join_company(client, cid_a, email="medlem-psd2@example.no", role="member")
    member_auto = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": True},
    )
    assert member_auto.status_code == 403

    member_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert member_sync.status_code == 200, member_sync.text


def test_ais_sync_auto_settles_exact_kid_and_respects_safety_guards(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    """Exact KID + exact amount auto-settles customer and supplier invoices safely,
    while partial payments, overpayments, duplicate KIDs, competing bank vouchers,
    previously reversed invoices, and locked periods stay unmatched for human review.
    """
    company, _ = _create_company(client)
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "party_id": "K-AUTO",
            "name": "Auto Kunde AS",
            "orgnr": CUSTOMER_ORGNR,
        },
    )
    assert customer.status_code == 201, customer.text
    cust_id = customer.json()["id"]

    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "party_id": "L-AUTO",
            "name": "Auto Leverandør AS",
            "orgnr": ORGNR_B,
        },
    )
    assert supplier.status_code == 201, supplier.text
    supp_id = supplier.json()["id"]

    def _issue_invoice(price: str, issued: str, due: str, kid: str | None = None) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if kid is not None:
            extra["payment_reference"] = kid
        else:
            extra["payment_reference_auto"] = True
        draft = create_draft(
            client,
            cid,
            party_id=cust_id,
            issue_date=issued,
            due_date=due,
            lines=[
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": price,
                    "tax_code": "3",
                }
            ],
            **extra,
        )
        res = issue(client, cid, draft["id"])
        assert res.status_code in (200, 201), res.text
        return cast(dict[str, Any], res.json())

    # 1) Structured KID + exact amount -> auto-settles
    inv_exact = _issue_invoice("1000.00", f"{YEAR}-03-01", f"{YEAR}-03-15")
    # 2) KID in unstructured message (no structured reference) + exact amount -> auto-settles
    inv_remit = _issue_invoice("2000.00", f"{YEAR}-03-02", f"{YEAR}-03-16")
    # 3) Partial payment -> must NOT auto-settle
    inv_partial = _issue_invoice("1600.00", f"{YEAR}-03-03", f"{YEAR}-03-17")
    # 4) Overpayment -> must NOT auto-settle
    inv_over = _issue_invoice("800.00", f"{YEAR}-03-04", f"{YEAR}-03-18")
    # 5) Duplicate KID on two open invoices -> NEITHER auto-settles
    inv_dup_1 = _issue_invoice("400.00", f"{YEAR}-03-05", f"{YEAR}-03-19", kid="9900112233")
    inv_dup_2 = _issue_invoice("400.00", f"{YEAR}-03-05", f"{YEAR}-03-19", kid="9900112233")
    # 6) Competing unmatched bank voucher on 1920 -> must NOT double-post
    inv_competing = _issue_invoice("600.00", f"{YEAR}-03-06", f"{YEAR}-03-20")
    competing_cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{YEAR}-03-20",
            "gross_amount": inv_competing["gross_total"],
            "description": "Allerede ført manuelt",
            "payment_method": "bank",
        },
    )
    assert competing_cf.status_code == 201, competing_cf.text
    # 7) Invoice whose prior payment was reversed by a human -> must NOT re-settle
    inv_reversed = _issue_invoice("500.00", f"{YEAR}-03-07", f"{YEAR}-03-21")
    pay_then_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_reversed['id']}/innbetalinger",
        json={
            "paid_on": f"{YEAR}-03-10",
            "amount": inv_reversed["gross_total"],
            "payment_method": "bank",
        },
    )
    assert pay_then_rev.status_code == 201, pay_then_rev.text
    rev_tx_id = pay_then_rev.json()["payments"][0]["voucher_id"]
    rev_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{rev_tx_id}/reversal",
        json={},
    )
    assert rev_resp.status_code == 201, rev_resp.text
    # 8) Locked period (January) -> must safely skip without failing sync
    inv_locked = _issue_invoice("300.00", f"{YEAR}-01-05", f"{YEAR}-01-19")
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 1, "notat": "Låst januar"},
    )
    assert lock_resp.status_code == 200, lock_resp.text

    # 9) Open supplier invoice with KID -> outgoing exact KID + exact amount auto-settles
    supp_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supp_id,
            "invoice_number": "SUPP-KID-1",
            "invoice_date": f"{YEAR}-03-01",
            "due_date": f"{YEAR}-03-20",
            "payment_reference": "7788990011",
            "type_code": "kontorrekvisita",
            "gross_amount": "3125.00",
            "tax_code": "1",
        },
    )
    assert supp_inv.status_code == 201, supp_inv.text
    supp_inv_id = supp_inv.json()["id"]

    ext_ztl.entries = [
        {
            "transactionId": "tx-exact",
            "postedAmount": {"amount": inv_exact["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-14T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_exact["payment_reference"]},
        },
        {
            "transactionId": "tx-remit",
            "postedAmount": {"amount": inv_remit["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-15T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {
                "unstructured": f"Betaling KID {inv_remit['payment_reference']}"
            },
        },
        {
            "transactionId": "tx-partial",
            "postedAmount": {"amount": "1000.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-16T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_partial["payment_reference"]},
        },
        {
            "transactionId": "tx-over",
            "postedAmount": {"amount": "1200.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-17T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_over["payment_reference"]},
        },
        {
            "transactionId": "tx-dup",
            "postedAmount": {"amount": inv_dup_1["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-18T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": "9900112233"},
        },
        {
            "transactionId": "tx-competing",
            "postedAmount": {"amount": inv_competing["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-20T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_competing["payment_reference"]},
        },
        {
            "transactionId": "tx-reversed",
            "postedAmount": {"amount": inv_reversed["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-21T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_reversed["payment_reference"]},
        },
        {
            "transactionId": "tx-locked",
            "postedAmount": {"amount": inv_locked["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-01-18T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_locked["payment_reference"]},
        },
        {
            "transactionId": "tx-supp-exact",
            "postedAmount": {"amount": "3125.00", "currency": "NOK"},
            "type": "Debit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-19T09:00:00Z",
            "creditor": {"name": "Auto Leverandør AS"},
            "remittanceInformation": {"reference": "7788990011"},
        },
    ]

    sync_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-01-01", "to_date": f"{YEAR}-03-31"},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_resp.status_code == 200, sync_resp.text
    data = sync_resp.json()
    assert data["lines_new"] == 9
    assert data["auto_settled_invoices_count"] == 2
    assert data["auto_settled_supplier_invoices_count"] == 1

    def _inv_state(doc_id: int) -> str:
        r = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}")
        assert r.status_code == 200, r.text
        return str(r.json()["payment_state"])

    # Auto-settled invoices are now "betalt"
    assert _inv_state(inv_exact["id"]) == "betalt"
    assert _inv_state(inv_remit["id"]) == "betalt"

    # Every safety-guarded invoice stayed "ubetalt"
    assert _inv_state(inv_partial["id"]) == "ubetalt"
    assert _inv_state(inv_over["id"]) == "ubetalt"
    assert _inv_state(inv_dup_1["id"]) == "ubetalt"
    assert _inv_state(inv_dup_2["id"]) == "ubetalt"
    assert _inv_state(inv_competing["id"]) == "ubetalt"
    assert _inv_state(inv_reversed["id"]) == "ubetalt"
    assert _inv_state(inv_locked["id"]) == "ubetalt"

    # Supplier invoice is now "betalt"
    supp_after = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{supp_inv_id}")
    assert supp_after.status_code == 200, supp_after.text
    assert supp_after.json()["payment_state"] == "betalt"

    # Unlock January and re-sync same identical snapshot: tx-locked now auto-settles!
    unlock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": YEAR, "maaned": 1, "begrunnelse": "Skal avstemme innbetaling"},
    )
    assert unlock_resp.status_code == 200, unlock_resp.text
    resync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-01-01", "to_date": f"{YEAR}-03-31"},
        headers={"User-Agent": BROWSER_UA},
    )
    assert resync.status_code == 200, resync.text
    assert resync.json()["lines_new"] == 0
    assert resync.json()["auto_settled_invoices_count"] == 1
    assert _inv_state(inv_locked["id"]) == "betalt"


def test_sync_all_only_if_stale_minutes_skips_fresh_and_syncs_stale(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    """Automatic on-visit sync skips freshly synced accounts and incrementally syncs stale ones."""
    company, _ = _create_company(client)
    cid = company["id"]
    _consent_id, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)

    # First call (never synced yet -> stale) fetches transactions from ZTL.
    ext_ztl.ais_entry_calls.clear()
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={"only_if_stale_minutes": 15},
        headers={"User-Agent": BROWSER_UA},
    )
    assert first.status_code == 200, first.text
    assert first.json()["accounts_synced"] == 1
    assert first.json()["accounts_skipped"] == 0
    assert len(ext_ztl.ais_entry_calls) == 1

    # Immediate second call with only_if_stale_minutes=15 skips without hitting ZTL.
    ext_ztl.ais_entry_calls.clear()
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={"only_if_stale_minutes": 15},
        headers={"User-Agent": BROWSER_UA},
    )
    assert second.status_code == 200, second.text
    sdata = second.json()
    assert sdata["accounts_synced"] == 0
    assert sdata["accounts_skipped"] == 1
    assert sdata["results"][0]["error_code"] == "already_fresh"
    assert ext_ztl.ais_entry_calls == []

    # Age last_synced_at beyond 15 minutes -> next call fetches incrementally.
    sessions, _storage = _sessions_and_storage(client)

    async def _age_account() -> None:
        async with sessions() as db:
            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            acct.last_synced_at = datetime.now(UTC) - timedelta(minutes=30)
            await db.commit()

    asyncio.run(_age_account())
    third = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={"only_if_stale_minutes": 15},
        headers={"User-Agent": BROWSER_UA},
    )
    assert third.status_code == 200, third.text
    assert third.json()["accounts_synced"] == 1
    assert len(ext_ztl.ais_entry_calls) == 1
