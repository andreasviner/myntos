"""Pass-9 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from typing import Any, cast

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import account as account_mod
from myntos.api.v1 import account_profile as account_profile_mod
from myntos.api.v1 import companies as companies_mod
from myntos.api.v1 import companies_register as companies_register_mod
from myntos.api.v1 import members as members_mod
from myntos.api.v1 import organizations as organizations_mod
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import AccountDisabledError
from myntos.domain.identity.models import (
    Organization,
    OrganizationInvitation,
    OrganizationRole,
    User,
    UserGovernmentIdentity,
    UserSession,
)
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot
from myntos.domain.lonn.models import Employee
from myntos.integrations import brreg
from myntos.integrations.altinn.authorized_parties import AuthorizedParty
from tests.conftest import PASSWORD, register, write
from tests.test_cashflow_api import create_company

KARI = "kari-p9@example.no"
OLA = "ola-p9@example.no"
PER = "per-p9@example.no"
LINE = "line-p9@example.no"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _in_app(client: TestClient, fn: Any) -> Any:
    sessions = _sessions(client)
    assert client.portal is not None

    async def runner() -> Any:
        async with sessions() as db:
            res = await fn(db)
            await db.commit()
            return res

    return client.portal.call(runner)


def _register_bearer(client: TestClient, email: str, *, full_name: str) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "password": PASSWORD,
            "issue_bearer_token": True,
        },
    )
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


def test_preferences_patch_rejects_revoked_session_and_erased_tombstone_toctou(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PATCH /account/preferences locks User FOR UPDATE and rejects revoked/tombstoned callers."""
    sess = _register_bearer(client, KARI, full_name="Kari Preferanser")
    uid = int(sess["user"]["id"])
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}
    sess_id = next(
        s["id"] for s in client.get("/api/v1/account/sessions", headers=hdr).json() if s["current"]
    )
    sessions = _sessions(client)
    orig_lock = account_profile_mod.lock_live_user_and_session

    # 1. Session revoked concurrently right before User FOR UPDATE -> 401, no mutation.
    async def revoke_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        if session_id == sess_id:
            async with sessions() as side:
                await side.execute(
                    update(UserSession)
                    .where(UserSession.id == sess_id)
                    .values(revoked_at=utc_now())
                )
                await side.commit()
        return await orig_lock(db, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(account_mod, "_lock_live_user_and_session", revoke_before_lock)
    res_revoked = client.patch(
        "/api/v1/account/preferences",
        json={
            "preferred_language": "en",
            "hide_agent_invite_warning": True,
            "hide_psd2_payment_fee_confirm": True,
            "mottak_direct_account": True,
            "favorite_nav_paths": ["/bank/"],
        },
        headers=hdr,
    )
    assert res_revoked.status_code == 401

    async def verify_unchanged(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        assert user.preferred_language == "nb"
        assert user.hide_agent_invite_warning is False
        assert user.hide_psd2_payment_fee_confirm is False
        assert user.mottak_direct_account is False
        assert user.favorite_nav_paths is None

    _in_app(client, verify_unchanged)

    # 2. Account concurrently tombstoned (GDPR erasure) before User FOR UPDATE -> 403, no overwrite.
    async def revive_session(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == sess_id).values(revoked_at=None)
        )

    _in_app(client, revive_session)

    async def tombstone_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        if user_id == uid:
            async with sessions() as side:
                await side.execute(
                    update(User)
                    .where(User.id == uid)
                    .values(is_active=False, deleted_at=utc_now(), favorite_nav_paths=None)
                )
                await side.commit()
        return await orig_lock(db, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(account_mod, "_lock_live_user_and_session", tombstone_before_lock)
    res_tombstone = client.patch(
        "/api/v1/account/preferences",
        json={"preferred_language": "en", "favorite_nav_paths": ["/mva/"]},
        headers=hdr,
    )
    assert res_tombstone.status_code == 403
    assert res_tombstone.json()["code"] == "account_disabled"
    _in_app(client, verify_unchanged)


def test_link_government_identity_locks_user_and_refuses_inactive_or_tombstoned_account(
    client: TestClient,
) -> None:
    """link_government_identity locks User FOR UPDATE and never writes PII onto erased users."""
    sess = _register_bearer(client, OLA, full_name="Ola Statlig")
    uid = int(sess["user"]["id"])

    async def exercise(db: AsyncSession) -> None:
        locked_user_queries = 0
        sync_sess = db.sync_session

        def track_lock(orm_state: Any) -> None:
            nonlocal locked_user_queries
            stmt = orm_state.statement
            if getattr(stmt, "_for_update_arg", None) is not None and "app_user" in str(stmt):
                locked_user_queries += 1

        sa.event.listen(sync_sess, "do_orm_execute", track_lock)
        try:
            gov = await identity_service.link_government_identity(
                db, user_id=uid, full_name="Ola Folkeregisteret", acr="idporten-loa-high"
            )
            assert gov.full_name == "Ola Folkeregisteret"
            assert locked_user_queries >= 1

            # Deactivated user is refused and existing row is not modified.
            await db.execute(update(User).where(User.id == uid).values(is_active=False))
            with pytest.raises(AccountDisabledError):
                await identity_service.link_government_identity(
                    db, user_id=uid, full_name="Ny Deaktivert", acr="idporten-loa-high"
                )
            existing = await db.scalar(
                select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid)
            )
            assert existing is not None and existing.full_name == "Ola Folkeregisteret"

            # Erased GDPR tombstone (with government identity deleted) must never get PII back.
            await db.execute(
                delete(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid)
            )
            await db.execute(
                update(User).where(User.id == uid).values(is_active=False, deleted_at=utc_now())
            )
            with pytest.raises(AccountDisabledError):
                await identity_service.link_government_identity(
                    db, user_id=uid, full_name="Gjenoppstaatt PII", acr="idporten-loa-high"
                )
            assert (
                await db.scalar(
                    select(UserGovernmentIdentity.id).where(UserGovernmentIdentity.user_id == uid)
                )
                is None
            )
        finally:
            sa.event.remove(sync_sess, "do_orm_execute", track_lock)

    _in_app(client, exercise)


def test_accept_invitation_employee_linking_uses_for_update_and_never_overwrites_concurrent_link(
    client: TestClient,
) -> None:
    """accept_invitation locks CompanyMembership -> Employee FOR UPDATE and never steals links."""
    owner_sess = register(client, KARI, full_name="Kari Eier")
    owner_uid = int(owner_sess["user"]["id"])
    company = create_company(client, owner_sess["memberships"][0]["organization_id"])
    cid = int(company["id"])

    write(client, "POST", "/api/v1/auth/logout")
    other_sess = register(client, OLA, full_name="Ola Allerede Koblet")
    ola_uid = int(other_sess["user"]["id"])

    write(client, "POST", "/api/v1/auth/logout")
    invitee_sess = register(client, PER, full_name="Per Invitert")
    per_uid = int(invitee_sess["user"]["id"])

    write(client, "POST", "/api/v1/auth/logout")
    second_sess = register(client, LINE, full_name="Line Auto")
    line_uid = int(second_sess["user"]["id"])

    sessions = _sessions(client)

    async def seed_and_test(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.EMPLOYEE
        )
        emp1 = Employee(
            company_id=cid,
            full_name="Ansatt Profil 1",
            email=PER,
            fnr_encrypted=b"enc-p9-1",
            fnr_hmac="1" * 64,
            fnr_masked="010190*****",
            user_id=None,
        )
        emp2 = Employee(
            company_id=cid,
            full_name="Ansatt Profil 2",
            email=LINE,
            fnr_encrypted=b"enc-p9-2",
            fnr_hmac="2" * 64,
            fnr_masked="020290*****",
            user_id=None,
        )
        db.add_all([emp1, emp2])
        await db.flush()

        _inv1, tok1 = await identity_service.invite_member(
            db,
            company=comp,
            actor=owner_mem,
            email=PER,
            role=OrganizationRole.EMPLOYEE,
            employee_id=emp1.id,
        )
        _inv2, tok2 = await identity_service.invite_member(
            db,
            company=comp,
            actor=owner_mem,
            email=LINE,
            role=OrganizationRole.EMPLOYEE,
        )
        await db.commit()

        # Case 1: Concurrent admin links emp1 to Ola before Per accepts.
        # Per's acceptance must lock Employee FOR UPDATE, see emp1 already linked,
        # and NEVER overwrite Ola's employee link.
        async with sessions() as side:
            await side.execute(
                update(Employee).where(Employee.id == emp1.id).values(user_id=ola_uid)
            )
            await side.commit()

        for_update_tables: list[str] = []
        sync_sess = db.sync_session

        def track_locks(orm_state: Any) -> None:
            stmt = orm_state.statement
            if getattr(stmt, "_for_update_arg", None) is not None:
                sql = str(stmt)
                for tbl in ("app_user", "company_membership", "employee"):
                    if f"FROM {tbl}" in sql or f'FROM "{tbl}"' in sql:
                        for_update_tables.append(tbl)

        sa.event.listen(sync_sess, "do_orm_execute", track_locks)
        try:
            per_user = await db.get(User, per_uid)
            assert per_user is not None
            per_mem = await identity_service.accept_invitation(db, token=tok1, user=per_user)
            assert per_mem.role is OrganizationRole.EMPLOYEE
            assert "company_membership" in for_update_tables
            assert "employee" in for_update_tables
            assert for_update_tables.index("company_membership") < for_update_tables.index(
                "employee"
            )

            refreshed_emp1 = await db.scalar(
                select(Employee)
                .where(Employee.id == emp1.id)
                .execution_options(populate_existing=True)
            )
            assert refreshed_emp1 is not None and refreshed_emp1.user_id == ola_uid

            # Case 2: Unlinked emp2 auto-links cleanly to Line by email with FOR UPDATE.
            for_update_tables.clear()
            line_user = await db.get(User, line_uid)
            assert line_user is not None
            line_mem = await identity_service.accept_invitation(db, token=tok2, user=line_user)
            assert line_mem.role is OrganizationRole.EMPLOYEE
            assert "company_membership" in for_update_tables
            assert "employee" in for_update_tables
            refreshed_emp2 = await db.scalar(
                select(Employee)
                .where(Employee.id == emp2.id)
                .execution_options(populate_existing=True)
            )
            assert refreshed_emp2 is not None and refreshed_emp2.user_id == line_uid
        finally:
            sa.event.remove(sync_sess, "do_orm_execute", track_locks)

    _in_app(client, seed_and_test)


def test_deactivated_actor_and_revoked_session_rejected_on_member_and_invitation_mutations(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deactivated actors and concurrently revoked sessions cannot mutate members/invitations."""
    owner_sess = _register_bearer(client, KARI, full_name="Kari Eier")
    owner_uid = int(owner_sess["user"]["id"])
    owner_hdr = {"Authorization": f"Bearer {owner_sess['session_token']}"}
    owner_sess_id = next(
        s["id"]
        for s in client.get("/api/v1/account/sessions", headers=owner_hdr).json()
        if s["current"]
    )
    company = create_company(
        client,
        owner_sess["memberships"][0]["organization_id"],
        orgnr="984851006",
    )
    cid = int(company["id"])

    member_sess = _register_bearer(client, OLA, full_name="Ola Medlem")
    ola_uid = int(member_sess["user"]["id"])

    async def seed_member_and_invite(db: AsyncSession) -> int:
        comp = await db.get(Company, cid)
        assert comp is not None
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.MEMBER
        )
        inv, _ = await identity_service.invite_member(
            db, company=comp, actor=owner_mem, email=PER, role=OrganizationRole.VIEWER
        )
        return inv.id

    inv_id = _in_app(client, seed_member_and_invite)

    # 1. Domain layer: deactivated actor cannot invite, resend, revoke, change role, or remove.
    async def check_deactivated_actor(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        ola_mem = await identity_service.get_company_membership(db, company_id=cid, user_id=ola_uid)
        await db.execute(update(User).where(User.id == owner_uid).values(is_active=False))
        await db.flush()

        with pytest.raises(AccountDisabledError):
            await identity_service.invite_member(
                db, company=comp, actor=owner_mem, email=LINE, role=OrganizationRole.VIEWER
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.resend_invitation(
                db, company_id=cid, invitation_id=inv_id, actor=owner_mem
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.revoke_invitation(
                db, company_id=cid, invitation_id=inv_id, actor=owner_mem
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.change_member_role(
                db, actor=owner_mem, target=ola_mem, role=OrganizationRole.ADMIN
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.remove_member(db, actor=owner_mem, target=ola_mem)

        # Reactivate owner for HTTP revoked-session TOCTOU checks below.
        await db.execute(update(User).where(User.id == owner_uid).values(is_active=True))

    _in_app(client, check_deactivated_actor)

    # 2. HTTP layer: session revoked mid-flight is rejected with 401 across all 5 write routes.
    sessions = _sessions(client)
    orig_lock = account_profile_mod.lock_live_user_and_session

    async def revoke_owner_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        if session_id == owner_sess_id:
            async with sessions() as side:
                await side.execute(
                    update(UserSession)
                    .where(UserSession.id == owner_sess_id)
                    .values(revoked_at=utc_now())
                )
                await side.commit()
        return await orig_lock(db, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(members_mod, "lock_live_user_and_session", revoke_owner_before_lock)

    async def revive_owner_session(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == owner_sess_id).values(revoked_at=None)
        )

    cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", f"/api/v1/companies/{cid}/invitations", {"email": LINE, "role": "viewer"}),
        ("POST", f"/api/v1/companies/{cid}/invitations/{inv_id}/send-again", None),
        ("DELETE", f"/api/v1/companies/{cid}/invitations/{inv_id}", None),
        ("PATCH", f"/api/v1/companies/{cid}/members/{ola_uid}", {"role": "admin"}),
        ("DELETE", f"/api/v1/companies/{cid}/members/{ola_uid}", None),
    ]
    for method, path, body in cases:
        _in_app(client, revive_owner_session)
        resp = client.request(method, path, json=body, headers=owner_hdr)
        assert resp.status_code == 401, f"{method} {path}: expected 401, got {resp.status_code}"

    # Verify Ola is still MEMBER, PER invitation still exists, and LINE was never invited.
    async def verify_intact(db: AsyncSession) -> None:
        ola_mem = await identity_service.get_company_membership(db, company_id=cid, user_id=ola_uid)
        assert ola_mem.role is OrganizationRole.MEMBER
        assert (
            await db.scalar(
                select(OrganizationInvitation.id).where(OrganizationInvitation.id == inv_id)
            )
            == inv_id
        )
        assert (
            await db.scalar(
                select(OrganizationInvitation.id).where(
                    OrganizationInvitation.company_id == cid,
                    OrganizationInvitation.email == LINE,
                )
            )
            is None
        )

    _in_app(client, verify_intact)


def test_organizations_create_and_update_reject_revoked_session_and_deleted_org_toctou(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST/PATCH /organizations reject revoked sessions and deleted-org races cleanly."""
    sess = _register_bearer(client, KARI, full_name="Kari Org")
    org_id = int(sess["memberships"][0]["organization_id"])
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}
    sess_id = next(
        s["id"] for s in client.get("/api/v1/account/sessions", headers=hdr).json() if s["current"]
    )
    sessions = _sessions(client)
    orig_lock = account_profile_mod.lock_live_user_and_session

    # 1. Concurrently revoked session -> 401 on POST and PATCH /organizations.
    async def revoke_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        if session_id == sess_id:
            async with sessions() as side:
                await side.execute(
                    update(UserSession)
                    .where(UserSession.id == sess_id)
                    .values(revoked_at=utc_now())
                )
                await side.commit()
        return await orig_lock(db, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(organizations_mod, "lock_live_user_and_session", revoke_before_lock)
    assert (
        client.post(
            "/api/v1/organizations", json={"name": "Kapret Org AS"}, headers=hdr
        ).status_code
        == 401
    )

    async def revive(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == sess_id).values(revoked_at=None)
        )

    _in_app(client, revive)
    assert (
        client.patch(
            f"/api/v1/organizations/{org_id}", json={"name": "Kapret Navn"}, headers=hdr
        ).status_code
        == 401
    )

    # 2. Organization deleted mid-flight before FOR UPDATE -> clean 404 not_a_member (never 500).
    _in_app(client, revive)

    async def delete_org_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        res = await orig_lock(db, user_id=user_id, session_id=session_id)
        async with sessions() as side:
            await side.execute(delete(Organization).where(Organization.id == org_id))
            await side.commit()
        return res

    monkeypatch.setattr(organizations_mod, "lock_live_user_and_session", delete_org_before_lock)
    res_gone = client.patch(
        f"/api/v1/organizations/{org_id}", json={"name": "Slettet Org"}, headers=hdr
    )
    assert res_gone.status_code == 404
    assert res_gone.json()["code"] == "not_a_member"


def test_post_io_company_refresh_and_verify_reject_session_revoked_mid_flight(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /companies/{id}/hent and /bekreft abort 401 if the human session is revoked mid-I/O."""
    sess = _register_bearer(client, KARI, full_name="Kari Ekstern")
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}
    sess_id = next(
        s["id"] for s in client.get("/api/v1/account/sessions", headers=hdr).json() if s["current"]
    )
    company = create_company(
        client,
        sess["memberships"][0]["organization_id"],
        orgnr="984851006",
        name="Ekstern IO AS",
    )
    cid = int(company["id"])
    sessions = _sessions(client)

    # 1. Revoke session while Brreg lookup_unit is in flight -> 401, no snapshot/profile write.
    async def revoke_during_brreg(orgnr: str) -> brreg.RegisteredUnit:
        async with sessions() as side:
            await side.execute(
                update(UserSession).where(UserSession.id == sess_id).values(revoked_at=utc_now())
            )
            await side.commit()
        return brreg._unit_from(
            {
                "organisasjonsnummer": orgnr,
                "navn": "EQUINOR ASA",
                "organisasjonsform": {"kode": "ASA", "beskrivelse": "Allmennaksjeselskap"},
                "registrertIMvaregisteret": True,
            }
        )

    async def empty_roles(*_args: Any, **_kwargs: Any) -> list[brreg.Role]:
        return []

    monkeypatch.setattr(brreg, "lookup_unit", revoke_during_brreg)
    monkeypatch.setattr(brreg, "fetch_roles", empty_roles)

    refresh_res = client.post(f"/api/v1/companies/{cid}/hent", headers=hdr)
    assert refresh_res.status_code == 401

    async def verify_no_refresh_written(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        assert comp.register_synced_at is None
        snap = await db.scalar(
            select(CompanyRegisterSnapshot.id).where(CompanyRegisterSnapshot.company_id == cid)
        )
        assert snap is None

    _in_app(client, verify_no_refresh_written)

    # 2. Revoke session while Altinn authorized_parties_for is in flight -> 401, stays unverified.
    async def revive(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == sess_id).values(revoked_at=None)
        )

    _in_app(client, revive)

    async def revoke_during_altinn(_db: AsyncSession, _user: User) -> list[AuthorizedParty]:
        async with sessions() as side:
            await side.execute(
                update(UserSession).where(UserSession.id == sess_id).values(revoked_at=utc_now())
            )
            await side.commit()
        return [
            AuthorizedParty(
                party_id=4242,
                name="Ekstern IO AS",
                orgnr="984851006",
                person_id=None,
                party_uuid="00000000-0000-0000-0000-000000000001",
                type="Organization",
                unit_type="AS",
                is_deleted=False,
                only_hierarchy_element_with_no_access=False,
            )
        ]

    monkeypatch.setattr(companies_mod, "authorized_parties_for", revoke_during_altinn)
    verify_res = client.post(f"/api/v1/companies/{cid}/bekreft", headers=hdr)
    assert verify_res.status_code == 401

    async def verify_still_unverified(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        assert comp.verified_at is None
        assert comp.altinn_party_id is None

    _in_app(client, verify_still_unverified)

    # Silence unused import check while confirming helper symbol exists.
    assert callable(companies_register_mod.lock_company_for_manager)
