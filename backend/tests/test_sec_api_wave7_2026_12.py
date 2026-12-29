"""Wave 7 security and deduplication regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import KEY_PSD2_EXTENSION, KEY_SCOPE_EXTENSION
from myntos.api.v1 import mva as mva_api
from myntos.api.v1 import mva_helpers
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus, User
from myntos.domain.mva import altinn_import
from tests.conftest import agent_header, app_openapi_schema, register, write
from tests.test_faktura_api import create_draft, issue, make_company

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


def _setup_company(client: TestClient, *, email: str) -> int:
    session = register(client, email=email, full_name="Wave7 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = make_company(client, org_id, orgnr=ORG_A, name="Wave7 Sikkerhet AS")
    return int(company["id"])


def _create_customer_and_recurring(client: TestClient, cid: int) -> tuple[int, int]:
    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@wave7.example.no",
            "recurring_default_channel": "epost",
            "complete_recurring_setup": True,
        },
    )
    assert setup.status_code == 200, setup.text

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde Fast Wave7 AS",
            "orgnr": "910000020",
            "email": "original@example.no",
        },
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    rec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party_id,
            "title": "Månedlig driftsavtale",
            "interval": "maanedlig",
            "next_issue_date": oslo_today().isoformat(),
            "payment_terms_days": 14,
            "lines": [
                {
                    "description": "Drift",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert rec.status_code == 201, rec.text
    return party_id, int(rec.json()["id"])


def test_parties_guard_blocks_paused_auto_email_and_noncanonical_send_paths(
    client: TestClient,
) -> None:
    """Items 1 (api part) & 22: paused auto_email_via_eea and leading-zero approval paths block."""
    cid = _setup_company(client, email="wave7-parties@example.no")
    _verify_all_users(client)
    party_id, tpl_id = _create_customer_and_recurring(client, cid)

    # Item 22: paused plan (enabled=False) with auto_email_via_eea=True MUST still block agent.
    put_paused = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": False,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": True,
        },
    )
    assert put_paused.status_code == 200, put_paused.text

    write_headers = agent_header(client, cid, scopes=["read", "write", "post"])
    refused_paused = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Fast Wave7 AS", "email": "hijack-paused@example.no"},
        headers=write_headers,
    )
    assert refused_paused.status_code == 422, refused_paused.text
    assert refused_paused.json()["code"] == "invalid_auto_purring_plan"

    # Human can still edit while paused.
    human_ok = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Fast Wave7 AS", "email": "human-ok@example.no"},
    )
    assert human_ok.status_code == 200, human_ok.text

    # Turn off auto_email_via_eea so we can test non-canonical send-approval path matching.
    put_off = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": False,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert put_off.status_code == 200, put_off.text

    # Queue POST /faste-fakturaer/{tpl_id}/kjor (key_send -> 202 approval_pending).
    held = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/kjor",
        headers=write_headers,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    # Simulate a legacy/uncanonicalized path with leading zeros stored in AgentApproval.path.
    noncanonical = f"/api/v1/companies/{cid:04d}/faste-fakturaer/{tpl_id:04d}/kjor"

    async def _patch_approval(
        *, path: str | None = None, new_status: AgentApprovalStatus | None = None
    ) -> None:
        async with _sessions(client)() as db:
            values: dict[str, Any] = {}
            if path is not None:
                values["path"] = path
            if new_status is not None:
                values["status"] = new_status
            await db.execute(
                update(AgentApproval).where(AgentApproval.id == approval_id).values(**values)
            )
            await db.commit()

    asyncio.run(_patch_approval(path=noncanonical))

    # Must block in PENDING state even with non-canonical leading-zero path.
    refused_pending = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Fast Wave7 AS", "email": "bypass-pending@example.no"},
        headers=write_headers,
    )
    assert refused_pending.status_code == 422, refused_pending.text
    assert refused_pending.json()["code"] == "invalid_recurring_invoice"

    # Must also block in RUNNING state with non-canonical path.
    asyncio.run(_patch_approval(new_status=AgentApprovalStatus.RUNNING))
    refused_running = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Fast Wave7 AS", "email": "bypass-running@example.no"},
        headers=write_headers,
    )
    assert refused_running.status_code == 422, refused_running.text
    assert refused_running.json()["code"] == "invalid_recurring_invoice"

    # Once DONE, agent edit is allowed again.
    asyncio.run(_patch_approval(new_status=AgentApprovalStatus.DONE))
    allowed = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Fast Wave7 AS", "email": "allowed-after@example.no"},
        headers=write_headers,
    )
    assert allowed.status_code == 200, allowed.text


def test_agent_cannot_change_invoice_due_date_when_auto_purring_email_or_run_active(
    client: TestClient,
) -> None:
    """Item 4: PATCH /faktura/{id}/forfallsdato refuses agent keys when auto-email/run active."""
    cid = _setup_company(client, email="wave7-duedate@example.no")
    _verify_all_users(client)

    today = oslo_today()
    draft = create_draft(
        client,
        cid,
        issue_date=(today - timedelta(days=20)).isoformat(),
        delivery_date=(today - timedelta(days=20)).isoformat(),
        due_date=(today + timedelta(days=10)).isoformat(),
    )
    issued = issue(client, cid, draft["id"]).json()
    doc_id = int(issued["id"])

    # Enable auto_email_via_eea (even paused enabled=False).
    put_on = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": False,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": True,
        },
    )
    assert put_on.status_code == 200, put_on.text

    write_headers = agent_header(client, cid, scopes=["read", "write", "post"])

    # Agent attempting to backdate due_date to trigger unattended purring MUST be refused.
    refused = client.patch(
        f"/api/v1/companies/{cid}/faktura/{doc_id}/forfallsdato",
        json={"due_date": (today - timedelta(days=20)).isoformat()},
        headers=write_headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_auto_purring_plan"

    # Human can still adjust due_date directly.
    human_ok = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/forfallsdato",
        json={"due_date": (today + timedelta(days=12)).isoformat()},
    )
    assert human_ok.status_code == 200, human_ok.text

    # Disable auto_email_via_eea, then queue a purreplan/kjor approval.
    put_off = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": False,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert put_off.status_code == 200, put_off.text

    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
        headers=write_headers,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    # Blocked while purreplan/kjor approval is PENDING and while RUNNING.
    refused_pending = client.patch(
        f"/api/v1/companies/{cid}/faktura/{doc_id}/forfallsdato",
        json={"due_date": (today + timedelta(days=15)).isoformat()},
        headers=write_headers,
    )
    assert refused_pending.status_code == 422, refused_pending.text
    assert refused_pending.json()["code"] == "invalid_auto_purring_plan"

    async def _set_approval_status(new_status: AgentApprovalStatus) -> None:
        async with _sessions(client)() as db:
            await db.execute(
                update(AgentApproval)
                .where(AgentApproval.id == approval_id)
                .values(status=new_status)
            )
            await db.commit()

    asyncio.run(_set_approval_status(AgentApprovalStatus.RUNNING))
    refused_running = client.patch(
        f"/api/v1/companies/{cid}/faktura/{doc_id}/forfallsdato",
        json={"due_date": (today + timedelta(days=15)).isoformat()},
        headers=write_headers,
    )
    assert refused_running.status_code == 422, refused_running.text
    assert refused_running.json()["code"] == "invalid_auto_purring_plan"

    # Once approval finishes (DONE), agent due-date edits are permitted again.
    asyncio.run(_set_approval_status(AgentApprovalStatus.DONE))
    agent_ok = client.patch(
        f"/api/v1/companies/{cid}/faktura/{doc_id}/forfallsdato",
        json={"due_date": (today + timedelta(days=15)).isoformat()},
        headers=write_headers,
    )
    assert agent_ok.status_code == 200, agent_ok.text


def test_recurring_guard_blocks_edits_while_send_approval_is_running(client: TestClient) -> None:
    """Item 21: PATCH /faste-fakturaer/{id} blocks agent edits during RUNNING replay window."""
    cid = _setup_company(client, email="wave7-recurring@example.no")
    _verify_all_users(client)
    _, tpl_id = _create_customer_and_recurring(client, cid)

    write_headers = agent_header(client, cid, scopes=["read", "write", "post"])
    held = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/kjor",
        headers=write_headers,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    async def _set_running_and_backdate(new_status: AgentApprovalStatus) -> None:
        async with _sessions(client)() as db:
            now = utc_now()
            await db.execute(
                update(AgentApproval)
                .where(AgentApproval.id == approval_id)
                .values(
                    status=new_status,
                    created_at=now - timedelta(minutes=10),
                    expires_at=now - timedelta(minutes=5),
                    path=f"/api/v1/companies/{cid:04d}/faste-fakturaer/{tpl_id:04d}/kjor",
                )
            )
            await db.commit()

    asyncio.run(_set_running_and_backdate(AgentApprovalStatus.RUNNING))

    refused = client.patch(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}",
        json={"title": "Mutert under replay"},
        headers=write_headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_recurring_invoice"

    asyncio.run(_set_running_and_backdate(AgentApprovalStatus.DONE))
    allowed = client.patch(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}",
        json={"title": "Oppdatert etter replay"},
        headers=write_headers,
    )
    assert allowed.status_code == 200, allowed.text


def test_autosynk_route_declares_post_scope_and_psd2() -> None:
    """Item 5: PATCH .../samtykke/{consent_id}/autosynk requires post scope + PSD2 approval."""
    schema = app_openapi_schema()
    op = schema["paths"][
        "/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}/autosynk"
    ]["patch"]
    assert op[KEY_SCOPE_EXTENSION] == "post"
    assert op[KEY_PSD2_EXTENSION] is True


def test_mva_lookup_token_reuses_altinn_import_default_token_fetcher() -> None:
    """Item 38: api/v1/mva_helpers._lookup_token reuses altinn_import.default_token_fetcher."""
    assert mva_helpers._lookup_token is altinn_import.default_token_fetcher
    assert mva_api._lookup_token is altinn_import.default_token_fetcher
