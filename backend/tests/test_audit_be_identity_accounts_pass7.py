"""Pass-7 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from datetime import date
from typing import Any, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passwords import hashed
from myntos.auth.passwords import verified as orig_verified
from myntos.core.clock import utc_now
from myntos.domain.identity import email_tokens
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    InvalidFullNameError,
    LastOwnerError,
    ReauthenticationRequiredError,
)
from myntos.domain.identity.models import (
    CompanyMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.identity.service import passwords as passwords_mod
from myntos.domain.identity.service.common import _clean_name
from myntos.domain.lonn.models import Employee
from myntos.domain.notifications.models import NotificationCompanyMute
from myntos.domain.timer.models import ActiveClockIn, Project, ProjectMember
from myntos.integrations import norgesbank
from tests.conftest import PASSWORD, TEST_ORIGIN, register, write
from tests.test_cashflow_api import create_company

_ORIG_RATE_FOR = norgesbank.rate_for

KARI = "kari@example.no"
OLA = "ola@example.no"
PER = "per@example.no"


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


def test_confirm_identity_locks_user_for_update_across_all_authorizing_branches(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """confirm_identity locks User FOR UPDATE on password, recent-login, and passwordless paths."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        assert user_session is not None

        # Verify SQLAlchemy compiles SELECT ... FOR UPDATE on User inside each
        # authorizing branch (SQLite strips FOR UPDATE in dialect compilation,
        # so we inspect the ORM statement's ``_for_update_arg`` via do_orm_execute).
        locked_tables: list[bool] = []
        sync_sess = db.sync_session

        def track_for_update(orm_state: Any) -> None:
            stmt = orm_state.statement
            if getattr(stmt, "_for_update_arg", None) is not None and "app_user" in str(stmt):
                locked_tables.append(True)

        sa.event.listen(sync_sess, "do_orm_execute", track_for_update)
        try:
            # 1. Password branch locks User FOR UPDATE after Argon2.
            locked_tables.clear()
            await identity_service.confirm_identity(
                db, user, password=PASSWORD, session=user_session, action="slette kontoen"
            )
            assert locked_tables == [True]
            await db.commit()

            # 2. Password account using recent-login shortcut also locks User FOR UPDATE.
            locked_tables.clear()
            await identity_service.confirm_identity(
                db,
                user,
                password=None,
                session=user_session,
                action="slette selskapet",
                or_recent_login=True,
            )
            assert locked_tables == [True]
            await db.commit()

            # 3. Passwordless branch locks User FOR UPDATE and refuses if a
            #    password was added concurrently before the lock was acquired.
            user.password_hash = None
            await db.commit()

            locked_tables.clear()
            await identity_service.confirm_identity(
                db, user, password=None, session=user_session, action="bytte til BankID"
            )
            assert locked_tables == [True]
            await db.commit()

            # Simulate a password being added concurrently after the initial
            # unlocked read in confirm_identity (before the FOR UPDATE reload).
            orig_require_live = passwords_mod._require_live_session
            added_password = False

            async def add_password_mid_flight(
                inner_db: AsyncSession,
                sess: UserSession,
                *,
                user_id: int,
                now: Any,
                action: str,
            ) -> UserSession:
                nonlocal added_password
                res = await orig_require_live(
                    inner_db, sess, user_id=user_id, now=now, action=action
                )
                if not added_password:
                    added_password = True
                    new_hash = await hashed("NyttPassord!2026")
                    async with sessions() as side:
                        await side.execute(
                            sa.update(User).where(User.id == uid).values(password_hash=new_hash)
                        )
                        await side.commit()
                return res

            monkeypatch.setattr(passwords_mod, "_require_live_session", add_password_mid_flight)
            try:
                with pytest.raises(ReauthenticationRequiredError):
                    await identity_service.confirm_identity(
                        db,
                        user,
                        password=None,
                        session=user_session,
                        action="bytte til BankID",
                    )
            finally:
                monkeypatch.setattr(passwords_mod, "_require_live_session", orig_require_live)
                monkeypatch.setattr(passwords_mod, "verified", orig_verified)
        finally:
            sa.event.remove(sync_sess, "do_orm_execute", track_for_update)

    _in_app(client, exercise)


