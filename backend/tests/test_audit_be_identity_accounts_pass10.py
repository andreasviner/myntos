"""Pass-10 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from typing import Any, cast

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import account_profile as account_profile_mod
from myntos.api.v1 import companies as companies_mod
from myntos.api.v1 import companies_bank as companies_bank_mod
from myntos.api.v1 import companies_register as companies_register_mod
from myntos.api.v1 import organizations as organizations_mod
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oidc import OidcProfile
from myntos.core.clock import utc_now
from myntos.domain.data_sharing.models import DataSharingChoice, DataSharingLevel
from myntos.domain.identity import biometric_service
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    BiometricDeviceNotFoundError,
    InvalidInvitationError,
    InvitationNotFoundError,
    NotAMemberError,
    UnverifiedProviderEmailError,
)
from myntos.domain.identity.models import (
    BiometricDevice,
    BiometricPlatform,
    CompanyMembership,
    IdentityProvider,
    Organization,
    OrganizationMembership,
    OrganizationRole,
    UserIdentity,
    UserSession,
)
from myntos.domain.identity.service import providers as providers_mod
from myntos.domain.ledger.models import Company, CompanyBankAccount, CompanyRegisterSnapshot
from myntos.integrations import brreg
from tests.conftest import PASSWORD, register, write
from tests.test_biometric_auth import _generate_p256_pair
from tests.test_cashflow_api import create_company

KARI = "kari-p10@example.no"
OLA = "ola-p10@example.no"
BIG_INT64_ID = 999_999_999_999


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


def test_company_create_rejects_revoked_session_demoted_member_and_deleted_org_toctou(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /companies locks User -> Organization and rejects mid-flight revocation/demotion."""
    sess = _register_bearer(client, KARI, full_name="Kari Oppretter")
    uid = int(sess["user"]["id"])
    org_id = int(sess["memberships"][0]["organization_id"])
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}
    sess_id = next(
        s["id"] for s in client.get("/api/v1/account/sessions", headers=hdr).json() if s["current"]
    )
    sessions = _sessions(client)
    orig_lock = account_profile_mod.lock_live_user_and_session

    payload = {
        "organization_id": org_id,
        "name": "TOCTOU Privat",
        "address_line": "Storgata 1",
        "is_private": True,
    }

    # 1. Concurrently revoked session before lock -> 401, zero companies created.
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
    res_revoked = client.post("/api/v1/companies", json=payload, headers=hdr)
    assert res_revoked.status_code == 401

    async def count_companies(db: AsyncSession) -> int:
        return len(list(await db.scalars(select(Company.id))))

    assert _in_app(client, count_companies) == 0

    # 2. Concurrently demoted org member (OWNER -> VIEWER) before Organization FOR UPDATE -> 403.
    async def revive_session(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == sess_id).values(revoked_at=None)
        )

    _in_app(client, revive_session)

    async def demote_before_org_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        res = await orig_lock(db, user_id=user_id, session_id=session_id)
        async with sessions() as side:
            await side.execute(
                update(OrganizationMembership)
                .where(
                    OrganizationMembership.organization_id == org_id,
                    OrganizationMembership.user_id == uid,
                )
                .values(role=OrganizationRole.VIEWER)
            )
            await side.commit()
        return res

    monkeypatch.setattr(organizations_mod, "lock_live_user_and_session", demote_before_org_lock)
    res_demoted = client.post("/api/v1/companies", json=payload, headers=hdr)
    assert res_demoted.status_code == 403
    assert res_demoted.json()["code"] == "permission_denied"
    assert _in_app(client, count_companies) == 0

    # 3. Restore OWNER, create orgnr company, and revoke session mid-Brreg -> 401 without snapshot.
    async def restore_owner(db: AsyncSession) -> None:
        await db.execute(
            update(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == org_id,
                OrganizationMembership.user_id == uid,
            )
            .values(role=OrganizationRole.OWNER)
        )

    _in_app(client, restore_owner)
    monkeypatch.setattr(organizations_mod, "lock_live_user_and_session", orig_lock)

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

    res_mid_brreg = client.post(
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "984851006", "name": "Equinor Test AS"},
        headers=hdr,
    )
    assert res_mid_brreg.status_code == 401

    async def verify_no_snapshot_written(db: AsyncSession) -> None:
        assert await db.scalar(select(CompanyRegisterSnapshot.id)) is None

    _in_app(client, verify_no_snapshot_written)

    # 4. Deleted organization mid-flight -> clean 404 not_a_member (never 500).
    _in_app(client, revive_session)

    async def delete_org_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        res = await orig_lock(db, user_id=user_id, session_id=session_id)
        async with sessions() as side:
            await side.execute(delete(Organization).where(Organization.id == org_id))
            await side.commit()
        return res

    monkeypatch.setattr(organizations_mod, "lock_live_user_and_session", delete_org_before_lock)
    res_gone = client.post("/api/v1/companies", json=payload, headers=hdr)
    assert res_gone.status_code == 404
    assert res_gone.json()["code"] == "not_a_member"


