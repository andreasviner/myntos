"""Wave 6 security regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus, User
from myntos.domain.reise.models import TravelClaim
from tests.conftest import (
    agent_header,
    agent_tokens,
    join_company,
    login_with_password,
    register,
    write,
)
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
    session = register(client, email=email, full_name="Wave6 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Wave6 Sikkerhet AS")
    return org_id, int(company["id"])


def test_owner_viewing_employee_approval_uses_key_owner_fingerprint_role_and_user(
    client: TestClient,
) -> None:
    """Item 11(a): OWNER viewing EMPLOYEE pending approval must not falsely flag drift."""
    owner_email = "owner-wave6-fp@example.no"
    emp_email = "emp-wave6-fp@example.no"
    _, cid = _setup_as(client, email=owner_email)

    # Owner creates their own claim (colleague record from the employee's perspective).
    colleague_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Eiers kvittering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": oslo_today().isoformat(),
                    "description": "Kontorrekvisita",
                    "gross_amount": "249.00",
                }
            ],
        },
    )
    assert colleague_claim.status_code == 201, colleague_claim.text
    colleague_claim_id = int(colleague_claim.json()["id"])

    # Owner enables agent access before inviting the employee.
    switched = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-access",
        json={"enabled": True},
    )
    assert switched.status_code == 200, switched.text

    # Employee joins (`ansatt`) and creates their own claim + agent key.
    join_company(client, cid, email=emp_email, role="ansatt")
    own_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Ansatts kvittering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": oslo_today().isoformat(),
                    "description": "Bussbillett",
                    "gross_amount": "42.00",
                }
            ],
        },
    )
    assert own_claim.status_code == 201, own_claim.text
    own_claim_id = int(own_claim.json()["id"])

    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ansatt-wave6", "scopes": ["read", "write"], "approval_scopes": []},
    )
    assert made.status_code == 201, made.text
    emp_tok = agent_tokens(client, made.json()["connection_key"])["access_token"]
    emp_headers = {"Authorization": f"Bearer {emp_tok}"}

    # Employee's key queues vedlegg on both colleague's claim and employee's own claim.
    held_colleague = client.post(
        f"/api/v1/companies/{cid}/ansatt/utlegg/{colleague_claim_id}/vedlegg",
        files={"file": ("kollega.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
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

    # Sign back in as OWNER (who has MEMBER_MANAGE + LEDGER_READ) and inspect /godkjenninger.
    rel = login_with_password(client, owner_email)
    assert rel.status_code == 200, rel.text

    listed = client.get(f"/api/v1/companies/{cid}/godkjenninger")
    assert listed.status_code == 200, listed.text
    rows = {int(row["id"]): row for row in listed.json()}

    # Neither unchanged approval may falsely display a fingerprint drift warning to OWNER,
    # while describe() still stays viewer-scoped so OWNER sees the target description.
    assert not any("Grunnlaget er endret" in line for line in rows[colleague_approval_id]["target"])
    assert not any("Grunnlaget er endret" in line for line in rows[own_approval_id]["target"])
    assert any("Eiers kvittering" in line for line in rows[colleague_approval_id]["target"])

    # Mutate employee's own claim: OWNER must now see drift warning on own_approval_id only.
    async def _mutate_own() -> None:
        async with _sessions(client)() as db:
            await db.execute(
                update(TravelClaim)
                .where(TravelClaim.id == own_claim_id)
                .values(title="Endret ansattkvittering")
            )
            await db.commit()

    asyncio.run(_mutate_own())

    listed_after = client.get(f"/api/v1/companies/{cid}/godkjenninger")
    assert listed_after.status_code == 200, listed_after.text
    rows_after = {int(row["id"]): row for row in listed_after.json()}
    assert not any(
        "Grunnlaget er endret" in line for line in rows_after[colleague_approval_id]["target"]
    )
    assert any("Grunnlaget er endret" in line for line in rows_after[own_approval_id]["target"])


def test_agent_party_edit_blocked_while_send_approval_is_running(client: TestClient) -> None:
    """Item 12(a): PATCH /parties refuses agent edits while a send approval is RUNNING."""
    _, cid = _setup_as(client, email="running-send-party@example.no")
    _verify_all_users(client)

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde Running Replay AS",
            "orgnr": "910000020",
            "email": "original@example.no",
        },
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    write_headers = agent_header(client, cid, scopes=["read", "write", "post"])

    # Queue POST /utsendelse/purreplan/kjor (key_send -> 202 approval_pending).
    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
        headers=write_headers,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    # Transition the approval to RUNNING (simulating approvals.py replay in progress, even
    # if expires_at has just elapsed).
    async def _set_status(new_status: AgentApprovalStatus, *, expired: bool = False) -> None:
        async with _sessions(client)() as db:
            values: dict[str, Any] = {"status": new_status}
            if expired:
                now = utc_now()
                values["created_at"] = now - timedelta(minutes=10)
                values["expires_at"] = now - timedelta(minutes=5)
            await db.execute(
                update(AgentApproval).where(AgentApproval.id == approval_id).values(**values)
            )
            await db.commit()

    asyncio.run(_set_status(AgentApprovalStatus.RUNNING, expired=True))

    refused = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Running Replay AS", "email": "swap-during-replay@example.no"},
        headers=write_headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_recurring_invoice"

    # Once the replay completes (DONE), agent customer edits succeed again.
    asyncio.run(_set_status(AgentApprovalStatus.DONE))
    allowed = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Running Replay AS", "email": "after-done@example.no"},
        headers=write_headers,
    )
    assert allowed.status_code == 200, allowed.text


def test_agent_cannot_disable_or_modify_purreplan_when_auto_email_enabled(
    client: TestClient,
) -> None:
    """Item 12(b): agent key cannot disarm auto_email_via_eea or mutate an email-armed plan."""
    _, cid = _setup_as(client, email="purreplan-disarm@example.no")
    _verify_all_users(client)

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde Beskyttet AS",
            "orgnr": "910000020",
            "email": "safe@example.no",
        },
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    base_plan = {
        "enabled": True,
        "reminder_days_after_due": 7,
        "purring_days_after_due": 15,
        "inkassovarsel_days_after_due": 30,
        "include_default_interest": True,
        "auto_email_via_eea": True,
    }
    put_on = write(client, "PUT", f"/api/v1/companies/{cid}/utsendelse/purreplan", json=base_plan)
    assert put_on.status_code == 200, put_on.text

    write_headers = agent_header(client, cid, scopes=["read", "write"])

    # Agent key cannot disable auto_email_via_eea (whether enabled=True or enabled=False),
    # nor modify the plan while auto_email_via_eea is enabled.
    for attempt in (
        {**base_plan, "auto_email_via_eea": False},
        {**base_plan, "enabled": False, "auto_email_via_eea": False},
        {**base_plan, "reminder_days_after_due": 3, "auto_email_via_eea": True},
    ):
        refused = client.put(
            f"/api/v1/companies/{cid}/utsendelse/purreplan",
            json=attempt,
            headers=write_headers,
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "not_for_agent_keys"

    # Therefore the parties.py guard remains armed against the agent key.
    party_refused = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Beskyttet AS", "email": "hijack@example.no"},
        headers=write_headers,
    )
    assert party_refused.status_code == 422, party_refused.text
    assert party_refused.json()["code"] == "invalid_auto_purring_plan"

    # Human owner turns off auto_email_via_eea.
    put_off = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={**base_plan, "auto_email_via_eea": False},
    )
    assert put_off.status_code == 200, put_off.text

    # Now agent key can adjust non-email settings, while re-enabling auto_email_via_eea stays 403.
    agent_ok = client.put(
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={**base_plan, "reminder_days_after_due": 10, "auto_email_via_eea": False},
        headers=write_headers,
    )
    assert agent_ok.status_code == 200, agent_ok.text
    assert agent_ok.json()["reminder_days_after_due"] == 10

    re_enable = client.put(
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={**base_plan, "auto_email_via_eea": True},
        headers=write_headers,
    )
    assert re_enable.status_code == 403, re_enable.text
    assert re_enable.json()["code"] == "not_for_agent_keys"
