"""Regression tests for be-leverandor-attestering deep audit (Pass 2).

Covers:
1. ``leverandor``: ``_validate_exchange_rate`` extreme-exponent handoff check
   (``Decimal("1e100000")``) across all direct callers, manual ``NOK`` rate
   validation in FX revaluation, partial FX payment & credit-note offset guard
   against stranding 0.01 NOK carrying value, FX revaluation lock ordering and
   no-I/O-under-lock retry, and PostgreSQL int32 + NUL-byte guards.
2. ``attestering``: multi-rule 2-step Step-1 eligibility (OWNER 1-step + ADMIN
   2-step and designated MEMBER + departed-approver OWNER fallback), bank
   account add/clear drift detection in ``approve_request``, empty/zero
   ``TravelClaim`` rejection at submission, dead-code removal, and int32 + NUL
   guards.
3. ``avtaler``: explicit empty ``lease_ids=[]`` refusal (no accidental
   all-lease billing), dead ``_verify_project`` re-export removal, and int32 +
   NUL guards.
4. ``firmakort``: pure foreign-NOK resolution (no ORM mutation on failed
   booking), ASCII-only digit enforcement for ``last_four`` and
   ``liability_account``, sanitized invalid-date CSV warnings, and int32 + NUL
   guards.
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from myntos.domain.attestering.models import (
    AttesteringRule,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.attestering.service import _hydration as attestering_hydration
from myntos.domain.attestering.service import eligibility as attestering_eligibility
from myntos.domain.attestering.service import rules as attestering_rules
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.faktura.errors import InvalidExchangeRateError
from myntos.domain.firmakort import parsers as firmakort_parsers
from myntos.domain.firmakort.errors import InvalidCorporateCardError
from myntos.domain.firmakort.models import CardTransaction
from myntos.domain.firmakort.service import _common as firmakort_common
from myntos.domain.firmakort.service import booking as firmakort_booking
from myntos.domain.identity.models import OrganizationRole
from myntos.domain.ledger.errors import AccountNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor import revaluation as leverandor_revaluation
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.reise.models import ClaimStatus, ClaimType, TravelClaim
from tests.conftest import register, verify_latest_email, write
from tests.test_kontoplan import in_app

YEAR = 2026
TODAY = date(YEAR, 4, 15)
HUGE_ID = 2_147_483_648  # > PostgreSQL signed int32 max


def _create_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str,
    name: str = "Audit Pass 2 AS",
) -> tuple[dict[str, Any], int]:
    session = register(client, email, full_name="Eier Pass To")
    org_id = session["memberships"][0]["organization_id"]
    uid = int(session["user"]["id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "organisation_form": "AS",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    return res.json(), uid


def _join(
    owner_client: TestClient,
    company_id: int,
    email: str,
    role: str,
    full_name: str,
) -> tuple[TestClient, int]:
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


def _party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
    orgnr: str | None = "915933149",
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


# --- 1. Leverandor --------------------------------------------------------------


def test_leverandor_exchange_rate_extreme_exponents_and_manual_nok_rate(
    client: TestClient,
) -> None:
    """Verify handoff: extreme exponents like Decimal('1e100000') fail cleanly everywhere."""
    for bad in (
        Decimal("1e100000"),
        Decimal("-1e100000"),
        Decimal("1e-100000"),
        Decimal("0e100000"),
        Decimal("sNaN"),
        Decimal("Infinity"),
    ):
        with pytest.raises(InvalidExchangeRateError):
            leverandor_service._validate_exchange_rate(bad)

    for bad_nok in (Decimal("5.0"), Decimal("1e100000"), Decimal("NaN"), Decimal("sNaN")):
        with pytest.raises(InvalidExchangeRateError):
            leverandor_revaluation._validate_manual_rates({"NOK": bad_nok})
    assert leverandor_revaluation._validate_manual_rates({"NOK": Decimal("1")}) == {}

    co, _ = _create_company(client, email="p2-fx@example.no", orgnr="910000004")
    cid = co["id"]
    sup = _party(client, cid, party_type="leverandor", name="Tokyo Parts KK")

    # Direct API call with huge rate on EUR and invalid manual NOK rate on revaluation
    bad_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "EXTREME-FX",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "currency": "EUR",
            "exchange_rate": "1e100000",
            "type_code": "varekjop",
            "gross_amount": "10.00",
            "tax_code": "0",
        },
    )
    assert bad_inv.status_code == 422, bad_inv.text
    assert bad_inv.json()["code"] == "invalid_exchange_rate"

    bad_reval_nok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": f"{YEAR}-12-31", "rates": {"NOK": "1e100000"}},
    )
    assert bad_reval_nok.status_code == 422, bad_reval_nok.text
    assert bad_reval_nok.json()["code"] == "invalid_exchange_rate"


def test_leverandor_fx_tiny_nok_partial_payment_and_offset_do_not_strand_invoice(
    client: TestClient,
) -> None:
    """Partial payment/offset on a 0.01 NOK FX balance must refuse cleanly instead of stranding."""
    co, _ = _create_company(client, email="p2-fx-strand@example.no", orgnr="910000012")
    cid = co["id"]
    sup = _party(client, cid, party_type="leverandor", name="Tiny JPY Vendor")

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "JPY-STRAND-1",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "currency": "JPY",
            "exchange_rate": "0.001000",
            "type_code": "varekjop",
            "gross_amount": "10.00",
            "tax_code": "0",
        },
    )
    assert inv.status_code == 201, inv.text
    inv_id = inv.json()["id"]
    assert inv.json()["nok_gross_total"] == "0.01"

    # Partial payment of 5.00 JPY would drain 0.01 NOK to 0.00 and strand remaining 5.00 JPY!
    partial_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_id}/betalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "5.00"},
    )
    assert partial_pay.status_code == 422, partial_pay.text
    assert partial_pay.json()["code"] == "invalid_amount"

    # Credit note of 10.00 JPY @ 0.001 = 0.01 NOK: partial offset of 5.00 JPY must also refuse
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "JPY-CN-1",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "currency": "JPY",
            "exchange_rate": "0.001000",
            "is_credit_note": True,
            "type_code": "varekjop",
            "gross_amount": "10.00",
            "tax_code": "0",
        },
    )
    assert cn.status_code == 201, cn.text
    cn_id = cn.json()["id"]

    partial_offset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_id}/avregn",
        json={
            "supplier_invoice_id": inv_id,
            "applied_amount": "5.00",
            "applied_date": TODAY.isoformat(),
        },
    )
    assert partial_offset.status_code == 422, partial_offset.text
    assert partial_offset.json()["code"] == "invalid_amount"

    # Full offset of all 10.00 JPY settles both cleanly with 0.01 NOK!
    full_offset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{cn_id}/avregn",
        json={
            "supplier_invoice_id": inv_id,
            "applied_amount": "10.00",
            "applied_date": TODAY.isoformat(),
        },
    )
    assert full_offset.status_code == 201, full_offset.text
    assert full_offset.json()["invoice_payment_state"] == "betalt"
    assert full_offset.json()["credit_note_payment_state"] == "betalt"


def test_leverandor_revaluation_locks_journal_before_planning_and_no_http_while_locked() -> None:
    """post_fx_revaluation acquires FY -> Journal FOR UPDATE before planning & never does HTTP."""
    post_src = inspect.getsource(leverandor_revaluation.post_fx_revaluation)
    plan_src = inspect.getsource(leverandor_revaluation._plan_fx_revaluation)
    assert post_src.index("with_for_update()") < post_src.index("_plan_fx_revaluation(")
    assert "if for_booking:" in plan_src and "ExchangeRateUnavailableError" in plan_src


def test_leverandor_int32_and_nul_byte_guards(client: TestClient) -> None:
    co, _ = _create_company(client, email="p2-lev-int32@example.no", orgnr="910000020")
    cid = co["id"]
    sup = _party(client, cid, party_type="leverandor", name="Nul Guard AS")

    # Out-of-int32 IDs return clean 404 / empty list rather than PostgreSQL DataError 500
    assert client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{HUGE_ID}").status_code == 404
    listed = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer", params={"party_id": HUGE_ID}
    )
    assert listed.status_code == 200 and listed.json()["items"] == []
    preps = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd", params={"party_id": HUGE_ID}
    )
    assert preps.status_code == 200 and preps.json()["items"] == []
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer/{HUGE_ID}/betalinger",
            json={"paid_on": TODAY.isoformat(), "amount": "10.00"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer/{HUGE_ID}/reversering",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer/avregninger/{HUGE_ID}/reversering",
            json={"reason": "Reverserer feil avregning"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{HUGE_ID}/reverser",
            json={"reason": "Reverserer feil forskudd"},
        ).status_code
        == 404
    )

    # NUL byte in supplier invoice payload -> 422, never PG 500
    nul_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "INV\x001",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "100.00",
        },
    )
    assert nul_inv.status_code == 422, nul_inv.text


# --- 2. Attestering -------------------------------------------------------------


def test_attestering_multi_rule_step1_eligibility_and_dead_code_removed(
    client: TestClient,
) -> None:
    """ADMIN can start Step 1 under OWNER(1-step) + ADMIN(2-step), while OWNER must finish."""
    assert not hasattr(attestering_rules, "evaluate_matching_rules")
    assert (
        "active_write_members"
        not in inspect.signature(attestering_hydration._eligibility_for_rule).parameters
    )

    # Unit test: designated MEMBER (1-step) + departed-approver OWNER fallback (1-step)
    r_desig = AttesteringRule(
        id=1,
        company_id=1,
        name="Designated Bob",
        priority=10,
        active=True,
        document_kind=RuleDocumentKind.ALLE.value,
        required_role=RequiredApproverRole.MEMBER.value,
        approver_user_id=10,
        require_two_approvers=False,
        block_payment_until_approved=False,
    )
    r_fallback = AttesteringRule(
        id=2,
        company_id=1,
        name="Departed Owner",
        priority=20,
        active=True,
        document_kind=RuleDocumentKind.ALLE.value,
        required_role=RequiredApproverRole.OWNER.value,
        approver_user_id=99,  # not in active_member_roles
        require_two_approvers=False,
        block_payment_until_approved=False,
    )
    roles = {10: OrganizationRole.MEMBER, 20: OrganizationRole.OWNER, 30: OrganizationRole.ADMIN}
    assert (
        attestering_eligibility.actor_eligible_for_rules(
            [r_desig, r_fallback],
            user_id=10,
            role=OrganizationRole.MEMBER,
            approved_actors=set(),
            active_member_roles=roles,
        )[0]
        is True
    )
    # Step 2 after Bob: ADMIN cannot satisfy OWNER fallback, OWNER can
    assert (
        attestering_eligibility.actor_eligible_for_rules(
            [r_desig, r_fallback],
            user_id=30,
            role=OrganizationRole.ADMIN,
            approved_actors={10},
            active_member_roles=roles,
        )[0]
        is False
    )
    assert (
        attestering_eligibility.actor_eligible_for_rules(
            [r_desig, r_fallback],
            user_id=20,
            role=OrganizationRole.OWNER,
            approved_actors={10},
            active_member_roles=roles,
        )[0]
        is True
    )

    # API test: Rule 1 OWNER(1-step) + Rule 2 ADMIN(2-step)
    co, _ = _create_company(client, email="p2-att-owner@example.no", orgnr="910000039")
    cid = co["id"]
    admin1, _ = _join(client, cid, "p2-att-admin1@example.no", "admin", "Admin En")
    admin2, _ = _join(client, cid, "p2-att-admin2@example.no", "admin", "Admin To")
    member, _ = _join(client, cid, "p2-att-member@example.no", "member", "Medlem Innsender")
    sup = _party(client, cid, party_type="leverandor", name="Multi Rule Supplier AS")

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/attestering/regler",
            json={
                "name": "Eierkontroll",
                "priority": 10,
                "document_kind": "leverandorfaktura",
                "required_role": "owner",
                "require_two_approvers": False,
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/attestering/regler",
            json={
                "name": "To-trinns admin",
                "priority": 20,
                "document_kind": "leverandorfaktura",
                "required_role": "admin",
                "require_two_approvers": True,
            },
        ).status_code
        == 201
    )

    inv = write(
        member,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "MR-1",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "5000.00",
            "tax_code": "1",
        },
    )
    assert inv.status_code == 201, inv.text
    req = write(
        member,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv.json()["id"]},
    )
    assert req.status_code == 201, req.text
    req_id = req.json()["id"]
    assert req.json()["required_approvals"] == 2

    # Member cannot take Step 1 (fails ADMIN 2-step rule)
    assert (
        write(
            member,
            "POST",
            f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
            json={},
        ).status_code
        == 403
    )

    # Admin 1 CAN take Step 1 -> delvis_godkjent
    s1 = write(
        admin1,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "Admin 1 kontrollerer"},
    )
    assert s1.status_code == 200, s1.text
    assert s1.json()["status"] == "delvis_godkjent"

    # Admin 2 CANNOT finish Step 2 (OWNER rule still unsatisfied!)
    s2_bad = write(
        admin2,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert s2_bad.status_code == 403, s2_bad.text

    # Owner finishes Step 2 -> godkjent!
    s2_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "Eier godkjenner"},
    )
    assert s2_ok.status_code == 200, s2_ok.text
    assert s2_ok.json()["status"] == "godkjent"


def test_attestering_bank_account_add_drift_empty_claim_and_int32_nul_guards(
    client: TestClient,
) -> None:
    co, _ = _create_company(client, email="p2-att-drift@example.no", orgnr="910000047")
    cid = co["id"]
    admin, _ = _join(client, cid, "p2-att-drift-admin@example.no", "admin", "Admin Drift")
    sup = _party(client, cid, party_type="leverandor", name="Drift Leverandør AS")

    # Invoice created WITHOUT bank account, submitted, then bank account added before approval
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "DRIFT-BANK-1",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "2500.00",
            "tax_code": "1",
        },
    ).json()
    req = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv["id"]},
    ).json()
    assert req["approved_bank_account"] is None

    async def _mutate_bank_and_seed_empty_claim(db: Any) -> int:
        await db.execute(
            update(SupplierInvoice)
            .where(SupplierInvoice.id == inv["id"])
            .values(supplier_bank_account="15062033158")
        )
        empty_claim = TravelClaim(
            company_id=cid,
            claim_number=999,
            claim_type=ClaimType.UTLEGG.value,
            claimant_name="Tomt Krav",
            title="Tomt utlegg",
            status=ClaimStatus.UTKAST.value,
            total_amount=Decimal("0.00"),
            taxable_amount=Decimal("0.00"),
            tax_free_amount=Decimal("0.00"),
        )
        db.add(empty_claim)
        await db.flush()
        return int(empty_claim.id)

    empty_claim_id = in_app(client, _mutate_bank_and_seed_empty_claim)

    # Approval MUST fail with 409 approval_conflict because bank account drifted from None -> set
    drift_res = write(
        admin,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req['id']}/godkjenn",
        json={},
    )
    assert drift_res.status_code == 409, drift_res.text
    assert drift_res.json()["code"] == "approval_conflict"

    # Submitting an empty 0 kr travel claim MUST fail up front with 409 approval_conflict
    empty_sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "reise", "document_id": empty_claim_id},
    )
    assert empty_sub.status_code == 409, empty_sub.text
    assert empty_sub.json()["code"] == "approval_conflict"

    # Out-of-int32 IDs & NUL bytes
    assert (
        client.get(f"/api/v1/companies/{cid}/attestering/foresporsler/{HUGE_ID}").status_code == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/attestering/regler/{HUGE_ID}",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/attestering/regler",
            json={"name": "BadUser", "approver_user_id": HUGE_ID},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/attestering/regler",
            json={"name": "Bad\x00Rule"},
        ).status_code
        == 422
    )


# --- 3. Avtaler -----------------------------------------------------------------


def test_avtaler_empty_lease_ids_refuses_and_int32_nul_guards(client: TestClient) -> None:
    assert not hasattr(avtaler_service, "_verify_project")

    co, _ = _create_company(client, email="p2-avtaler@example.no", orgnr="910000055")
    cid = co["id"]
    tenant = _party(client, cid, party_type="kunde", name="Leietaker Pass To AS", orgnr="910000063")

    lease = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "Fjordgata 1",
            "unit_label": "2. etg",
            "tenant_party_id": tenant["id"],
            "start_date": f"{YEAR}-01-01",
            "monthly_rent_nok": "12000.00",
        },
    )
    assert lease.status_code == 201, lease.text

    # Explicit empty lease_ids=[] MUST refuse with 422 and create 0 drafts!
    empty_gen = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": YEAR, "month": 5, "lease_ids": []},
    )
    assert empty_gen.status_code == 422, empty_gen.text
    drafts_after = client.get(f"/api/v1/companies/{cid}/faktura").json()
    assert drafts_after == []

    # Out-of-int32 IDs & NUL bytes
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/avtaler/kontrakter/{HUGE_ID}").status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/avtaler/utleie/{HUGE_ID}").status_code
        == 404
    )
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/avtaler/sjekklister/{HUGE_ID}"
        ).status_code
        == 404
    )
    chk_list = client.get(
        f"/api/v1/companies/{cid}/avtaler/sjekklister", params={"project_id": HUGE_ID}
    )
    assert chk_list.status_code == 200 and chk_list.json() == []
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/avtaler/kontrakter",
            json={
                "title": "Avtale\x00Bad",
                "counterparty_name": "Motpart AS",
                "start_date": TODAY.isoformat(),
            },
        ).status_code
        == 422
    )


# --- 4. Firmakort ---------------------------------------------------------------


def test_firmakort_ascii_digits_sanitized_warnings_pure_booking_and_int32_nul(
    client: TestClient,
) -> None:
    # Non-ASCII digits rejected in last_four
    for bad_four in ("²³⁴⁵", "\uff11\uff12\uff13\uff14", "12\x0034"):
        with pytest.raises(InvalidCorporateCardError):
            firmakort_common._clean_last_four(bad_four)

    # Malformed date warning strips control / bidi / newline chars
    csv_bad_date = (
        "Dato;Brukersted;Beløp NOK\nbad\x07\u202e\tdate;Kaffe;49,00\n14.03.2026;Ruter;44,00\n"
    ).encode("utf-8")
    parsed = firmakort_parsers.parse_card_csv(csv_bad_date)
    assert len(parsed.warnings) == 1
    assert "\x07" not in parsed.warnings[0]
    assert "\u202e" not in parsed.warnings[0]
    assert "\t" not in parsed.warnings[0]

    co, uid = _create_company(client, email="p2-fk@example.no", orgnr="910000071")
    cid = co["id"]

    # Non-ASCII liability account & NUL byte rejected with 422; huge employee_id -> 404
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/firmakort/kort",
            json={
                "card_name": "Kort",
                "last_four": "1234",
                "holder_name": "Ola",
                "liability_account": "\uff12\uff13\uff18\uff15",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/firmakort/kort",
            json={
                "card_name": "Kort\x00Bad",
                "last_four": "1234",
                "holder_name": "Ola",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/firmakort/kort",
            json={
                "card_name": "Kort",
                "last_four": "1234",
                "holder_name": "Ola",
                "employee_id": HUGE_ID,
            },
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/firmakort/kort/{HUGE_ID}",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/firmakort/transaksjoner/{HUGE_ID}",
            json={"receipt_missing": False},
        ).status_code
        == 404
    )

    # Pure foreign NOK resolution: failed booking must NOT mutate tx.amount/foreign_amount
    card = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={"card_name": "USD Kort", "last_four": "4321", "holder_name": "Kari"},
    ).json()
    usd_csv = b"Date,Merchant,Amount,Currency\n2026-03-10,SaaS Inc,100.00,USD\n"
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card['id']}/importer",
        files={"file": ("usd.csv", usd_csv, "text/csv")},
        data={"valutakurs": "10.00"},
    )
    assert imp.status_code == 201, imp.text
    tx_id = imp.json()["transactions"][0]["id"]

    async def _check_no_mutation_on_failed_booking(db: Any) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(AccountNotFoundError):
            await firmakort_booking.book_transaction(
                db,
                company=company,
                tx_id=tx_id,
                expense_account="9999",
                nok_amount=Decimal("1234.56"),
                user_id=uid,
            )
        tx = await db.get(CardTransaction, tx_id)
        assert tx is not None
        assert tx.amount == Decimal("1000.00")
        assert tx.foreign_amount == Decimal("100.00")

    in_app(client, _check_no_mutation_on_failed_booking)