def test_company_update_datadeling_and_bank_accounts_reject_revoked_demoted_and_closed_toctou(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PATCH /companies, PUT /datadeling, and bankkontoer CRUD enforce lock_company_for_manager."""
    sess = _register_bearer(client, KARI, full_name="Kari Eier")
    uid = int(sess["user"]["id"])
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}
    sess_id = next(
        s["id"] for s in client.get("/api/v1/account/sessions", headers=hdr).json() if s["current"]
    )
    company = create_company(
        client,
        sess["memberships"][0]["organization_id"],
        orgnr="984851006",
        name="Opprinnelig AS",
    )
    cid = int(company["id"])

    add_res = client.post(
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Opprinnelig konto"},
        headers=hdr,
    )
    assert add_res.status_code == 201, add_res.text
    bank_id = int(add_res.json()["bank_accounts"][0]["id"])

    sessions = _sessions(client)
    orig_lock = companies_register_mod.lock_company_for_manager

    routes: list[tuple[str, str, dict[str, Any] | None]] = [
        ("PATCH", f"/api/v1/companies/{cid}", {"name": "Kapret AS", "ki_enabled": True}),
        ("PUT", f"/api/v1/companies/{cid}/datadeling", {"level": "everything"}),
        (
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            {"account": "12345678903", "label": "Angriper"},
        ),
        (
            "PATCH",
            f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
            {"label": "Kapret konto"},
        ),
        ("DELETE", f"/api/v1/companies/{cid}/bankkontoer/{bank_id}", None),
    ]

    def _patch_lock(wrapper: Any) -> None:
        monkeypatch.setattr(companies_mod, "lock_company_for_manager", wrapper)
        monkeypatch.setattr(companies_bank_mod, "lock_company_for_manager", wrapper)

    async def reset_state(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == sess_id).values(revoked_at=None)
        )
        await db.execute(
            update(CompanyMembership)
            .where(CompanyMembership.company_id == cid, CompanyMembership.user_id == uid)
            .values(role=OrganizationRole.OWNER)
        )
        await db.execute(update(Company).where(Company.id == cid).values(closed_at=None))

    # 1. Concurrently revoked session -> 401 on all 5 routes.
    async def revoke_before_lock(*args: Any, **kwargs: Any) -> Any:
        async with sessions() as side:
            await side.execute(
                update(UserSession).where(UserSession.id == sess_id).values(revoked_at=utc_now())
            )
            await side.commit()
        return await orig_lock(*args, **kwargs)

    _patch_lock(revoke_before_lock)
    for method, path, body in routes:
        _in_app(client, reset_state)
        resp = client.request(method, path, json=body, headers=hdr)
        assert resp.status_code == 401, f"{method} {path}: expected 401, got {resp.status_code}"

    # 2. Concurrently demoted member (OWNER -> VIEWER) -> 403 permission_denied on all 5 routes.
    async def demote_before_lock(*args: Any, **kwargs: Any) -> Any:
        async with sessions() as side:
            await side.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid, CompanyMembership.user_id == uid)
                .values(role=OrganizationRole.VIEWER)
            )
            await side.commit()
        return await orig_lock(*args, **kwargs)

    _patch_lock(demote_before_lock)
    for method, path, body in routes:
        _in_app(client, reset_state)
        resp = client.request(method, path, json=body, headers=hdr)
        assert resp.status_code == 403, f"{method} {path}: expected 403, got {resp.status_code}"
        assert resp.json()["code"] == "permission_denied"

    # 3. Concurrently closed company -> 404 company_not_found on all 5 routes.
    async def close_before_lock(*args: Any, **kwargs: Any) -> Any:
        async with sessions() as side:
            await side.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await side.commit()
        return await orig_lock(*args, **kwargs)

    _patch_lock(close_before_lock)
    for method, path, body in routes:
        _in_app(client, reset_state)
        resp = client.request(method, path, json=body, headers=hdr)
        assert resp.status_code == 404, f"{method} {path}: expected 404, got {resp.status_code}"
        assert resp.json()["code"] == "company_not_found"

    # Verify zero mutations leaked into Company, DataSharingChoice, or CompanyBankAccount.
    _in_app(client, reset_state)

    async def verify_intact(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        assert comp.name == "Opprinnelig AS"
        assert comp.data_sharing == DataSharingLevel.NONE.value
        assert await db.scalar(select(DataSharingChoice.id)) is None
        accounts = list(
            await db.scalars(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        )
        assert len(accounts) == 1
        assert accounts[0].id == bank_id
        assert accounts[0].account == "15062033158"
        assert accounts[0].label == "Opprinnelig konto"

    _in_app(client, verify_intact)


def test_company_update_reads_was_orgnr_under_lock_without_spurious_brreg_refresh(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PATCH /companies/{id} captures ``was`` orgnr under lock, avoiding spurious Brreg refresh."""
    sess = _register_bearer(client, KARI, full_name="Kari Lås")
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}
    company = create_company(
        client,
        sess["memberships"][0]["organization_id"],
        orgnr="984851006",
        name="Før Endring AS",
    )
    cid = int(company["id"])
    sessions = _sessions(client)
    orig_lock = companies_register_mod.lock_company_for_manager

    brreg_calls = 0

    async def fail_if_brreg_called(orgnr: str) -> brreg.RegisteredUnit:
        nonlocal brreg_calls
        brreg_calls += 1
        raise AssertionError(f"spurious Brreg lookup for unchanged orgnr {orgnr}")

    # Simulate another admin updating orgnr right before our name-only PATCH locks Company.
    async def change_orgnr_before_lock(*args: Any, **kwargs: Any) -> Any:
        async with sessions() as side:
            await side.execute(update(Company).where(Company.id == cid).values(orgnr="923609016"))
            await side.commit()
        return await orig_lock(*args, **kwargs)

    monkeypatch.setattr(companies_mod, "lock_company_for_manager", change_orgnr_before_lock)
    monkeypatch.setattr(brreg, "lookup_unit", fail_if_brreg_called)

    res = client.patch(
        f"/api/v1/companies/{cid}",
        json={"name": "Etter Endring AS"},
        headers=hdr,
    )
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Etter Endring AS"
    assert res.json()["orgnr"] == "923609016"
    assert brreg_calls == 0


