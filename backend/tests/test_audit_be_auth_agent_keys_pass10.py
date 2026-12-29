"""Pass-10 security & concurrency regression tests for ``be-auth-agent-keys``.

Covers:
1. ``deps_key_admission.resolve_effective_key_scope`` inspecting ``post_when_body``
   regardless of ``Content-Type`` (closing ``Content-Type: text/plain`` bypass) and
   failing closed on conflicting/malformed ``Content-Length`` headers (alongside
   ``_dynamic_mottak_mail_label``).
2. Mandatory company 2FA re-verification with fresh ``CompanySecurityPolicy`` &
   ``CompanyMembership`` rows under ``User -> Company FOR UPDATE`` across
   ``agent_keys.issue_key``, ``integration_keys.issue_integration_key``,
   ``oauth.authorize_oauth``, and ``oauth.exchange_oauth_code`` (closing TOCTOU
   races with passkey/TOTP revocation, 2FA policy tightening, and role promotion).
3. Mandatory company 2FA enforcement in ``admit_key`` and ``admit_integration_key``
   for non-company key-accessible routes (``/cashflow/types``, ``/faktura/katalog``,
   etc.), including refusal counting via ``refuse_key``.
4. ``PUT /companies/{id}/agent-access`` refusing closed companies and demoted
   callers under ``Company FOR UPDATE`` and purging idempotency records for stopped
   keys, plus ``PUT /companies/{id}/agent-keys/{id}/(psd2|mottak-epost)``
   re-verifying live role & open company under ``AgentKey FOR UPDATE``.
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.deps import CompanyContext
from myntos.api.deps_key_admission import (
    _dynamic_mottak_mail_label,
    resolve_effective_key_scope,
)
from myntos.api.key_scopes import key_write
from myntos.api.v1 import agent as agent_router
from myntos.auth import agent_keys, integration_keys, oauth_mcp
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import (
    PermissionDeniedError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    IdempotencyRecord,
    IntegrationPurpose,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from tests.conftest import (
    invite_to_company,
    register,
    verify_latest_email,
    write,
)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _join_as_separate_client(
    owner_client: TestClient,
    cid: int,
    *,
    email: str,
    role: str,
) -> TestClient:
    token = invite_to_company(owner_client, cid, email=email, role=role)
    other = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    register(other, email, full_name=f"Pass10 {role}")
    verify_latest_email(other, email=email)
    accepted = write(other, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return other


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    vat_registered: bool = True,
) -> int:
    session = register(client, email, full_name="Audit Pass10")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": f"Audit10 {email}",
            "vat_registered": vat_registered,
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _enable_agent_access(client: TestClient, cid: int) -> None:
    res = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert res.status_code == 200, res.text


def _make_session_factory(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _issue_agent_access_token(
    client: TestClient,
    cid: int,
    *,
    scopes: list[str],
    approval_scopes: list[str] | None = None,
    name: str = "Pass10 Key",
) -> tuple[str, int]:
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={
            "name": name,
            "scopes": scopes,
            "approval_scopes": approval_scopes or [],
        },
    )
    assert created.status_code == 201, created.text
    ck = created.json()["connection_key"]
    key_id = int(created.json()["key"]["id"])
    exch = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": ck},
    )
    assert exch.status_code == 200, exch.text
    return str(exch.json()["access_token"]), key_id


def _fake_request(
    *,
    method: str = "POST",
    path: str = "/api/v1/companies/1/mva/termin/annet-program",
    route_path: str = "/api/v1/companies/{company_id}/mva/termin/annet-program",
    headers: list[tuple[bytes, bytes]] | None = None,
    body: bytes = b"",
) -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": headers or [],
        "route": SimpleNamespace(path=route_path),
    }

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, _receive)


# --- 1. post_when_body Content-Type & Content-Length hardening -------------------


def test_post_when_body_escalates_regardless_of_content_type(
    client: TestClient,
) -> None:
    """``post_when_body`` escalates to ``post`` regardless of ``Content-Type`` header."""
    cid = _setup_company(client, email="p10-ct@example.no", vat_registered=True)
    _enable_agent_access(client, cid)

    ask_token, _ = _issue_agent_access_token(
        client,
        cid,
        scopes=["read", "write"],
        approval_scopes=["post"],
        name="AskPost Key",
    )
    raw_payload = json.dumps(
        {
            "aar": 2025,
            "termin": 1,
            "filed_on": "2025-04-10",
            "book_settlement": True,
        }
    ).encode("utf-8")

    # Standard JSON with ask-first post holds on /godkjenning/ with scope="post".
    held = client.post(
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        headers={
            **_bearer(ask_token),
            "Content-Type": "application/json",
        },
        content=raw_payload,
    )
    assert held.status_code == 202, held.text
    held_body = held.json()
    assert held_body["code"] == "approval_pending"
    approval_id = int(held_body["approval_id"])
    detail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["scope"] == "post"

    # Non-JSON Content-Type (e.g. text/plain) or omitted Content-Type on a write-only
    # key MUST still escalate to POST inside admit_key (refusing 403 missing_scope and
    # incrementing refusal counters rather than bypassing into the route handler).
    write_only_token, write_key_id = _issue_agent_access_token(
        client,
        cid,
        scopes=["read", "write"],
        approval_scopes=[],
        name="WriteOnly Key",
    )
    agent_keys.forget_counts()
    for extra_headers in (
        {"Content-Type": "text/plain"},
        {"Content-Type": "application/merge-patch+json"},
        {},
    ):
        refused = client.post(
            f"/api/v1/companies/{cid}/mva/termin/annet-program",
            headers={**_bearer(write_only_token), **extra_headers},
            content=raw_payload,
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "missing_scope"
    from myntos.auth import agent_key_limits

    assert len(agent_key_limits._refusals.get(write_key_id, ())) == 3


@pytest.mark.asyncio
async def test_conflicting_content_length_fails_closed_for_scope_and_mottak_gate() -> None:
    """Conflicting duplicate Content-Length headers fail closed to POST / Mottatt hold."""
    route = SimpleNamespace(
        openapi_extra=key_write(
            "merke termin",
            post_when_body="book_settlement",
            post_label="bokføre mva-oppgjør",
        )
    )
    req_scope = _fake_request(
        headers=[
            (b"content-type", b"text/plain"),
            (b"content-length", b"2"),
            (b"content-length", b"99999999"),
        ],
        body=b"{}",
    )
    needed, label = await resolve_effective_key_scope(req_scope, route)
    assert needed is AgentKeyScope.POST
    assert label == "bokføre mva-oppgjør"

    req_mottak = _fake_request(
        path="/api/v1/companies/1/peppol/innkommende/7/bokfor",
        route_path="/api/v1/companies/{company_id}/peppol/innkommende/{incoming_id}/bokfor",
        headers=[
            (b"content-length", b"2"),
            (b"content-length", b"99999999"),
        ],
        body=b"{}",
    )
    mottak_label = await _dynamic_mottak_mail_label(req_mottak)
    assert mottak_label is not None


# --- 2. Mandatory 2FA TOCTOU & stale identity-map protection on key issuance -----


@pytest.mark.asyncio
async def test_issue_key_and_integration_key_recheck_fresh_2fa_under_lock(
    client: TestClient,
    database_url: str,
) -> None:
    """``issue_key`` & ``issue_integration_key`` block issuance on concurrent 2FA tightening."""
    cid = _setup_company(client, email="p10-2fa-issue@example.no")
    _enable_agent_access(client, cid)

    engine, sessions = _make_session_factory(database_url)
    try:
        # Start with a non-requiring CompanySecurityPolicy row so it can be cached
        # in the primary session's identity map BEFORE locking User -> Company.
        async with sessions() as setup_db:
            setup_db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=False,
                    require_2fa_accountants=False,
                    updated_at=utc_now(),
                )
            )
            await setup_db.commit()

        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "p10-2fa-issue@example.no"))
            company = await db.get(Company, cid)
            assert user is not None and company is not None
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == user.id,
                )
            )
            user_session = await db.scalar(
                select(UserSession).where(UserSession.user_id == user.id)
            )
            cached_policy = await db.scalar(
                select(CompanySecurityPolicy).where(CompanySecurityPolicy.company_id == cid)
            )
            assert membership is not None and user_session is not None and cached_policy is not None
            assert cached_policy.require_2fa_all is False

            # Simulate concurrent admin enabling require_2fa_all=True in another transaction.
            async with sessions() as other_db:
                await other_db.execute(
                    update(CompanySecurityPolicy)
                    .where(CompanySecurityPolicy.company_id == cid)
                    .values(require_2fa_all=True)
                )
                await other_db.commit()

            with pytest.raises(TwoFactorRequiredError):
                await agent_keys.issue_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Stale 2FA Agent Key",
                    scopes=frozenset({AgentKeyScope.READ}),
                    lock_user=True,
                    session=user_session,
                )

            with pytest.raises(TwoFactorRequiredError):
                await integration_keys.issue_integration_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Stale 2FA Integration Key",
                    addresses=("127.0.0.1/32",),
                    purpose=IntegrationPurpose.FAKTURA,
                    session=user_session,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_oauth_authorize_and_exchange_refresh_stale_membership_for_2fa(
    client: TestClient,
    database_url: str,
) -> None:
    """Concurrent promotion to ``admin`` on a ``require_2fa_accountants`` company blocks OAuth."""
    cid = _setup_company(client, email="p10-oauth-owner@example.no")
    _enable_agent_access(client, cid)

    # Create a MEMBER who is initially exempt from require_2fa_accountants=True.
    _join_as_separate_client(client, cid, email="p10-oauth-member@example.no", role="member")

    # Register an OAuth client (as owner; any user can authorize a public client).
    reg = write(
        client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "Pass10 OAuth", "redirect_uris": ["http://localhost:9999/cb"]},
    )
    assert reg.status_code == 201, reg.text
    client_id = str(reg.json()["client_id"])

    verifier = "a" * 64
    challenge = oauth_mcp.compute_pkce_s256_challenge(verifier)

    engine, sessions = _make_session_factory(database_url)
    try:
        # Enable require_2fa_accountants=True (ADMIN/OWNER/REGNSKAPSFORER/REVISOR require 2FA).
        async with sessions() as setup_db:
            setup_db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=False,
                    require_2fa_accountants=True,
                    updated_at=utc_now(),
                )
            )
            await setup_db.commit()

        # 1) Mint a code while still MEMBER (allowed), then test exchange with stale identity map.
        async with sessions() as auth_db:
            member_user = await auth_db.scalar(
                select(User).where(User.email == "p10-oauth-member@example.no")
            )
            assert member_user is not None
            member_sess = await auth_db.scalar(
                select(UserSession).where(UserSession.user_id == member_user.id)
            )
            assert member_sess is not None
            issued_code = await oauth_mcp.authorize_oauth(
                auth_db,
                member_user,
                client_id=client_id,
                company_id=cid,
                redirect_uri="http://localhost:9999/cb",
                scopes=["read"],
                code_challenge=challenge,
                session=member_sess,
            )
            await auth_db.commit()

        # 2) Pre-load MEMBER membership into identity map, promote to ADMIN in a concurrent tx,
        #    and verify BOTH authorize_oauth and exchange_oauth_code raise TwoFactorRequiredError.
        async with sessions() as race_db:
            member_user = await race_db.scalar(
                select(User).where(User.email == "p10-oauth-member@example.no")
            )
            assert member_user is not None
            stale_membership = await race_db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == member_user.id,
                )
            )
            assert stale_membership is not None
            assert stale_membership.role is OrganizationRole.MEMBER

            async with sessions() as promote_db:
                await promote_db.execute(
                    update(CompanyMembership)
                    .where(
                        CompanyMembership.company_id == cid,
                        CompanyMembership.user_id == member_user.id,
                    )
                    .values(role=OrganizationRole.ADMIN)
                )
                await promote_db.commit()

            with pytest.raises(TwoFactorRequiredError):
                await oauth_mcp.authorize_oauth(
                    race_db,
                    member_user,
                    client_id=client_id,
                    company_id=cid,
                    redirect_uri="http://localhost:9999/cb",
                    scopes=["read"],
                    code_challenge=challenge,
                )

            with pytest.raises(TwoFactorRequiredError):
                await oauth_mcp.exchange_oauth_code(
                    race_db,
                    client_id=client_id,
                    code=issued_code.code,
                    redirect_uri="http://localhost:9999/cb",
                    code_verifier=verifier,
                )
    finally:
        await engine.dispose()


# --- 3. Mandatory company 2FA on non-company key-accessible routes ---------------


def test_non_company_key_routes_enforce_mandatory_company_2fa(
    client: TestClient,
) -> None:
    """Agent and integration keys must obey mandatory 2FA on routes without ``{company_id}``."""
    cid = _setup_company(client, email="p10-nonco-2fa@example.no")
    _enable_agent_access(client, cid)

    agent_token, agent_key_id = _issue_agent_access_token(
        client, cid, scopes=["read"], name="NonCo Agent"
    )
    ik_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "NonCo IK", "allowed_ips": ["127.0.0.1"], "purpose": "faktura"},
    )
    assert ik_res.status_code == 201, ik_res.text
    ik_secret = str(ik_res.json()["secret"])
    ik_id = int(ik_res.json()["key"]["id"])

    ik_client = TestClient(client.app, base_url=str(client.base_url), client=("127.0.0.1", 50000))
    ik_headers = {"Authorization": f"Bearer {ik_secret}"}

    # Baseline: both work before 2FA is mandated.
    assert client.get("/api/v1/cashflow/types", headers=_bearer(agent_token)).status_code == 200
    assert client.get("/api/v1/faktura/katalog", headers=_bearer(agent_token)).status_code == 200
    assert ik_client.get("/api/v1/faktura/katalog", headers=ik_headers).status_code == 200

    # Enable mandatory 2FA on the company (caller has no TOTP/passkey/BankID).
    policy = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/sikkerhet/2fa-policy",
        json={"require_2fa_all": True, "require_2fa_accountants": True},
    )
    assert policy.status_code == 200, policy.text

    agent_keys.forget_counts()
    r_types = client.get("/api/v1/cashflow/types", headers=_bearer(agent_token))
    assert r_types.status_code == 403, r_types.text
    assert r_types.json()["code"] == "two_factor_required"

    r_kat = client.get("/api/v1/faktura/katalog", headers=_bearer(agent_token))
    assert r_kat.status_code == 403, r_kat.text
    assert r_kat.json()["code"] == "two_factor_required"

    r_ik = ik_client.get("/api/v1/faktura/katalog", headers=ik_headers)
    assert r_ik.status_code == 403, r_ik.text
    assert r_ik.json()["code"] == "two_factor_required"

    from myntos.auth import agent_key_limits

    assert len(agent_key_limits._refusals.get(agent_key_id, ())) == 2
    assert len(agent_key_limits._refusals.get(ik_id, ())) == 1


# --- 4. TOCTOU hardening on agent-access and read-gate endpoints -----------------


@pytest.mark.asyncio
async def test_set_agent_access_rejects_closed_company_and_demoted_caller_and_purges_idempotency(
    client: TestClient,
    database_url: str,
) -> None:
    """``set_agent_access`` refuses closed companies / demoted callers & purges key cache."""
    cid = _setup_company(client, email="p10-access-owner@example.no")
    _enable_agent_access(client, cid)
    _, key_id = _issue_agent_access_token(client, cid, scopes=["read"], name="Purge Me")

    _join_as_separate_client(client, cid, email="p10-access-admin@example.no", role="admin")

    engine, sessions = _make_session_factory(database_url)
    try:
        # 1) Seed an IdempotencyRecord for the agent key, then turn agent access off -> purged.
        async with sessions() as db:
            db.add(
                IdempotencyRecord(
                    actor_key=f"key:{key_id}",
                    company_scope=cid,
                    method="POST",
                    path=f"/api/v1/companies/{cid}/parties",
                    idempotency_key="p10-access-off-idem",
                    request_hash="b" * 64,
                    state="completed",
                    status_code=201,
                    response_body=b"{}",
                    created_at=utc_now(),
                    expires_at=utc_now() + timedelta(hours=1),
                )
            )
            await db.commit()

        off_res = write(
            client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": False}
        )
        assert off_res.status_code == 200, off_res.text

        async with sessions() as db:
            leftover = await db.scalar(
                select(IdempotencyRecord.id).where(IdempotencyRecord.actor_key == f"key:{key_id}")
            )
            assert leftover is None

        # 2) Concurrent demotion from ADMIN -> MEMBER before set_agent_access locks Company.
        async with sessions() as db:
            company = await db.get(Company, cid)
            admin_user = await db.scalar(
                select(User).where(User.email == "p10-access-admin@example.no")
            )
            assert company is not None and admin_user is not None
            stale_admin_mem = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == admin_user.id,
                )
            )
            assert stale_admin_mem is not None
            stale_ctx = CompanyContext(company=company, membership=stale_admin_mem)

            async with sessions() as other_db:
                await other_db.execute(
                    update(CompanyMembership)
                    .where(
                        CompanyMembership.company_id == cid,
                        CompanyMembership.user_id == admin_user.id,
                    )
                    .values(role=OrganizationRole.MEMBER)
                )
                await other_db.commit()

            with pytest.raises(PermissionDeniedError):
                await agent_router.set_agent_access(
                    agent_router.AgentAccessRequest(enabled=True), stale_ctx, db
                )

        # 3) Concurrent company closure before set_agent_access locks Company -> 404, stays off.
        async with sessions() as db:
            company = await db.get(Company, cid)
            owner_user = await db.scalar(
                select(User).where(User.email == "p10-access-owner@example.no")
            )
            assert company is not None and owner_user is not None
            owner_mem = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == owner_user.id,
                )
            )
            assert owner_mem is not None
            owner_ctx = CompanyContext(company=company, membership=owner_mem)

            async with sessions() as other_db:
                await other_db.execute(
                    update(Company)
                    .where(Company.id == cid)
                    .values(closed_at=utc_now(), agent_access_enabled=False)
                )
                await other_db.commit()

            with pytest.raises(CompanyNotFoundError):
                await agent_router.set_agent_access(
                    agent_router.AgentAccessRequest(enabled=True), owner_ctx, db
                )

        async with sessions() as check_db:
            closed_co = await check_db.get(Company, cid)
            assert closed_co is not None
            assert closed_co.closed_at is not None
            assert closed_co.agent_access_enabled is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_read_gate_endpoints_recheck_live_role_under_agent_key_lock(
    client: TestClient,
    database_url: str,
) -> None:
    """Concurrent demotion to ``revisor`` or ``ansatt`` blocks enabling PSD2/Mottatt gates."""
    cid = _setup_company(client, email="p10-gate-owner@example.no")
    _enable_agent_access(client, cid)

    member_client = _join_as_separate_client(
        client, cid, email="p10-gate-member@example.no", role="member"
    )
    _, key_id = _issue_agent_access_token(
        member_client, cid, scopes=["read"], name="Member Gate Key"
    )

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            member_user = await db.scalar(
                select(User).where(User.email == "p10-gate-member@example.no")
            )
            assert company is not None and member_user is not None
            stale_mem = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == member_user.id,
                )
            )
            assert stale_mem is not None
            stale_ctx = CompanyContext(company=company, membership=stale_mem)

            # Demote member -> revisor in a concurrent transaction (members.py does not
            # stop agent keys on role change, only integration keys).
            async with sessions() as other_db:
                await other_db.execute(
                    update(CompanyMembership)
                    .where(
                        CompanyMembership.company_id == cid,
                        CompanyMembership.user_id == member_user.id,
                    )
                    .values(role=OrganizationRole.REVISOR)
                )
                await other_db.commit()

            fake_req = _fake_request(
                method="PUT",
                path=f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
                route_path="/api/v1/companies/{company_id}/agent-keys/{key_id}/psd2",
            )
            with pytest.raises(PermissionDeniedError):
                await agent_router.set_agent_key_psd2_access(
                    key_id,
                    agent_router.AgentKeyPsd2Request(allowed=True),
                    fake_req,
                    stale_ctx,
                    member_user,
                    db,
                )

            with pytest.raises(PermissionDeniedError):
                await agent_router.set_agent_key_mottak_mail_access(
                    key_id,
                    agent_router.AgentKeyMottakMailRequest(allowed=True),
                    fake_req,
                    stale_ctx,
                    member_user,
                    db,
                )

        async with sessions() as verify_db:
            key_row = await verify_db.get(AgentKey, key_id)
            assert key_row is not None
            assert key_row.psd2_read_allowed is False
            assert key_row.mottak_mail_read_allowed is False
    finally:
        await engine.dispose()
