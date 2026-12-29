"""Wave 5 security and clean-code regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import oauth_mcp
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.identity.models import User
from myntos.domain.reise.models import TravelClaim
from tests.conftest import agent_header, agent_tokens, join_company, register, write
from tests.test_cashflow_api import create_company

ORG_A = "910000012"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _verify_all_users(client: TestClient) -> None:
    async def _go() -> None:
        async with _sessions(client)() as db:
            await db.execute(update(User).values(email_verified_at=utc_now()))
            await db.commit()

    asyncio.run(_go())


def _setup_as(client: TestClient, *, email: str) -> tuple[int, int]:
    session = register(client, email=email, full_name="Wave5 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Wave5 Sikkerhet AS")
    return org_id, int(company["id"])


def test_agent_party_edit_refused_when_auto_purring_email_enabled(client: TestClient) -> None:
    """Item 1: active auto-purring email plan blocks agent PATCH /parties on customers."""
    _, cid = _setup_as(client, email="autopur-party@example.no")
    _verify_all_users(client)

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde AutoPurring AS",
            "orgnr": "910000020",
            "email": "original@example.no",
        },
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    # Enable unattended auto-purring email delivery.
    put_on = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": True,
        },
    )
    assert put_on.status_code == 200, put_on.text

    # Write-scoped agent key MUST be refused with 422 invalid_auto_purring_plan.
    write_headers = agent_header(client, cid, scopes=["read", "write"])
    refused = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde AutoPurring AS", "email": "hijack@example.no"},
        headers=write_headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_auto_purring_plan"

    # Human session may still edit the customer directly.
    human_ok = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde AutoPurring AS", "email": "verified@example.no"},
    )
    assert human_ok.status_code == 200, human_ok.text
    assert human_ok.json()["email"] == "verified@example.no"

    # Disabling auto_email_via_eea allows agent edits again.
    put_off = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert put_off.status_code == 200, put_off.text

    agent_ok = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde AutoPurring AS", "email": "agent-updated@example.no"},
        headers=write_headers,
    )
    assert agent_ok.status_code == 200, agent_ok.text


def test_employee_approval_fingerprint_hides_colleague_record_mutations(
    client: TestClient,
) -> None:
    """Item 15: employee approval views & approve() pass role+user_id, preventing oracle leaks."""
    owner_email = "owner-oracle@example.no"
    emp_email = "emp-oracle@example.no"
    _, cid = _setup_as(client, email=owner_email)

    # Owner creates their own claim (NOT owned by the employee).
    claim_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Sjefens kvittering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": oslo_today().isoformat(),
                    "description": "Lunsj",
                    "gross_amount": "199.00",
                }
            ],
        },
    )
    assert claim_res.status_code == 201, claim_res.text
    colleague_claim_id = int(claim_res.json()["id"])

    # Owner switches agent access on for the company (ansatt cannot toggle company settings).
    switched = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-access",
        json={"enabled": True},
    )
    assert switched.status_code == 200, switched.text

    # Join an employee (`ansatt`) who lacks LEDGER_READ, and create an employee agent key.
    join_company(client, cid, email=emp_email, role="ansatt")
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ansatt-agent", "scopes": ["read", "write"], "approval_scopes": []},
    )
    assert made.status_code == 201, made.text
    emp_tok = agent_tokens(client, made.json()["connection_key"])["access_token"]
    emp_headers = {"Authorization": f"Bearer {emp_tok}"}

    # Employee also creates their OWN claim so we verify TOCTOU protection still works on it.
    own_claim_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Egen kvittering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": oslo_today().isoformat(),
                    "description": "Kaffe",
                    "gross_amount": "55.00",
                }
            ],
        },
    )
    assert own_claim_res.status_code == 201, own_claim_res.text
    own_claim_id = int(own_claim_res.json()["id"])

    # Employee's agent key queues vedlegg on BOTH colleague's claim and employee's own claim.
    held_colleague = client.post(
        f"/api/v1/companies/{cid}/ansatt/utlegg/{colleague_claim_id}/vedlegg",
        files={"file": ("kvittering.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
        headers=emp_headers,
    )
    assert held_colleague.status_code == 202, held_colleague.text
    colleague_approval_id = int(held_colleague.json()["approval_id"])

    held_own = client.post(
        f"/api/v1/companies/{cid}/ansatt/utlegg/{own_claim_id}/vedlegg",
        files={"file": ("egen.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
        headers=emp_headers,
    )
    assert held_own.status_code == 202, held_own.text
    own_approval_id = int(held_own.json()["approval_id"])

    # Mutate BOTH claims in the database between hold and inspection/approval.
    async def _mutate_claims() -> None:
        async with _sessions(client)() as db:
            await db.execute(
                update(TravelClaim)
                .where(TravelClaim.id == colleague_claim_id)
                .values(title="Hemmelig styremiddag")
            )
            await db.execute(
                update(TravelClaim)
                .where(TravelClaim.id == own_claim_id)
                .values(title="Endret egen kvittering")
            )
            await db.commit()

    asyncio.run(_mutate_claims())

    # Employee inspects /godkjenninger:
    # - Colleague's claim must NOT reveal any mutation warning.
    # - Own claim MUST still show the TOCTOU mutation warning.
    listed = client.get(f"/api/v1/companies/{cid}/godkjenninger")
    assert listed.status_code == 200, listed.text
    rows = {int(a["id"]): a for a in listed.json()}
    colleague_row = rows[colleague_approval_id]
    own_row = rows[own_approval_id]
    assert not any("Grunnlaget er endret" in line for line in colleague_row["target"])
    assert any("Grunnlaget er endret" in line for line in own_row["target"])

    # Approving colleague's claim must NOT return 409 approval_target_changed (oracle leak);
    # instead it replays and fails cleanly (status == "failed").
    colleague_approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{colleague_approval_id}/godkjenn",
        json={"files": [f["id"] for f in colleague_row["files"]]},
    )
    assert colleague_approved.status_code == 200, colleague_approved.text
    assert colleague_approved.json()["status"] == "failed"

    # Approving own mutated claim MUST still refuse with 409 approval_target_changed.
    own_approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{own_approval_id}/godkjenn",
        json={"files": [f["id"] for f in own_row["files"]]},
    )
    assert own_approved.status_code == 409, own_approved.text
    assert own_approved.json()["code"] == "approval_target_changed"


def test_oauth_mcp_package_does_not_export_private_trusted_api_base() -> None:
    """Item 22(b): zero-caller private _trusted_api_base is removed from oauth_mcp.__init__."""
    assert not hasattr(oauth_mcp, "_trusted_api_base")
    assert "_trusted_api_base" not in oauth_mcp.__all__