def test_sign_in_with_provider_handles_concurrent_duplicate_callback_races(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent OIDC callbacks for same (provider, subject) never refuse or falsely reclaim."""
    sessions = _sessions(client)
    _, spki_b64, _ = _generate_p256_pair()

    # Race A: unverified Microsoft callback races with itself after initial lookup returned None.
    async def exercise_race_a(db: AsyncSession) -> None:
        email = "ms-race-a@example.no"
        profile = OidcProfile(
            subject="ms-sub-race-a",
            email=email,
            email_verified=False,
            full_name="Ola Microsoft",
        )
        # First callback commits the unverified account + Microsoft link.
        async with sessions() as side:
            first = await identity_service.sign_in_with_provider(
                side, IdentityProvider.MICROSOFT, profile
            )
            assert first.created is True
            assert first.user.email_verified_at is None
            await side.commit()
            first_uid = first.user.id

        # Simulate Callback 2 missing the initial _identity_for lookup before Callback 1 committed.
        real_identity_for = providers_mod._identity_for
        calls = 0

        async def miss_first_then_real(
            inner_db: AsyncSession, provider: IdentityProvider, subject: str
        ) -> UserIdentity | None:
            nonlocal calls
            calls += 1
            if calls == 1:
                return None
            return await real_identity_for(inner_db, provider, subject)

        monkeypatch.setattr(providers_mod, "_identity_for", miss_first_then_real)
        try:
            second = await identity_service.sign_in_with_provider(
                db, IdentityProvider.MICROSOFT, profile
            )
            assert second.user.id == first_uid
            assert second.created is False
            assert second.reclaimed is False
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", real_identity_for)

        # A DIFFERENT subject with unverified email MUST still be refused (nOAuth protection).
        stranger = OidcProfile(
            subject="ms-sub-stranger",
            email=email,
            email_verified=False,
            full_name="Angriper",
        )
        with pytest.raises(UnverifiedProviderEmailError):
            await identity_service.sign_in_with_provider(db, IdentityProvider.MICROSOFT, stranger)

    _in_app(client, exercise_race_a)

    # Race B: verified callback for the SAME subject against an unverified account must NOT falsely
    # reclaim or wipe enrolled credentials; a DIFFERENT subject MUST still reclaim.
    async def exercise_race_b(db: AsyncSession) -> None:
        email = "ms-race-b@example.no"
        same_unverified = OidcProfile(
            subject="ms-sub-race-b",
            email=email,
            email_verified=False,
            full_name="Kari Microsoft",
        )
        async with sessions() as side:
            first = await identity_service.sign_in_with_provider(
                side, IdentityProvider.MICROSOFT, same_unverified
            )
            await biometric_service.enroll_device(
                side,
                first.user,
                device_name="Karis iPhone",
                platform=BiometricPlatform.IOS,
                public_key_spki=spki_b64,
            )
            await side.commit()
            uid = first.user.id

        same_verified = OidcProfile(
            subject="ms-sub-race-b",
            email=email,
            email_verified=True,
            full_name="Kari Microsoft",
        )
        real_identity_for = providers_mod._identity_for

        async def always_miss(
            _inner_db: AsyncSession, _provider: IdentityProvider, _subject: str
        ) -> UserIdentity | None:
            return None

        monkeypatch.setattr(providers_mod, "_identity_for", always_miss)
        try:
            raced = await identity_service.sign_in_with_provider(
                db, IdentityProvider.MICROSOFT, same_verified
            )
            assert raced.user.id == uid
            assert raced.created is False
            assert raced.reclaimed is False
            assert raced.user.email_verified_at is not None
            # Biometric device was NOT wiped by a false squatter reclaim.
            dev = await db.scalar(
                select(BiometricDevice.id).where(
                    BiometricDevice.user_id == uid, BiometricDevice.revoked_at.is_(None)
                )
            )
            assert dev is not None
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", real_identity_for)

        # Negative control: a DIFFERENT verified subject reclaiming an unverified squatter account.
        squatter_email = "squatted-p10@example.no"
        squatter = OidcProfile(
            subject="ms-sub-squatter",
            email=squatter_email,
            email_verified=False,
            full_name="Squatter",
        )
        squatted = await identity_service.sign_in_with_provider(
            db, IdentityProvider.MICROSOFT, squatter
        )
        assert squatted.user.email_verified_at is None
        victim = OidcProfile(
            subject="ms-sub-real-owner",
            email=squatter_email,
            email_verified=True,
            full_name="Ekte Eier",
        )
        reclaimed = await identity_service.sign_in_with_provider(
            db, IdentityProvider.MICROSOFT, victim
        )
        assert reclaimed.user.id == squatted.user.id
        assert reclaimed.reclaimed is True
        subjects = list(
            await db.scalars(
                select(UserIdentity.subject).where(UserIdentity.user_id == squatted.user.id)
            )
        )
        assert subjects == ["ms-sub-real-owner"]

    _in_app(client, exercise_race_b)


def test_out_of_range_pg_int32_ids_fail_closed_without_binding_int64_to_sql(
    client: TestClient,
) -> None:
    """Out-of-range int32 IDs return clean 400/404 and never pass int64 values to PostgreSQL."""
    sess = register(client, OLA, full_name="Ola Int32")
    uid = int(sess["user"]["id"])
    company = create_company(client, sess["memberships"][0]["organization_id"])
    cid = int(company["id"])

    # HTTP-level checks across organizations, companies, members, invitations, devices, sessions.
    for bad_id in (BIG_INT64_ID, 0, -5):
        assert (
            write(
                client,
                "POST",
                "/api/v1/companies",
                json={
                    "organization_id": bad_id,
                    "name": "Ugyldig Org",
                    "address_line": "Gate 1",
                    "is_private": True,
                },
            ).status_code
            == 404
        )
        assert client.get(f"/api/v1/organizations/{bad_id}").status_code == 404
        assert (
            write(
                client, "PATCH", f"/api/v1/organizations/{bad_id}", json={"name": "X"}
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/invitations",
                json={"email": "ny-p10@example.no", "role": "ansatt", "employee_id": bad_id},
            ).status_code
            == 400
        )
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/invitations/{bad_id}/send-again"
            ).status_code
            == 404
        )
        assert (
            write(client, "DELETE", f"/api/v1/companies/{cid}/invitations/{bad_id}").status_code
            == 404
        )
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/members/{bad_id}",
                json={"role": "viewer"},
            ).status_code
            == 404
        )
        assert (
            write(client, "DELETE", f"/api/v1/companies/{cid}/members/{bad_id}").status_code == 404
        )
        assert write(client, "DELETE", f"/api/v1/account/devices/{bad_id}").status_code == 404
        assert write(client, "DELETE", f"/api/v1/account/sessions/{bad_id}").status_code == 404

    # Domain-level proof that BIG_INT64_ID is never sent as a bound SQL parameter (avoiding
    # asyncpg.exceptions.DataError on PostgreSQL int4 columns).
    async def assert_no_int64_sql_bind(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        actor = await identity_service.get_company_membership(db, company_id=cid, user_id=uid)
        seen_int64_binds: list[Any] = []
        sync_sess = db.sync_session

        def inspect_params(orm_state: Any) -> None:
            params = orm_state.parameters or {}
            if isinstance(params, dict):
                for val in params.values():
                    if isinstance(val, int) and val == BIG_INT64_ID:
                        seen_int64_binds.append(val)
            compiled = orm_state.statement.compile()
            for val in (compiled.params or {}).values():
                if isinstance(val, int) and val == BIG_INT64_ID:
                    seen_int64_binds.append(val)

        sa.event.listen(sync_sess, "do_orm_execute", inspect_params)
        try:
            with pytest.raises(NotAMemberError):
                await identity_service.get_membership(db, organization_id=BIG_INT64_ID, user_id=uid)
            with pytest.raises(NotAMemberError):
                await identity_service.get_company_membership(
                    db, company_id=cid, user_id=BIG_INT64_ID
                )
            with pytest.raises(InvalidInvitationError):
                await identity_service.invite_member(
                    db,
                    company=comp,
                    actor=actor,
                    email="bind-p10@example.no",
                    role=OrganizationRole.EMPLOYEE,
                    employee_id=BIG_INT64_ID,
                )
            with pytest.raises(InvitationNotFoundError):
                await identity_service.resend_invitation(
                    db, company_id=cid, invitation_id=BIG_INT64_ID, actor=actor
                )
            with pytest.raises(InvitationNotFoundError):
                await identity_service.revoke_invitation(
                    db, company_id=cid, invitation_id=BIG_INT64_ID, actor=actor
                )
            with pytest.raises(BiometricDeviceNotFoundError):
                await biometric_service.revoke_device(db, user_id=uid, device_id=BIG_INT64_ID)
        finally:
            sa.event.remove(sync_sess, "do_orm_execute", inspect_params)
        assert seen_int64_binds == []

    _in_app(client, assert_no_int64_sql_bind)