def test_remove_member_unlinks_employee_and_clears_company_bindings_in_lock_order(
    client: TestClient,
) -> None:
    """remove_member deletes CompanyMembership first, then clears Employee/Project/ClockIn/Mute."""
    owner_sess = register(client, KARI, full_name="Kari Eier")
    org_id = int(owner_sess["memberships"][0]["organization_id"])
    company1 = create_company(client, org_id, orgnr="984851006")
    company2 = create_company(client, org_id, orgnr="923609016")
    cid1 = int(company1["id"])
    cid2 = int(company2["id"])

    write(client, "POST", "/api/v1/auth/logout")
    emp_sess = register(client, OLA, full_name="Ola Ansatt")
    ola_uid = int(emp_sess["user"]["id"])

    async def seed_bindings(db: AsyncSession) -> tuple[int, int]:
        await identity_service.grant_company_access(
            db, company_id=cid1, user_id=ola_uid, role=OrganizationRole.EMPLOYEE
        )
        await identity_service.grant_company_access(
            db, company_id=cid2, user_id=ola_uid, role=OrganizationRole.EMPLOYEE
        )
        emp1 = Employee(
            company_id=cid1,
            full_name="Ola Ansatt",
            email=OLA,
            fnr_encrypted=b"enc-1",
            fnr_hmac="a" * 64,
            fnr_masked="010190*****",
            user_id=ola_uid,
        )
        emp2 = Employee(
            company_id=cid2,
            full_name="Ola Ansatt",
            email=OLA,
            fnr_encrypted=b"enc-2",
            fnr_hmac="b" * 64,
            fnr_masked="010190*****",
            user_id=ola_uid,
        )
        proj1 = Project(company_id=cid1, code="P1", name="Prosjekt 1")
        proj2 = Project(company_id=cid2, code="P2", name="Prosjekt 2")
        db.add_all([emp1, emp2, proj1, proj2])
        await db.flush()

        db.add_all(
            [
                ProjectMember(company_id=cid1, project_id=proj1.id, user_id=ola_uid),
                ProjectMember(company_id=cid2, project_id=proj2.id, user_id=ola_uid),
                ActiveClockIn(
                    company_id=cid1,
                    project_id=proj1.id,
                    user_id=ola_uid,
                    employee_id=emp1.id,
                    activity="Arbeid",
                    started_at=utc_now(),
                ),
                ActiveClockIn(
                    company_id=cid2,
                    project_id=proj2.id,
                    user_id=ola_uid,
                    employee_id=emp2.id,
                    activity="Arbeid",
                    started_at=utc_now(),
                ),
                NotificationCompanyMute(user_id=ola_uid, company_id=cid1),
                NotificationCompanyMute(user_id=ola_uid, company_id=cid2),
            ]
        )
        await db.flush()
        return emp1.id, emp2.id

    emp1_id, emp2_id = _in_app(client, seed_bindings)

    # Verify canonical lock order (DELETE company_membership BEFORE UPDATE employee).
    async def remove_and_check_order(db: AsyncSession) -> None:
        executed: list[str] = []
        sync_engine = db.get_bind()

        def record_sql(
            _conn: Any, _cursor: Any, statement: str, *_args: Any, **_kwargs: Any
        ) -> None:
            executed.append(" ".join(statement.split()))

        sa.event.listen(sync_engine, "before_cursor_execute", record_sql)
        try:
            actor = await identity_service.get_company_membership(
                db, company_id=cid1, user_id=int(owner_sess["user"]["id"])
            )
            target = await identity_service.get_company_membership(
                db, company_id=cid1, user_id=ola_uid
            )
            await identity_service.remove_member(db, actor=actor, target=target)
        finally:
            sa.event.remove(sync_engine, "before_cursor_execute", record_sql)

        del_mem_idx = next(
            i for i, sql in enumerate(executed) if "DELETE FROM company_membership" in sql
        )
        upd_emp_idx = next(i for i, sql in enumerate(executed) if "UPDATE employee" in sql)
        assert del_mem_idx < upd_emp_idx

        # Company 1 bindings are completely cleared.
        emp1 = await db.get(Employee, emp1_id)
        assert emp1 is not None
        assert emp1.user_id is None
        assert (
            await db.scalar(
                select(ProjectMember.id).where(
                    ProjectMember.company_id == cid1, ProjectMember.user_id == ola_uid
                )
            )
            is None
        )
        assert (
            await db.scalar(
                select(ActiveClockIn.id).where(
                    ActiveClockIn.company_id == cid1, ActiveClockIn.user_id == ola_uid
                )
            )
            is None
        )
        assert (
            await db.scalar(
                select(NotificationCompanyMute.id).where(
                    NotificationCompanyMute.company_id == cid1,
                    NotificationCompanyMute.user_id == ola_uid,
                )
            )
            is None
        )

        # Company 2 bindings for the exact same user stay untouched.
        emp2 = await db.get(Employee, emp2_id)
        assert emp2 is not None
        assert emp2.user_id == ola_uid
        assert (
            await db.scalar(
                select(ProjectMember.id).where(
                    ProjectMember.company_id == cid2, ProjectMember.user_id == ola_uid
                )
            )
            is not None
        )
        assert (
            await db.scalar(
                select(ActiveClockIn.id).where(
                    ActiveClockIn.company_id == cid2, ActiveClockIn.user_id == ola_uid
                )
            )
            is not None
        )
        assert (
            await db.scalar(
                select(NotificationCompanyMute.id).where(
                    NotificationCompanyMute.company_id == cid2,
                    NotificationCompanyMute.user_id == ola_uid,
                )
            )
            is not None
        )

    _in_app(client, remove_and_check_order)

    # Employee profile #1 can now be invited again for a replacement user without conflict.
    write(client, "POST", "/api/v1/auth/logout")
    write(client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD})
    reinvite = write(
        client,
        "POST",
        f"/api/v1/companies/{cid1}/invitations",
        json={"email": PER, "role": "ansatt", "employee_id": emp1_id},
    )
    assert reinvite.status_code == 201, reinvite.text
    assert reinvite.json()["employee_id"] == emp1_id


