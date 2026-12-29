"""End-to-end tests for purchase and expense approval flows (attestering).

Covers:
- Rule CRUD, validation, and deterministic priority matching (document_kind,
  min/max amount, supplier party_id, dimension_value_id, active toggle)
- Single-step approval, ad-hoc approval (no rule), designated approver and
  admin/owner fallback when the designated user leaves the company
- Two-person double approval (to-trinns attestering) enforcing strict
  segregation of duties (AlreadyApprovedByUserError / 409)
- Rejection with mandatory written comment and re-submission afterwards
- Withdrawal by requester or admin/owner (refused for unrelated member)
- Payment blocking enforcement when block_payment_until_approved=True,
  alongside non-blocking default when no blocking rule exists
- Automatic TravelClaim approval sync when a travel claim reaches final approval
- Agent-key refusal on approve/reject/rules while allowing read, submit, withdraw
- Read-only enforcement for revisor and viewer roles
- GDPR erasure: rule actor detachment (no tombstone) vs. step actor tombstone
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.leverandor.service import today_in_norway
from tests.conftest import (
    PASSWORD,
    agent_header,
    register,
    verify_latest_email,
    write,
)

THIS_YEAR = utc_now().year
ORG_A = "910000004"
SUPPLIER_ORGNR = "915933149"


def _setup_company(
    client: TestClient,
    *,
    email: str = "eier@example.no",
    full_name: str = "Eier Nordmann",
    orgnr: str = ORG_A,
) -> tuple[dict[str, Any], int]:
    session = register(client, email, full_name=full_name)
    org_id = session["memberships"][0]["organization_id"]
    user_id = int(session["user"]["id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Attestering Drift AS",
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    return res.json(), user_id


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


def _create_supplier_invoice(
    client: TestClient,
    company_id: int,
    party_id: int,
    *,
    invoice_number: str = "4201",
    gross_amount: str = "15000.00",
    dimension_value_ids: list[int] | None = None,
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
            "invoice_date": today.isoformat(),
            "due_date": (today + timedelta(days=14)).isoformat(),
            "is_credit_note": is_credit_note,
            "lines": [
                {
                    "type_code": "varekjop",
                    "gross_amount": gross_amount,
                    "tax_code": "1",
                    "description": f"Faktura {invoice_number}",
                    "dimension_value_ids": dimension_value_ids or [],
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _create_travel_claim(
    client: TestClient,
    company_id: int,
    *,
    title: str = "Kundemøte Bergen",
    gross_amount: str = "3200.00",
) -> dict[str, Any]:
    today = today_in_norway()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Ola Ansatt",
            "title": title,
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": today.isoformat(),
                    "description": "Hotellovernatting",
                    "gross_amount": gross_amount,
                    "tax_code": "13",
                    "account_number": "7140",
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _create_dimension_value(
    client: TestClient,
    company_id: int,
    *,
    code: str = "AVD",
    value: str = "10",
    description: str = "Drift",
) -> int:
    dim = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner",
        json={"code": code, "description": "Avdeling"},
    )
    assert dim.status_code == 201, dim.text
    dim_id = int(next(d for d in dim.json() if d["code"] == code)["id"])
    val = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner/{dim_id}/verdier",
        json={"value": value, "description": description},
    )
    assert val.status_code == 201, val.text
    created_dim = next(d for d in val.json() if d["id"] == dim_id)
    return int(next(v for v in created_dim["values"] if v["value"] == value)["id"])


def _join(
    owner_client: TestClient,
    company_id: int,
    email: str,
    role: str,
    full_name: str,
) -> tuple[TestClient, int]:
    """Invite and register a second user in their own TestClient session."""
    invited = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]

    colleague = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    reg = register(colleague, email, full_name=full_name)
    verify_latest_email(colleague, email=email)
    accepted = write(colleague, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return colleague, int(reg["user"]["id"])


# --- Rule CRUD and priority matching ---------------------------------------------


def test_rule_crud_validation_and_priority_matching(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    sup_a = _create_supplier(client, cid, name="Spesialleverandør AS", orgnr="915933149")
    sup_b = _create_supplier(client, cid, name="Standardleverandør AS", orgnr="910000020")
    dim_val_id = _create_dimension_value(client, cid, code="AVD", value="10", description="Drift")

    # Reject invalid bounds (max < min)
    bad_range = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Ugyldig grense",
            "min_amount": "5000.00",
            "max_amount": "1000.00",
        },
    )
    assert bad_range.status_code == 422
    assert bad_range.json()["code"] == "invalid_approval"

    # Reject customer party as supplier rule filter
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS"},
    ).json()
    bad_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "Feil part", "party_id": customer["id"]},
    )
    assert bad_party.status_code == 422

    # Priority 10: specific supplier A -> 2 approvers
    r_supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Spesialleverandør 2-trinns",
            "priority": 10,
            "document_kind": "leverandorfaktura",
            "party_id": sup_a["id"],
            "required_role": "admin",
            "require_two_approvers": True,
        },
    )
    assert r_supplier.status_code == 201, r_supplier.text
    assert r_supplier.json()["party_name"] == "Spesialleverandør AS"

    # Priority 20: dimension Drift >= 5 000 -> owner
    r_dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Avdeling Drift over 5000",
            "priority": 20,
            "document_kind": "leverandorfaktura",
            "min_amount": "5000.00",
            "dimension_value_id": dim_val_id,
            "required_role": "owner",
        },
    )
    assert r_dim.status_code == 201, r_dim.text
    assert r_dim.json()["dimension_label"] == "Avdeling: Drift"

    # Priority 30: travel claims >= 2 000 -> accountant
    r_reise = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Reiseregning over 2000",
            "priority": 30,
            "document_kind": "reise",
            "min_amount": "2000.00",
            "required_role": "accountant",
        },
    )
    assert r_reise.status_code == 201, r_reise.text

    # Priority 100: catch-all fallback
    r_all = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Generell attestering",
            "priority": 100,
            "document_kind": "alle",
            "max_amount": "999999.00",
            "required_role": "member",
        },
    )
    assert r_all.status_code == 201, r_all.text

    # Listing returns ascending priority order
    listed = client.get(f"/api/v1/companies/{cid}/attestering/regler")
    assert listed.status_code == 200
    assert [r["priority"] for r in listed.json()] == [10, 20, 30, 100]

    # Invoice for sup_a with dim_val_id matches both priority 10 (sup_a: admin, 2-step)
    # and priority 20 (dim: owner, 1-step): strictest union keeps owner role AND 2 approvers.
    inv_a = _create_supplier_invoice(
        client,
        cid,
        sup_a["id"],
        invoice_number="A-1",
        gross_amount="8000.00",
        dimension_value_ids=[dim_val_id],
    )
    req_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv_a["id"]},
    )
    assert req_a.status_code == 201, req_a.text
    assert req_a.json()["matched_rule_id"] == r_dim.json()["id"]
    assert req_a.json()["required_role"] == "owner"
    assert req_a.json()["required_approvals"] == 2

    # Invoice for sup_b with dim_val_id >= 5000 matches priority 20 (dim)
    inv_b = _create_supplier_invoice(
        client,
        cid,
        sup_b["id"],
        invoice_number="B-1",
        gross_amount="6000.00",
        dimension_value_ids=[dim_val_id],
    )
    req_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv_b["id"]},
    )
    assert req_b.status_code == 201, req_b.text
    assert req_b.json()["matched_rule_id"] == r_dim.json()["id"]
    assert req_b.json()["required_role"] == "owner"

    # Invoice for sup_b with dim_val_id < 5000 falls through to priority 100 (catch-all)
    inv_b_small = _create_supplier_invoice(
        client,
        cid,
        sup_b["id"],
        invoice_number="B-2",
        gross_amount="1500.00",
        dimension_value_ids=[dim_val_id],
    )
    req_b_small = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv_b_small["id"]},
    )
    assert req_b_small.status_code == 201, req_b_small.text
    assert req_b_small.json()["matched_rule_id"] == r_all.json()["id"]

    # Travel claim >= 2 000 matches priority 30 (reise)
    claim = _create_travel_claim(client, cid, gross_amount="3500.00")
    req_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "reise", "document_id": claim["id"]},
    )
    assert req_claim.status_code == 201, req_claim.text
    assert req_claim.json()["matched_rule_id"] == r_reise.json()["id"]

    # PATCH clears optional filters and disables rule; DELETE removes rule without harming requests
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/attestering/regler/{r_dim.json()['id']}",
        json={"active": False, "min_amount": None, "dimension_value_id": None},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["active"] is False
    assert patched.json()["min_amount"] is None
    assert patched.json()["dimension_value_id"] is None

    deleted = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/attestering/regler/{r_dim.json()['id']}",
    )
    assert deleted.status_code == 204
    # Existing request remains readable even after matched rule was deleted
    still_there = client.get(
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_b.json()['id']}"
    )
    assert still_there.status_code == 200
    assert still_there.json()["matched_rule_id"] is None


# --- 1-step approval, designated approver & fallback -----------------------------


def test_single_step_approval_and_designated_approver_fallback(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    sup = _create_supplier(client, cid)

    bob_client, bob_id = _join(client, cid, "bob@example.no", "member", "Bob Godkjenner")
    alice_client, _ = _join(client, cid, "alice@example.no", "member", "Alice Medlem")

    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Bobs leverandør",
            "priority": 10,
            "document_kind": "leverandorfaktura",
            "party_id": sup["id"],
            "required_role": "admin",
            "approver_user_id": bob_id,
        },
    )
    assert rule.status_code == 201, rule.text
    assert rule.json()["approver_name"] == "Bob Godkjenner"

    inv1 = _create_supplier_invoice(client, cid, sup["id"], invoice_number="1001")
    submitted1 = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv1["id"], "note": "Ok?"},
    )
    assert submitted1.status_code == 201, submitted1.text
    req1_id = submitted1.json()["id"]

    # Duplicate active request refused (409)
    dup = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv1["id"]},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "approval_conflict"

    # While Bob is still a member, neither Alice nor Owner can approve instead of Bob
    refused_alice = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req1_id}/godkjenn",
        json={},
    )
    assert refused_alice.status_code == 403
    assert refused_alice.json()["code"] == "approval_forbidden"

    refused_owner = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req1_id}/godkjenn",
        json={},
    )
    assert refused_owner.status_code == 403
    assert refused_owner.json()["code"] == "approval_forbidden"

    # Bob sees can_approve=True and approves step 1 -> godkjent
    bob_view = bob_client.get(f"/api/v1/companies/{cid}/attestering/foresporsler/{req1_id}")
    assert bob_view.status_code == 200
    assert bob_view.json()["can_approve"] is True

    approved = write(
        bob_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req1_id}/godkjenn",
        json={"comment": "Leveranse mottatt"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "godkjent"
    assert approved.json()["approvals_count"] == 1
    assert approved.json()["decided_at"] is not None
    assert approved.json()["steps"][0]["actor_name"] == "Bob Godkjenner"
    assert approved.json()["steps"][0]["comment"] == "Leveranse mottatt"

    # Now Bob leaves the company -> Owner can approve as fallback on a new invoice
    inv2 = _create_supplier_invoice(client, cid, sup["id"], invoice_number="1002")
    submitted2 = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv2["id"]},
    )
    assert submitted2.status_code == 201, submitted2.text
    req2_id = submitted2.json()["id"]

    removed = write(client, "DELETE", f"/api/v1/companies/{cid}/members/{bob_id}")
    assert removed.status_code == 204

    fallback = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req2_id}/godkjenn",
        json={"comment": "Godkjent av eier etter at godkjenner sluttet"},
    )
    assert fallback.status_code == 200, fallback.text
    assert fallback.json()["status"] == "godkjent"


# --- 2-step double approval (segregation of duties) ------------------------------


def test_two_person_double_approval_refuses_same_user_twice(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    admin_client, _ = _join(client, cid, "admin2@example.no", "admin", "Admin To")
    member_client, _ = _join(client, cid, "medlem@example.no", "member", "Medlem Tre")
    sup = _create_supplier(client, cid)

    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "To-trinns over 10 000",
            "priority": 10,
            "document_kind": "leverandorfaktura",
            "min_amount": "10000.00",
            "required_role": "admin",
            "require_two_approvers": True,
        },
    )
    assert rule.status_code == 201, rule.text

    inv = _create_supplier_invoice(
        client, cid, sup["id"], invoice_number="BIG-1", gross_amount="25000.00"
    )
    submitted = write(
        member_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
    )
    assert submitted.status_code == 201, submitted.text
    req_id = submitted.json()["id"]
    assert submitted.json()["required_approvals"] == 2
    assert submitted.json()["status"] == "venter"

    # Member cannot approve admin-required rule
    member_try = write(
        member_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert member_try.status_code == 403
    assert member_try.json()["code"] == "approval_forbidden"

    # Step 1: Owner approves -> delvis_godkjent
    step1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "Trinn 1 OK"},
    )
    assert step1.status_code == 200, step1.text
    assert step1.json()["status"] == "delvis_godkjent"
    assert step1.json()["approvals_count"] == 1
    assert step1.json()["decided_at"] is None
    assert step1.json()["can_approve"] is False

    # Same user (Owner) attempting step 2 MUST be refused with AlreadyApprovedByUserError (409)
    self_second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "Prøver to ganger"},
    )
    assert self_second.status_code == 409
    assert self_second.json()["code"] == "already_approved_by_user"

    # Admin To sees it in mine_only queue with can_approve=True and finishes step 2
    admin_mine = admin_client.get(
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        params={"status": "delvis_godkjent", "mine_only": "true"},
    )
    assert admin_mine.status_code == 200
    assert [r["id"] for r in admin_mine.json()] == [req_id]
    assert admin_mine.json()[0]["can_approve"] is True

    step2 = write(
        admin_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "Trinn 2 OK"},
    )
    assert step2.status_code == 200, step2.text
    assert step2.json()["status"] == "godkjent"
    assert step2.json()["approvals_count"] == 2
    assert step2.json()["decided_at"] is not None
    assert [s["step_no"] for s in step2.json()["steps"]] == [1, 2]
    assert [s["actor_name"] for s in step2.json()["steps"]] == ["Eier Nordmann", "Admin To"]


# --- Rejection & withdraw --------------------------------------------------------


def test_rejection_requires_comment_and_withdraw_permissions(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    alice_client, _ = _join(client, cid, "alice@example.no", "member", "Alice Innsender")
    other_member, _ = _join(client, cid, "per@example.no", "member", "Per Medlem")
    sup = _create_supplier(client, cid)

    inv = _create_supplier_invoice(client, cid, sup["id"], invoice_number="REJ-1")
    req_id = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
    ).json()["id"]

    # Empty/whitespace comment refused with 422
    empty_rej = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/avvis",
        json={"comment": "   "},
    )
    assert empty_rej.status_code == 422
    assert empty_rej.json()["code"] == "invalid_approval"

    # Unrelated member cannot withdraw Alice's request
    bad_withdraw = write(
        other_member,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/trekk",
    )
    assert bad_withdraw.status_code == 403
    assert bad_withdraw.json()["code"] == "approval_forbidden"

    # Owner rejects with mandatory comment
    rejected = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/avvis",
        json={"comment": "Feil fakturabeløp i forhold til tilbud"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "avvist"
    assert rejected.json()["steps"][0]["action"] == "avvist"
    assert rejected.json()["steps"][0]["comment"] == "Feil fakturabeløp i forhold til tilbud"

    # Cannot withdraw an already rejected request
    late_withdraw = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/trekk",
    )
    assert late_withdraw.status_code == 409

    # Can re-submit after rejection, and requester can withdraw the new open request
    resubmitted = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"], "note": "Rettet"},
    )
    assert resubmitted.status_code == 201, resubmitted.text
    req2_id = resubmitted.json()["id"]

    withdrawn = write(
        alice_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req2_id}/trekk",
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "trukket"
    assert withdrawn.json()["decided_at"] is not None


# --- Payment blocking enforcement & non-blocking default -------------------------


def test_payment_block_enforcement_and_non_blocking_default(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    admin2_client, _ = _join(client, cid, "admin2@example.no", "admin", "Admin To")
    sup = _create_supplier(client, cid)
    today = today_in_norway().isoformat()

    # 1. Default with NO rules: supplier invoice payment is NOT blocked
    inv_default = _create_supplier_invoice(
        client, cid, sup["id"], invoice_number="DEF-1", gross_amount="30000.00"
    )
    paid_default = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_default['id']}/betalinger",
        json={"paid_on": today, "amount": "30000.00"},
    )
    assert paid_default.status_code == 201, paid_default.text
    assert paid_default.json()["payment_state"] == "betalt"

    # 2. Configure blocking 2-person rule for supplier invoices >= 10 000 NOK
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Betalingssperre >= 10 000",
            "priority": 10,
            "document_kind": "leverandorfaktura",
            "min_amount": "10000.00",
            "required_role": "admin",
            "require_two_approvers": True,
            "block_payment_until_approved": True,
        },
    )
    assert rule.status_code == 201, rule.text

    # Invoice below threshold (5 000 NOK) still pays freely
    inv_small = _create_supplier_invoice(
        client, cid, sup["id"], invoice_number="SMALL-1", gross_amount="5000.00"
    )
    paid_small = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_small['id']}/betalinger",
        json={"paid_on": today, "amount": "5000.00"},
    )
    assert paid_small.status_code == 201, paid_small.text

    # Invoice matching blocking rule (15 000 NOK) is refused before approval
    inv_big = _create_supplier_invoice(
        client, cid, sup["id"], invoice_number="BLOCK-1", gross_amount="15000.00"
    )
    blocked_initial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_big['id']}/betalinger",
        json={"paid_on": today, "amount": "15000.00"},
    )
    assert blocked_initial.status_code == 409
    assert blocked_initial.json()["code"] == "approval_required_before_payment"

    # Submit -> still blocked while venter
    req_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv_big["id"]},
    ).json()["id"]
    blocked_pending = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_big['id']}/betalinger",
        json={"paid_on": today, "amount": "15000.00"},
    )
    assert blocked_pending.status_code == 409
    assert blocked_pending.json()["code"] == "approval_required_before_payment"

    # Step 1 approved (delvis_godkjent) -> still blocked!
    s1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert s1.status_code == 200
    assert s1.json()["status"] == "delvis_godkjent"
    blocked_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_big['id']}/betalinger",
        json={"paid_on": today, "amount": "15000.00"},
    )
    assert blocked_partial.status_code == 409
    assert blocked_partial.json()["code"] == "approval_required_before_payment"

    # Step 2 approved (godkjent) -> payment now succeeds!
    s2 = write(
        admin2_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert s2.status_code == 200
    assert s2.json()["status"] == "godkjent"

    paid_big = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_big['id']}/betalinger",
        json={"paid_on": today, "amount": "15000.00"},
    )
    assert paid_big.status_code == 201, paid_big.text
    assert paid_big.json()["payment_state"] == "betalt"


# --- Travel claim approval sync --------------------------------------------------


def test_travel_claim_approval_syncs_on_final_approval(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    admin2_client, _ = _join(client, cid, "admin2@example.no", "admin", "Admin To")

    # 2-person rule for travel claims
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "To-trinns reise",
            "priority": 10,
            "document_kind": "reise",
            "required_role": "admin",
            "require_two_approvers": True,
        },
    )
    assert rule.status_code == 201, rule.text

    claim = _create_travel_claim(client, cid, title="Konferanse Trondheim", gross_amount="4500.00")
    assert claim["status"] == "utkast"

    submitted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "reise", "document_id": claim["id"]},
    )
    assert submitted.status_code == 201, submitted.text
    req_id = submitted.json()["id"]
    assert submitted.json()["target"]["title"] == "Konferanse Trondheim"
    assert submitted.json()["target"]["counterparty_name"] == "Ola Ansatt"

    # After step 1 (delvis_godkjent), TravelClaim stays utkast
    s1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert s1.status_code == 200
    assert s1.json()["status"] == "delvis_godkjent"
    mid_claim = client.get(f"/api/v1/companies/{cid}/reise/{claim['id']}").json()
    assert mid_claim["status"] == "utkast"

    # After step 2 (godkjent), TravelClaim is automatically marked godkjent!
    s2 = write(
        admin2_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert s2.status_code == 200
    assert s2.json()["status"] == "godkjent"

    final_claim = client.get(f"/api/v1/companies/{cid}/reise/{claim['id']}").json()
    assert final_claim["status"] == "godkjent"
    assert final_claim["approved_by_name"] == "Admin To"
    assert final_claim["approved_at"] is not None


# --- Agent key security & read-only roles ----------------------------------------


def test_agent_key_can_read_and_submit_but_never_approve_reject_or_manage_rules(
    client: TestClient,
) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    sup = _create_supplier(client, cid)
    inv = _create_supplier_invoice(client, cid, sup["id"], invoice_number="KEY-1")

    rule_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "Human rule", "priority": 10, "required_role": "admin"},
    ).json()["id"]

    hdr = agent_header(client, cid, scopes=("read", "write", "post"))

    # Agent CAN read rules
    assert client.get(f"/api/v1/companies/{cid}/attestering/regler", headers=hdr).status_code == 200

    # Agent CANNOT create, patch, or delete rules
    assert (
        client.post(
            f"/api/v1/companies/{cid}/attestering/regler",
            json={"name": "Agent rule"},
            headers=hdr,
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/attestering/regler/{rule_id}",
            json={"active": False},
            headers=hdr,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/companies/{cid}/attestering/regler/{rule_id}",
            headers=hdr,
        ).status_code
        == 403
    )

    # Agent CAN submit a supplier invoice for human approval
    submitted = client.post(
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
        headers=hdr,
    )
    assert submitted.status_code == 201, submitted.text
    req_id = submitted.json()["id"]
    # Even for the owner's key, can_approve and can_reject are False over an API key
    assert submitted.json()["can_approve"] is False
    assert submitted.json()["can_reject"] is False

    # Agent CAN read queue and single request
    assert (
        client.get(f"/api/v1/companies/{cid}/attestering/foresporsler", headers=hdr).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}", headers=hdr
        ).status_code
        == 200
    )

    # Agent CANNOT approve or reject
    app_res = client.post(
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
        headers=hdr,
    )
    assert app_res.status_code == 403
    assert app_res.json()["code"] == "not_for_agent_keys"

    rej_res = client.post(
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/avvis",
        json={"comment": "Avvist av agent"},
        headers=hdr,
    )
    assert rej_res.status_code == 403
    assert rej_res.json()["code"] == "not_for_agent_keys"

    # Agent CAN withdraw an open request it submitted
    withdrawn = client.post(
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/trekk",
        headers=hdr,
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "trukket"


def test_revisor_and_viewer_are_strictly_read_only(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    sup = _create_supplier(client, cid)
    inv = _create_supplier_invoice(client, cid, sup["id"], invoice_number="REV-1")

    rule_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "Kontrollregel", "priority": 10, "required_role": "member"},
    ).json()["id"]
    req_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
    ).json()["id"]

    for role, email in (("revisor", "revisor@example.no"), ("viewer", "leser@example.no")):
        ro_client, ro_uid = _join(client, cid, email, role, f"Bruker {role}")

        # Cannot assign viewer/revisor as designated approver
        bad_rule = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/attestering/regler",
            json={"name": "Ugyldig godkjenner", "approver_user_id": ro_uid},
        )
        assert bad_rule.status_code == 422

        # Read-only user CAN list rules & requests, with all action flags False
        assert ro_client.get(f"/api/v1/companies/{cid}/attestering/regler").status_code == 200
        reqs = ro_client.get(f"/api/v1/companies/{cid}/attestering/foresporsler")
        assert reqs.status_code == 200
        assert reqs.json()[0]["can_approve"] is False
        assert reqs.json()[0]["can_reject"] is False
        assert reqs.json()[0]["can_withdraw"] is False

        # Refused on every write/manage/decision route
        assert (
            write(
                ro_client,
                "POST",
                f"/api/v1/companies/{cid}/attestering/regler",
                json={"name": "Ny regel"},
            ).status_code
            == 403
        )
        assert (
            write(
                ro_client,
                "PATCH",
                f"/api/v1/companies/{cid}/attestering/regler/{rule_id}",
                json={"name": "Endret"},
            ).status_code
            == 403
        )
        assert (
            write(
                ro_client,
                "DELETE",
                f"/api/v1/companies/{cid}/attestering/regler/{rule_id}",
            ).status_code
            == 403
        )
        assert (
            write(
                ro_client,
                "POST",
                f"/api/v1/companies/{cid}/attestering/foresporsler",
                json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
            ).status_code
            == 403
        )
        assert (
            write(
                ro_client,
                "POST",
                f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
                json={},
            ).status_code
            == 403
        )
        assert (
            write(
                ro_client,
                "POST",
                f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/avvis",
                json={"comment": "Nei"},
            ).status_code
            == 403
        )
        assert (
            write(
                ro_client,
                "POST",
                f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/trekk",
            ).status_code
            == 403
        )


# --- GDPR erasure behaviour ------------------------------------------------------


def test_gdpr_erasure_detaches_rule_user_and_tombstones_step_approver(client: TestClient) -> None:
    company, _ = _setup_company(client)
    cid = company["id"]
    sup = _create_supplier(client, cid)

    # User 1: designated on a rule ONLY -> erasing deletes user outright and sets rule approver NULL
    rule_user, rule_user_id = _join(client, cid, "regelbruker@example.no", "member", "Regel Bruker")
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "Regel for avkobling", "priority": 10, "approver_user_id": rule_user_id},
    )
    assert rule.status_code == 201

    plan1 = rule_user.get("/api/v1/account/erasure")
    assert plan1.status_code == 200
    assert plan1.json()["keeps_name"] is False

    erased1 = write(rule_user, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased1.status_code == 204, erased1.text

    rules_after = client.get(f"/api/v1/companies/{cid}/attestering/regler").json()
    assert rules_after[0]["approver_user_id"] is None

    # User 2: approves an attestering request -> erasing keeps tombstone so audit trail stays true
    approver_client, _ = _join(client, cid, "godkjenner@example.no", "admin", "Ingrid Attesterer")
    # Remove rule so default admin approval applies
    write(client, "DELETE", f"/api/v1/companies/{cid}/attestering/regler/{rule.json()['id']}")

    inv = _create_supplier_invoice(client, cid, sup["id"], invoice_number="GDPR-1")
    req_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
    ).json()["id"]

    assert (
        write(
            approver_client,
            "POST",
            f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
            json={"comment": "Godkjent før sletting"},
        ).status_code
        == 200
    )

    plan2 = approver_client.get("/api/v1/account/erasure")
    assert plan2.status_code == 200
    assert plan2.json()["keeps_name"] is True

    erased2 = write(approver_client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased2.status_code == 204, erased2.text

    # Audit trail still shows Ingrid Attesterer on the approval step!
    audit_req = client.get(f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}").json()
    assert audit_req["steps"][0]["actor_name"] == "Ingrid Attesterer"


def test_attestering_migration_downgrade_and_reupgrade() -> None:
    """Verify migration f1a8b3d24e91 cleanly upgrades, downgrades, and re-upgrades."""
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    from myntos.db.base import Base

    backend_root = Path(__file__).resolve().parents[1]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    script = ScriptDirectory.from_config(config)
    revisions = list(reversed(list(script.walk_revisions())))
    target = next(rev for rev in revisions if rev.revision == "f1a8b3d24e91")

    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
        with Operations.context(ctx):
            for rev in revisions:
                rev.module.upgrade()
            insp = sa.inspect(conn)
            for table in ("attestering_rule", "attestering_request", "attestering_step"):
                assert table in insp.get_table_names()

            target.module.downgrade()
            insp_down = sa.inspect(conn)
            for table in ("attestering_rule", "attestering_request", "attestering_step"):
                assert table not in insp_down.get_table_names()

            target.module.upgrade()
            insp_up = sa.inspect(conn)
            for table in ("attestering_rule", "attestering_request", "attestering_step"):
                assert table in insp_up.get_table_names()
    engine.dispose()
