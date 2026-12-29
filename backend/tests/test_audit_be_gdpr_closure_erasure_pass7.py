"""Regression tests for be-gdpr-closure-erasure Pass 7 audit fixes.

Covers:
1. ``erasure.erase_account`` enforcing canonical ``OAuthClient -> OAuthAuthCode
   -> AgentKey (ASC) -> AgentToken -> IdempotencyRecord`` lock order across
   BOTH the erased user and every immediately purged empty/test company,
   preventing AB-BA deadlocks with concurrent ``revoke_oauth_client`` and
   purging ``company_scope=0`` key idempotency records for deleted companies
   (also verified on ``closure.close_company`` KEPT and DELETED paths).
2. ``erasure.erase_account`` invoking ``ext.on_user_erasure`` BEFORE purging
   sole-owned empty/test companies so plugin hooks (e.g. legacy subscription /
   trial-claim snapshots) still observe company-scoped rows before cascade
   deletion, and invoking the hook exactly once.
3. ``closure.reopen_company`` and ``POST /api/v1/companies/slettede/{id}/gjenapne``
   enforcing mandatory company 2FA policy atomically under ``Company FOR UPDATE``
   (parity with ``closure.close_company``), closing the pre-lock TOCTOU window.
4. ``closure.purge_expired``, ``closure.close_company`` (immediate delete), and
   ``erasure.erase_account`` recording/scheduling zero-PII PITR erasure ledger
   markers BEFORE slow external Open Banking cancellations and multi-object R2
   blob deletion loops.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.domain.identity import closure, erasure, pitr_ledger
from myntos.domain.identity.errors import TwoFactorRequiredError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentToken,
    AgentTokenKind,
    IdempotencyRecord,
    User,
    UserSession,
    UserTotp,
)
from myntos.domain.ledger.models import Company
from tests.conftest import PASSWORD, join_company, login_with_password, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit7@example.no"
OLA = "ola.audit7@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


def _sign_in(client: TestClient, email: str) -> None:
    write(client, "POST", "/api/v1/auth/logout")
    resp = login_with_password(client, email, PASSWORD)
    assert resp.status_code == 200, resp.text


# --- 1. Canonical OAuth/AgentKey/Idempotency lock order with empty purges ---


def test_erase_account_with_empty_and_shared_companies_locks_and_purges_idempotency(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari FlerSelskap")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])

    # Create shared company FIRST (with lower AgentKey ID) and an empty company
    # SECOND whose name sorts alphabetically before shared company (higher AgentKey ID).
    shared_comp = create_company(client, org_id, orgnr="984851006", name="Zeta Delt AS")
    shared_cid = int(shared_comp["id"])
    empty_comp = create_company(client, org_id, orgnr="923609016", name="Alfa Tomt AS")
    empty_cid = int(empty_comp["id"])

    assert (
        record(client, shared_cid, type_code="varekjop", gross_amount="200.00").status_code == 201
    )
    join_company(client, shared_cid, email=OLA, role="owner", full_name="Ola Medeier")
    _sign_in(client, KARI)

    now = utc_now()
    sessions = _sessions(client)

    async def _exercise() -> tuple[list[str], int, int]:
        async with sessions() as db:
            oc = OAuthClient(
                client_id="myntos_oc_audit7_multi",
                name="Audit7 Multi App",
                redirect_uris_json='["https://app.example.no/cb"]',
                created_by_user_id=kari_id,
                created_at=now,
            )
            db.add(oc)
            await db.flush()

            key_low = AgentKey(
                company_id=shared_cid,
                user_id=kari_id,
                oauth_client_id=oc.client_id,
                name="LowKey",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash="1" * 64,
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now,
                expires_at=now + timedelta(days=365),
            )
            db.add(key_low)
            await db.flush()
            key_high = AgentKey(
                company_id=empty_cid,
                user_id=kari_id,
                oauth_client_id=oc.client_id,
                name="HighKey",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash="2" * 64,
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now,
                expires_at=now + timedelta(days=365),
            )
            db.add(key_high)
            await db.flush()
            assert key_low.id < key_high.id

            for idx, (cid, code_ch) in enumerate(((shared_cid, "a"), (empty_cid, "b"))):
                db.add(
                    OAuthAuthCode(
                        code_hash=code_ch * 64,
                        client_id=oc.client_id,
                        user_id=kari_id,
                        company_id=cid,
                        redirect_uri="https://app.example.no/cb",
                        scopes="read",
                        code_challenge=f"{idx}" * 43,
                        code_challenge_method="S256",
                        created_at=now,
                        expires_at=now + timedelta(minutes=5),
                    )
                )
            for kid, tok_ch in ((key_low.id, "c"), (key_high.id, "d")):
                db.add(
                    AgentToken(
                        key_id=kid,
                        kind=AgentTokenKind.ACCESS,
                        token_hash=tok_ch * 64,
                        created_at=now,
                        expires_at=now + timedelta(minutes=15),
                    )
                )

            # Seed BOTH company-scoped and company_scope=0 idempotency records for key_high.
            db.add_all(
                [
                    IdempotencyRecord(
                        actor_key=f"key:{key_high.id}",
                        company_scope=empty_cid,
                        method="POST",
                        path=f"/api/v1/companies/{empty_cid}/cashflow",
                        idempotency_key="idem-empty-scoped",
                        request_hash="e" * 64,
                        state="completed",
                        status_code=201,
                        created_at=now,
                        expires_at=now + timedelta(hours=24),
                    ),
                    IdempotencyRecord(
                        actor_key=f"key:{key_high.id}",
                        company_scope=0,
                        method="POST",
                        path="/api/v1/agent/revoke",
                        idempotency_key="idem-empty-global",
                        request_hash="f" * 64,
                        state="completed",
                        status_code=204,
                        created_at=now,
                        expires_at=now + timedelta(hours=24),
                    ),
                ]
            )
            await db.commit()
            k_low_id, k_high_id = key_low.id, key_high.id

        async with sessions() as db:
            executed: list[str] = []
            sync_engine = db.get_bind()

            def _record(_conn: Any, _cur: Any, stmt: str, *_a: Any, **_kw: Any) -> None:
                executed.append(" ".join(stmt.split()))

            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            sa.event.listen(sync_engine, "before_cursor_execute", _record)
            try:
                plan = await erasure.erase_account(db, kari_row, record_ledger=False)
                assert plan.keeps_name is True
            finally:
                sa.event.remove(sync_engine, "before_cursor_execute", _record)
            await db.commit()

        async with sessions() as db:
            assert await db.get(Company, empty_cid) is None
            assert await db.scalar(select(IdempotencyRecord.id)) is None
            assert await db.scalar(select(OAuthAuthCode.id)) is None
            assert await db.scalar(select(AgentToken.id)) is None

        return executed, k_low_id, k_high_id

    executed, _, _ = _run(client, _exercise)

    def _first(needle: str) -> int:
        matches = [i for i, sql in enumerate(executed) if needle in sql]
        assert matches, f"Expected SQL containing {needle!r}; saw:\n" + "\n".join(executed)
        return matches[0]

    def _last(needle: str) -> int:
        matches = [i for i, sql in enumerate(executed) if needle in sql]
        assert matches, f"Expected SQL containing {needle!r}; saw:\n" + "\n".join(executed)
        return matches[-1]

    # Single top-level union AgentKey ASC lock BEFORE company purge (ignoring
    # inner subqueries inside AgentToken / AgentApproval DML), and ALL
    # IdempotencyRecord deletes strictly AFTER company purge, AgentKey updates,
    # and AgentToken deletes.
    key_locks = [
        sql
        for sql in executed
        if sql.startswith("SELECT agent_key.id FROM agent_key")
        and "ORDER BY agent_key.id ASC" in sql
    ]
    assert len(key_locks) == 1

    idx_upd_oc = _first("UPDATE oauth_client SET created_by_user_id=")
    idx_del_code = _first("DELETE FROM oauth_auth_code")
    idx_lock_key = executed.index(key_locks[0])
    idx_del_comp = _first("DELETE FROM company WHERE")
    idx_upd_key = _last("UPDATE agent_key SET")
    idx_del_tok = _last("DELETE FROM agent_token")
    idx_first_idem = _first("DELETE FROM idempotency_record")

    assert idx_upd_oc < idx_del_code < idx_lock_key < idx_del_comp
    assert idx_del_comp < idx_upd_key < idx_del_tok < idx_first_idem


def test_close_company_and_immediate_purge_clear_unscoped_agent_key_idempotency_records(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari IdemScope")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    kept_cid = int(create_company(client, org_id, orgnr="984851006", name="Beholdt Idem AS")["id"])
    empty_cid = int(create_company(client, org_id, orgnr="923609016", name="Tomt Idem AS")["id"])
    assert record(client, kept_cid, type_code="varekjop", gross_amount="150.00").status_code == 201

    now = utc_now()
    sessions = _sessions(client)
    storage = _storage(client)

    async def _exercise() -> None:
        key_ids: dict[int, int] = {}
        async with sessions() as db:
            for idx, cid in enumerate((kept_cid, empty_cid)):
                key = AgentKey(
                    company_id=cid,
                    user_id=kari_id,
                    name=f"Bot {idx}",
                    scopes=AgentKeyScope.READ.value,
                    connection_key_hash=str(idx + 3) * 64,
                    connection_key_expires_at=now + timedelta(hours=24),
                    created_at=now,
                    expires_at=now + timedelta(days=365),
                )
                db.add(key)
                await db.flush()
                key_ids[cid] = key.id
                db.add(
                    IdempotencyRecord(
                        actor_key=f"key:{key.id}",
                        company_scope=0,
                        method="POST",
                        path="/api/v1/agent/revoke",
                        idempotency_key=f"global-key-{cid}",
                        request_hash=str(idx + 5) * 64,
                        state="completed",
                        status_code=204,
                        created_at=now,
                        expires_at=now + timedelta(hours=24),
                    )
                )
            await db.commit()

        for cid in (kept_cid, empty_cid):
            async with sessions() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                await closure.close_company(db, comp, user_id=kari_id, storage=storage)
                await db.commit()

            async with sessions() as db:
                remaining = await db.scalar(
                    select(IdempotencyRecord.id).where(
                        IdempotencyRecord.actor_key == f"key:{key_ids[cid]}"
                    )
                )
                assert remaining is None

    _run(client, _exercise)


# --- 2. Plugin on_user_erasure runs BEFORE empty/test company cascade delete -


def test_erase_account_invokes_plugin_on_user_erasure_before_purging_empty_companies(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari PluginOrden")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    empty_cid = int(create_company(client, org_id, orgnr="984851006", name="Tomt Plugin AS")["id"])

    events: list[tuple[str, int, bool]] = []

    class _SpyErasurePlugin(ext.BaseMyntosPlugin):
        name = "spy-audit7-erasure"

        async def on_user_erasure(self, db: AsyncSession, *, user_id: int) -> None:
            comp_exists = (
                await db.scalar(select(Company.id).where(Company.id == empty_cid))
            ) is not None
            events.append(("on_user_erasure", user_id, comp_exists))

        async def on_company_close(self, db: AsyncSession, *, company_id: int, now: Any) -> None:
            del db, now
            events.append(("on_company_close", company_id, True))

    sessions = _sessions(client)

    async def _exercise() -> None:
        ext.register_plugin(_SpyErasurePlugin())
        try:
            async with sessions() as db:
                kari_row = await db.get(User, kari_id)
                assert kari_row is not None
                plan = await erasure.erase_account(db, kari_row, record_ledger=False)
                assert plan.keeps_name is False
                await db.commit()
        finally:
            ext.clear_plugins()

    _run(client, _exercise)

    assert events == [
        ("on_user_erasure", kari_id, True),
        ("on_company_close", empty_cid, True),
    ]


# --- 3. reopen_company enforces mandatory 2FA under Company FOR UPDATE -------


def test_reopen_company_enforces_mandatory_2fa_under_company_for_update(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari Gjenapne2FA")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    cid = int(create_company(client, org_id, name="Gjenapne Sikker AS")["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="300.00").status_code == 201
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"password": PASSWORD, "company_name": "Gjenapne Sikker AS"},
    )
    assert closed.status_code == 200, closed.text

    sessions = _sessions(client)
    real_get_closed = closure.get_closed

    # Simulate a concurrent co-owner enabling mandatory 2FA AFTER get_closed
    # returns and BEFORE closure.reopen_company acquires Company FOR UPDATE.
    async def _get_closed_with_concurrent_2fa(*args: Any, **kwargs: Any) -> Any:
        result = await real_get_closed(*args, **kwargs)
        async with sessions() as other_db:
            other_db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=True,
                    require_2fa_accountants=True,
                )
            )
            await other_db.commit()
        return result

    monkeypatch.setattr(closure, "get_closed", _get_closed_with_concurrent_2fa)

    blocked = write(client, "POST", f"/api/v1/companies/slettede/{cid}/gjenapne")
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"

    monkeypatch.setattr(closure, "get_closed", real_get_closed)

    async def _verify_direct_and_mfa_allowed() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is not None
            sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id, UserSession.revoked_at.is_(None)
                )
            )
            assert sess is not None and sess.mfa_verified_at is None
            with pytest.raises(TwoFactorRequiredError):
                await closure.reopen_company(db, comp, user_id=kari_id, session=sess)
            await db.rollback()

        # Once Kari has confirmed TOTP and an MFA-verified session, reopening succeeds.
        async with sessions() as db:
            db.add(
                UserTotp(
                    user_id=kari_id,
                    secret_encrypted=b"enc-secret",
                    confirmed_at=utc_now(),
                )
            )
            sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id, UserSession.revoked_at.is_(None)
                )
            )
            assert sess is not None
            sess.mfa_verified_at = utc_now()
            await db.commit()

    _run(client, _verify_direct_and_mfa_allowed)

    reopened = write(client, "POST", f"/api/v1/companies/slettede/{cid}/gjenapne")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["id"] == cid


# --- 4. PITR ledger markers run BEFORE slow R2 blob deletion loops -----------


def test_pitr_ledger_markers_are_written_before_storage_blob_deletions(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari LedgerFirst")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    expired_cid = int(create_company(client, org_id, orgnr="984851006", name="Utlopt AS")["id"])
    empty_close_cid = int(create_company(client, org_id, orgnr="923609016", name="Straks AS")["id"])
    empty_erase_cid = int(
        create_company(client, org_id, orgnr="910000012", name="KontoSlett AS")["id"]
    )
    assert (
        record(client, expired_cid, type_code="varekjop", gross_amount="100.00").status_code == 201
    )

    sessions = _sessions(client)
    storage = _storage(client)
    events: list[str] = []

    orig_delete = storage.delete
    orig_rec_company = pitr_ledger.record_company_purge
    orig_rec_user = pitr_ledger.record_user_erasure
    ledger_dir = tmp_path / "ledger-order"
    store = pitr_ledger.LocalErasureLedgerStore(ledger_dir, include_prefix=False)

    async def _spy_delete(key: str) -> None:
        events.append(f"blob_delete:{key}")
        await orig_delete(key)

    async def _spy_rec_company(*, company_id: int, **kwargs: Any) -> str | None:
        events.append(f"ledger_company:{company_id}")
        kwargs["ledger_store"] = store
        return await orig_rec_company(company_id=company_id, **kwargs)

    async def _spy_rec_user(*, user_id: int, keeps_name: bool, **kwargs: Any) -> str | None:
        events.append(f"ledger_user:{user_id}")
        kwargs["ledger_store"] = store
        return await orig_rec_user(user_id=user_id, keeps_name=keeps_name, **kwargs)

    monkeypatch.setattr(storage, "delete", _spy_delete)
    monkeypatch.setattr(pitr_ledger, "record_company_purge", _spy_rec_company)
    monkeypatch.setattr(pitr_ledger, "record_user_erasure", _spy_rec_user)

    async def _exercise() -> None:
        # Store a real logo blob on each company so blob deletion runs for all three paths.
        for cid in (expired_cid, empty_close_cid, empty_erase_cid):
            key = await storage.save(
                content=b"\x89PNG\r\n\x1a\n",
                filename=f"logo-{cid}.png",
                content_type="image/png",
            )
            async with sessions() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                comp.logo_storage_key = key
                await db.commit()

        # (a) closure.close_company (immediate DELETED) -> ledger BEFORE blob_delete.
        events.clear()
        async with sessions() as db:
            comp = await db.get(Company, empty_close_cid)
            assert comp is not None
            plan = await closure.close_company(db, comp, user_id=kari_id, storage=storage)
            assert plan.outcome is closure.ClosureOutcome.DELETED
            await db.commit()
        assert events[0] == f"ledger_company:{empty_close_cid}"
        assert any(ev.startswith("blob_delete:") for ev in events[1:])

        # (b) closure.purge_expired -> ledger BEFORE blob_delete.
        async with sessions() as db:
            comp = await db.get(Company, expired_cid)
            assert comp is not None
            closed_plan = await closure.close_company(db, comp, user_id=kari_id, storage=storage)
            assert closed_plan.retain_until is not None
            day_after = closed_plan.retain_until + timedelta(days=1)
            await db.commit()

        events.clear()
        async with sessions() as db:
            purged = await closure.purge_expired(db, storage, today=day_after)
            assert purged == [expired_cid]
        assert events[0] == f"ledger_company:{expired_cid}"
        assert any(ev.startswith("blob_delete:") for ev in events[1:])

        # (c) erasure.erase_account (with empty company) -> ledger markers BEFORE blob_delete.
        events.clear()
        async with sessions() as db:
            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            await erasure.erase_account(db, kari_row, storage=storage)
            await db.commit()
        assert events[:2] == [f"ledger_company:{empty_erase_cid}", f"ledger_user:{kari_id}"]
        assert any(ev.startswith("blob_delete:") for ev in events[2:])
        assert isinstance(day_after, date)

    _run(client, _exercise)
