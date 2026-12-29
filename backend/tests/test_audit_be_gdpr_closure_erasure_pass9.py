"""Regression tests for be-gdpr-closure-erasure Pass 9 audit fixes.

Covers:
1. ``closure._assert_fresh_company_2fa`` (called by ``closure.close_company``
   and ``closure.reopen_company`` under ``Company FOR UPDATE``) failing closed
   with ``ReauthenticationRequiredError`` whenever a supplied ``UserSession``
   was concurrently revoked, expired, deleted from the database, or belongs to
   another user, rather than silently falling back to a stale cached
   ``UserSession`` instance or trusting a revoked session's ``mfa_verified_at``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.domain.identity import closure
from myntos.domain.identity.errors import ReauthenticationRequiredError
from myntos.domain.identity.models import UserSession, UserTotp
from myntos.domain.ledger.models import Company
from tests.conftest import PASSWORD, join_company, login_with_password, register
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit9@example.no"
OLA = "ola.audit9@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


def test_close_and_reopen_company_fail_closed_on_revoked_deleted_or_foreign_session(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari SesjonVakt")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id, name="Sesjonsvakt AS")
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="250.00").status_code == 201
    ola_reg = join_company(client, cid, email=OLA, role="owner", full_name="Ola Medeier")
    ola_id = int(ola_reg["user"]["id"])
    # Sign Kari in without revoking Ola's active session so both hold live sessions.
    login_resp = login_with_password(client, KARI, PASSWORD)
    assert login_resp.status_code == 200, login_resp.text

    sessions = _sessions(client)
    storage = _storage(client)
    now = utc_now()

    async def _exercise() -> None:
        # Enable mandatory 2FA and mark Kari's and Ola's sessions MFA-verified.
        async with sessions() as db:
            db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=True,
                    require_2fa_accountants=True,
                )
            )
            for uid in (kari_id, ola_id):
                db.add(
                    UserTotp(
                        user_id=uid,
                        secret_encrypted=b"enc-secret",
                        confirmed_at=now,
                    )
                )
            kari_sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id, UserSession.revoked_at.is_(None)
                )
            )
            ola_sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == ola_id, UserSession.revoked_at.is_(None)
                )
            )
            assert kari_sess is not None and ola_sess is not None
            kari_sess.mfa_verified_at = now
            ola_sess.mfa_verified_at = now
            await db.commit()
            kari_sess_id = kari_sess.id
            ola_sess_id = ola_sess.id

        # 1. Foreign user's MFA-verified session must NEVER satisfy close_company.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            ola_sess = await db.get(UserSession, ola_sess_id)
            assert comp is not None and ola_sess is not None
            with pytest.raises(ReauthenticationRequiredError):
                await closure.close_company(
                    db, comp, user_id=kari_id, storage=storage, session=ola_sess
                )
            await db.rollback()

        # 2. Concurrently revoked MFA-verified session must NEVER satisfy close_company.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            cached_sess = await db.get(UserSession, kari_sess_id)
            assert comp is not None and cached_sess is not None
            async with sessions() as other_db:
                await other_db.execute(
                    update(UserSession)
                    .where(UserSession.id == kari_sess_id)
                    .values(revoked_at=utc_now())
                )
                await other_db.commit()
            with pytest.raises(ReauthenticationRequiredError):
                await closure.close_company(
                    db, comp, user_id=kari_id, storage=storage, session=cached_sess
                )
            await db.rollback()

        # 3. Concurrently deleted MFA-verified session must NEVER fall back to cached ORM state.
        async with sessions() as db:
            await db.execute(
                update(UserSession).where(UserSession.id == kari_sess_id).values(revoked_at=None)
            )
            await db.commit()

        async with sessions() as db:
            comp = await db.get(Company, cid)
            cached_sess = await db.get(UserSession, kari_sess_id)
            assert comp is not None and cached_sess is not None
            async with sessions() as other_db:
                await other_db.execute(delete(UserSession).where(UserSession.id == kari_sess_id))
                await other_db.commit()
            with pytest.raises(ReauthenticationRequiredError):
                await closure.close_company(
                    db, comp, user_id=kari_id, storage=storage, session=cached_sess
                )
            await db.rollback()

        # 4. Close legitimately using Ola's live MFA-verified session.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            ola_sess = await db.get(UserSession, ola_sess_id)
            assert comp is not None and ola_sess is not None
            plan = await closure.close_company(
                db, comp, user_id=ola_id, storage=storage, session=ola_sess
            )
            assert plan.outcome is closure.ClosureOutcome.KEPT
            await db.commit()

        # 5. Expired MFA-verified session must NEVER satisfy reopen_company.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            cached_ola = await db.get(UserSession, ola_sess_id)
            assert comp is not None and cached_ola is not None
            async with sessions() as other_db:
                await other_db.execute(
                    update(UserSession)
                    .where(UserSession.id == ola_sess_id)
                    .values(
                        created_at=utc_now() - timedelta(hours=2),
                        expires_at=utc_now() - timedelta(minutes=1),
                    )
                )
                await other_db.commit()
            with pytest.raises(ReauthenticationRequiredError):
                await closure.reopen_company(db, comp, user_id=ola_id, session=cached_ola)
            await db.rollback()

        # 6. Deleted session on reopen_company must NEVER fall back to stale session.
        async with sessions() as db:
            await db.execute(
                update(UserSession)
                .where(UserSession.id == ola_sess_id)
                .values(expires_at=utc_now() + timedelta(days=7))
            )
            await db.commit()

        async with sessions() as db:
            comp = await db.get(Company, cid)
            cached_ola = await db.get(UserSession, ola_sess_id)
            assert comp is not None and cached_ola is not None
            async with sessions() as other_db:
                await other_db.execute(delete(UserSession).where(UserSession.id == ola_sess_id))
                await other_db.commit()
            with pytest.raises(ReauthenticationRequiredError):
                await closure.reopen_company(db, comp, user_id=ola_id, session=cached_ola)
            await db.rollback()

        # 7. Confirm company remains closed after all rejected attempts.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is not None

    _run(client, _exercise)