def test_last_active_owner_guard_ignores_deactivated_owners_but_allows_removing_them(
    client: TestClient,
) -> None:
    """Deactivated owners do not satisfy last-owner checks, yet active owners can remove them."""
    owner_sess = register(client, KARI, full_name="Kari Eier")
    kari_uid = int(owner_sess["user"]["id"])
    company = create_company(client, owner_sess["memberships"][0]["organization_id"])
    cid = int(company["id"])

    write(client, "POST", "/api/v1/auth/logout")
    ola_sess = register(client, OLA, full_name="Ola Deaktivert")
    ola_uid = int(ola_sess["user"]["id"])

    async def grant_and_deactivate_ola(db: AsyncSession) -> None:
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.OWNER
        )
        ola = await db.get(User, ola_uid)
        assert ola is not None
        ola.is_active = False
        await db.flush()

        # Only Kari is an active owner.
        assert await identity_service.count_company_owners(db, cid) == 1

        kari_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=kari_uid
        )
        ola_mem = await identity_service.get_company_membership(db, company_id=cid, user_id=ola_uid)

        # Kari cannot demote or remove herself while Ola is deactivated.
        with pytest.raises(LastOwnerError):
            await identity_service.change_member_role(
                db, actor=kari_mem, target=kari_mem, role=OrganizationRole.ADMIN
            )
        with pytest.raises(LastOwnerError):
            await identity_service.remove_member(db, actor=kari_mem, target=kari_mem)

        # Kari CAN demote and remove the deactivated owner Ola (Kari remains active owner).
        demoted = await identity_service.change_member_role(
            db, actor=kari_mem, target=ola_mem, role=OrganizationRole.VIEWER
        )
        assert demoted.role is OrganizationRole.VIEWER
        ola_mem = await identity_service.change_member_role(
            db, actor=kari_mem, target=demoted, role=OrganizationRole.OWNER
        )
        await identity_service.remove_member(db, actor=kari_mem, target=ola_mem)
        remaining = await db.scalar(
            select(CompanyMembership.id).where(
                CompanyMembership.company_id == cid, CompanyMembership.user_id == ola_uid
            )
        )
        assert remaining is None
        assert await identity_service.count_company_owners(db, cid) == 1

    _in_app(client, grant_and_deactivate_ola)


