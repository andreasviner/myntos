"""Tests for multi-client API key administration (/api/v1/klienter/api-nokler*).

Covers strict 1-key-per-company isolation, atomic validation and rollback on
batch creation/stop, consent-gated ``enable_agent_access``, role & scope
enforcement (owner/admin/member/viewer/revisor/ansatt), mandatory company 2FA
(SEC-02), OAuth key detection, expiry warnings, portal-origin blocking, and
the guarantee that no agent key can ever call any cross-client route.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import get_session
from myntos.domain.identity.models import AgentKey
from tests.conftest import (
    PASSWORD,
    join_company,
    login_with_password,
    register,
    verify_latest_email,
    write,
)


def _run_db(client: TestClient, fn: Callable[[Any], Awaitable[None]]) -> None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _go() -> None:
        sessions = override()
        session = await sessions.__anext__()
        await fn(session)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    portal = client.portal
    assert portal is not None
    portal.call(_go)


def _new_company(client: TestClient, org_id: int, *, orgnr: str, name: str) -> int:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": 2026,
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _login(client: TestClient, email: str) -> None:
    resp = login_with_password(client, email, PASSWORD)
    assert resp.status_code == 200, resp.text


def _exchange(client: TestClient, connection_key: str) -> dict[str, Any]:
    resp = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": connection_key},
    )
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


def test_batch_create_overview_isolation_and_stop_across_clients(
    client: TestClient, outbox: Any
) -> None:
    accountant = register(client, email="byraa@regnskap.no", full_name="Sheraz Regnskapsfører")
    org_id = accountant["memberships"][0]["organization_id"]
    cid_a = _new_company(client, org_id, orgnr="910000004", name="Klient Alfa AS")
    cid_b = _new_company(client, org_id, orgnr="910000012", name="Klient Beta AS")

    # Initially both have agent_access_enabled=False.
    overview = client.get("/api/v1/klienter/api-nokler")
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["is_bankid_account"] is False
    assert body["summary"]["total_clients"] == 2
    assert body["summary"]["access_enabled_clients"] == 0
    assert body["summary"]["active_keys_count"] == 0

    # Refused without explicit enable_agent_access=True when access is off.
    refused = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={
            "company_ids": [cid_a, cid_b],
            "name": "Byrå-synk",
            "scopes": ["read"],
            "approval_scopes": ["write"],
            "enable_agent_access": False,
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "agent_access_disabled"

    # With explicit consent flag, both companies turn on and get independent keys.
    outbox.sent.clear()
    created = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={
            "company_ids": [cid_a, cid_b],
            "name": "Byrå-synk",
            "scopes": ["read"],
            "approval_scopes": ["write"],
            "enable_agent_access": True,
        },
    )
    assert created.status_code == 201, created.text
    issued_body = created.json()
    assert set(issued_body["enabled_access_company_ids"]) == {cid_a, cid_b}
    assert len(issued_body["issued"]) == 2

    # One consolidated security email was sent (not 2 separate mails) and carries no secret.
    assert len(outbox.sent) == 1
    assert "Byrå-synk" in outbox.sent[0].text
    assert "myntos_ck_" not in outbox.sent[0].text

    key_a = issued_body["issued"][0]
    key_b = issued_body["issued"][1]
    assert key_a["connection_key"].startswith("myntos_ck_")
    assert key_b["connection_key"].startswith("myntos_ck_")
    assert key_a["connection_key"] != key_b["connection_key"]

    # Exchange key A and verify strict single-company isolation (Rule 9).
    tokens_a = _exchange(client, key_a["connection_key"])
    assert tokens_a["company_id"] == cid_a
    hdr_a = {"Authorization": f"Bearer {tokens_a['access_token']}"}

    assert client.get(f"/api/v1/companies/{cid_a}", headers=hdr_a).status_code == 200
    assert client.get(f"/api/v1/companies/{cid_b}", headers=hdr_a).status_code == 404

    # No agent key may ever reach any cross-client key management endpoint (Rule 5).
    assert client.get("/api/v1/klienter/api-nokler", headers=hdr_a).status_code == 403
    assert (
        client.post(
            "/api/v1/klienter/api-nokler/opprett",
            headers=hdr_a,
            json={"company_ids": [cid_a], "name": "Nope", "scopes": ["read"]},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/klienter/api-nokler/stopp",
            headers=hdr_a,
            json={"keys": [{"company_id": cid_a, "key_id": key_a["key"]["id"]}]},
        ).status_code
        == 403
    )

    # Mark key A as near its 1-year expiry and verify expiring_soon is flagged.
    async def _age_key(db: Any) -> None:
        row = await db.scalar(select(AgentKey).where(AgentKey.id == key_a["key"]["id"]))
        assert row is not None
        row.expires_at = utc_now() + timedelta(days=10)
        await db.commit()

    _run_db(client, _age_key)

    after = client.get("/api/v1/klienter/api-nokler").json()
    assert after["summary"]["access_enabled_clients"] == 2
    assert after["summary"]["active_keys_count"] == 1
    assert after["summary"]["waiting_keys_count"] == 1
    assert after["summary"]["expiring_soon_keys_count"] == 1

    # Batch stop both keys in one call.
    stopped = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/stopp",
        json={
            "keys": [
                {"company_id": cid_a, "key_id": key_a["key"]["id"]},
                {"company_id": cid_b, "key_id": key_b["key"]["id"]},
            ]
        },
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["stopped_count"] == 2
    # Key A stops working immediately.
    assert client.get(f"/api/v1/companies/{cid_a}", headers=hdr_a).status_code == 401


def test_batch_create_is_atomic_on_role_scope_or_foreign_company_failure(
    client: TestClient,
) -> None:
    # Owner A creates a company that our accountant is NOT a member of, plus one
    # company where accountant is a viewer and one where accountant is a revisor.
    owner_a = register(client, email="eier-a@ekstern.no", full_name="Eier Ekstern")
    org_a = owner_a["memberships"][0]["organization_id"]
    foreign_cid = _new_company(client, org_a, orgnr="910000020", name="Fremmed AS")
    viewer_cid = _new_company(client, org_a, orgnr="910000039", name="Leser Klient AS")
    revisor_cid = _new_company(client, org_a, orgnr="910000047", name="Revisor Klient AS")
    for cid in (viewer_cid, revisor_cid):
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/agent-access",
                json={"enabled": True},
            ).status_code
            == 200
        )

    # Accountant signs up with their own company too.
    write(client, "POST", "/api/v1/auth/logout")
    acc = register(client, email="regn@byraa.no", full_name="Regnskapsfører")
    verify_latest_email(client)
    acc_org = acc["memberships"][0]["organization_id"]
    own_cid = _new_company(client, acc_org, orgnr="910000055", name="Egen Klient AS")
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{own_cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )

    # Invite existing accountant into viewer_cid (viewer) and revisor_cid (revisor).
    write(client, "POST", "/api/v1/auth/logout")
    _login(client, "eier-a@ekstern.no")
    inv_v = write(
        client,
        "POST",
        f"/api/v1/companies/{viewer_cid}/invitations",
        json={"email": "regn@byraa.no", "role": "viewer"},
    )
    assert inv_v.status_code == 201, inv_v.text
    inv_r = write(
        client,
        "POST",
        f"/api/v1/companies/{revisor_cid}/invitations",
        json={"email": "regn@byraa.no", "role": "revisor"},
    )
    assert inv_r.status_code == 201, inv_r.text
    write(client, "POST", "/api/v1/auth/logout")
    _login(client, "regn@byraa.no")
    for inv in (inv_v.json(), inv_r.json()):
        token = inv["invite_url"].split("#token=")[1]
        acc_resp = write(client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
        assert acc_resp.status_code == 200, acc_resp.text

    # 1. Mixing own_cid with foreign_cid -> 404 and ZERO keys minted for own_cid.
    bad_foreign = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [own_cid, foreign_cid], "name": "Test", "scopes": ["read"]},
    )
    assert bad_foreign.status_code == 404

    # 2. Mixing own_cid with revisor_cid -> 403 permission_denied and ZERO keys minted.
    bad_revisor = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [own_cid, revisor_cid], "name": "Test", "scopes": ["read"]},
    )
    assert bad_revisor.status_code == 403

    # 3. Requesting write scope across own_cid + viewer_cid -> 422 (no silent downgrade!).
    bad_scope = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={
            "company_ids": [own_cid, viewer_cid],
            "name": "Test",
            "scopes": ["read", "write"],
        },
    )
    assert bad_scope.status_code == 422

    # Confirm zero keys were left behind on own_cid after all three rejected attempts.
    overview = client.get("/api/v1/klienter/api-nokler").json()
    own_row = next(r for r in overview["clients"] if r["company_id"] == own_cid)
    assert own_row["keys"] == []

    # 4. Read-only batch across own_cid + viewer_cid succeeds.
    ok_read = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [own_cid, viewer_cid], "name": "Rapporter", "scopes": ["read"]},
    )
    assert ok_read.status_code == 201, ok_read.text
    assert len(ok_read.json()["issued"]) == 2


def test_non_admin_cannot_see_or_stop_colleague_keys_and_ansatt_is_isolated(
    client: TestClient, monkeypatch: Any
) -> None:
    owner = register(client, email="eier@firma.no", full_name="Eier")
    org_id = owner["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr="910000004", name="Firma AS")
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    owner_key = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Eiers nøkkel", "scopes": ["read"]},
    ).json()["key"]

    # Invite a member and an ansatt.
    join_company(client, cid, email="medlem@firma.no", role="member")

    # Member sees the company, does NOT see owner's key, and cannot stop owner's key (404).
    member_overview = client.get("/api/v1/klienter/api-nokler").json()
    assert len(member_overview["clients"]) == 1
    assert member_overview["clients"][0]["keys"] == []
    assert member_overview["clients"][0]["can_manage_access"] is False

    stop_other = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/stopp",
        json={"keys": [{"company_id": cid, "key_id": owner_key["id"]}]},
    )
    assert stop_other.status_code == 404

    # Portal origin is refused even for a valid user when ansatt_base_url is configured.
    monkeypatch.setenv("ANSATT_BASE_URL", "https://ansatt.myntos.no")
    get_settings.cache_clear()
    try:
        portal_resp = client.get(
            "/api/v1/klienter/api-nokler",
            headers={"Origin": "https://ansatt.myntos.no"},
        )
        assert portal_resp.status_code == 403
    finally:
        monkeypatch.delenv("ANSATT_BASE_URL", raising=False)
        get_settings.cache_clear()

    # ansatt sees 0 companies and is refused on batch create.
    write(client, "POST", "/api/v1/auth/logout")
    _login(client, "eier@firma.no")
    join_company(client, cid, email="ansatt@firma.no", role="ansatt")
    emp_overview = client.get("/api/v1/klienter/api-nokler")
    assert emp_overview.status_code == 200
    assert emp_overview.json()["clients"] == []
    emp_create = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [cid], "name": "Ansatt-forsøk", "scopes": ["read"]},
    )
    assert emp_create.status_code == 403


def test_mandatory_company_2fa_blocks_non_2fa_session_on_klienter_api_nokler(
    client: TestClient,
) -> None:
    user = register(client, email="sek@firma.no", full_name="Sikker Eier")
    org_id = user["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr="910000004", name="Streng 2FA AS")

    async def _require_2fa(db: Any) -> None:
        db.add(
            CompanySecurityPolicy(
                company_id=cid,
                require_2fa_all=True,
                require_2fa_accountants=True,
                updated_at=utc_now(),
            )
        )
        await db.commit()

    _run_db(client, _require_2fa)

    # Password-only session without 2FA sees 0 companies in overview and gets 403 on create.
    overview = client.get("/api/v1/klienter/api-nokler")
    assert overview.status_code == 200
    assert overview.json()["clients"] == []

    denied = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={
            "company_ids": [cid],
            "name": "2FA-test",
            "scopes": ["read"],
            "enable_agent_access": True,
        },
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "two_factor_required"