def test_lone_surrogates_and_company_bank_control_chars_rejected_plus_gov_name_capped(
    client: TestClient,
) -> None:
    """Lone surrogates and control chars are rejected across identity, company, and bank schemas."""
    # 1. _clean_name strips lone UTF-16 surrogates; validate_full_name rejects them.
    assert _clean_name("Kari\ud800\udfffNordmann") == "Kari Nordmann"
    assert _clean_name("\ud800\udc00   ") is None
    for bad in ("Kari\ud800Nordmann", "Kari\udfffNordmann"):
        with pytest.raises(InvalidFullNameError):
            identity_service.validate_full_name(bad)

    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr="984851006")
    cid = int(company["id"])

    # 2. Raw JSON with escaped lone surrogates rejected with 422 on organizations.
    headers = {"Content-Type": "application/json", "Origin": TEST_ORIGIN}
    res_org_create = client.post(
        "/api/v1/organizations",
        content=b'{"name": "Acme \\uD800 AS"}',
        headers=headers,
    )
    assert res_org_create.status_code == 422
    res_org_patch = client.patch(
        f"/api/v1/organizations/{org_id}",
        content=b'{"name": "Acme \\uDFFF AS"}',
        headers=headers,
    )
    assert res_org_patch.status_code == 422

    # 3. POST/PATCH /companies reject NUL, CR/LF, C1, Unicode line breaks, and lone surrogates.
    for field_name, bad_val in (
        ("name", "Test\x00AS"),
        ("name", "Test\r\nAS"),
        ("name", "Test\u2028AS"),
        ("address_line", "Storgata 1\x00"),
        ("address_line", "Storgata 1\nBcc: evil"),
        ("postal_code", "0150\x00"),
        ("city", "Oslo\x85"),
        ("organisation_form", "AS\x00"),
    ):
        create_payload: dict[str, Any] = {
            "organization_id": org_id,
            "name": "Gyldig AS",
            "address_line": "Storgata 1",
            "is_private": True,
        }
        create_payload[field_name] = bad_val
        assert write(client, "POST", "/api/v1/companies", json=create_payload).status_code == 422
        assert (
            write(
                client, "PATCH", f"/api/v1/companies/{cid}", json={field_name: bad_val}
            ).status_code
            == 422
        )

    # Raw lone surrogate in company PATCH name/address_line also returns 422.
    assert (
        client.patch(
            f"/api/v1/companies/{cid}",
            content=b'{"name": "Acme \\uD800 AS"}',
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/companies/{cid}",
            content=b'{"address_line": "Gate 1 \\uDFFF"}',
            headers=headers,
        ).status_code
        == 422
    )

    # Clearing optional fields with empty string on PATCH still works.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"address_line": "", "city": ""},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["address_line"] is None
    assert cleared.json()["city"] is None

    # 4. POST/PATCH /bankkontoer reject control chars & lone surrogates in label, allow clean ones.
    for bad_label in ("Driftskonto\x00", "Konto\r\nFake", "Konto\x85", "Konto\u2029"):
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/bankkontoer",
                json={"account": "15062033158", "label": bad_label},
            ).status_code
            == 422
        )
    assert (
        client.post(
            f"/api/v1/companies/{cid}/bankkontoer",
            content=b'{"account": "15062033158", "label": "Konto \\uD800"}',
            headers=headers,
        ).status_code
        == 422
    )
    created_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    assert created_bank.status_code == 201, created_bank.text
    bank_id = int(created_bank.json()["bank_accounts"][0]["id"])
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
            json={"label": "Ny\x00Label"},
        ).status_code
        == 422
    )
    clear_label = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"label": ""},
    )
    assert clear_label.status_code == 200, clear_label.text
    assert clear_label.json()["bank_accounts"][0]["label"] is None

    # 5. link_government_identity caps full_name to 255 characters and strips surrogates.
    async def check_gov_identity(db: AsyncSession) -> None:
        long_name = "Kari\ud800 " + ("A" * 300)
        gov = await identity_service.link_government_identity(
            db, user_id=uid, full_name=long_name, acr="idporten-loa-high"
        )
        assert gov.full_name is not None
        assert len(gov.full_name) == 255
        assert "\ud800" not in gov.full_name

    _in_app(client, check_gov_identity)


@pytest.mark.asyncio
async def test_norgesbank_early_date_clamps_start_period_and_dead_email_helper_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """norgesbank.rate_for does not OverflowError on date.min, and dead helper is gone."""
    assert not hasattr(email_tokens, "retire_pending_email_changes")

    seen_params: list[dict[str, str]] = []

    async def fake_send_bounded(
        _client: Any,
        _method: str,
        _url: str,
        *,
        max_bytes: int,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        del max_bytes
        if params is not None:
            seen_params.append(dict(params))
        return httpx.Response(
            status_code=404,
            request=httpx.Request("GET", "https://data.norges-bank.no/api/data/EXR/B.EUR.NOK.SP"),
        )

    monkeypatch.setattr(norgesbank, "send_bounded_request", fake_send_bounded)
    norgesbank._CACHE.clear()

    with pytest.raises(norgesbank.RateUnavailableError):
        await _ORIG_RATE_FOR("EUR", on=date(1, 1, 1))
    assert seen_params[-1]["startPeriod"] == "0001-01-01"
    assert seen_params[-1]["endPeriod"] == "0001-01-01"

    with pytest.raises(norgesbank.RateUnavailableError):
        await _ORIG_RATE_FOR("EUR", on=date(1, 1, 10))
    assert seen_params[-1]["startPeriod"] == "0001-01-01"
    assert seen_params[-1]["endPeriod"] == "0001-01-10"
