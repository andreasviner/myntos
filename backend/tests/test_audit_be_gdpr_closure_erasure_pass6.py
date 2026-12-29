"""Regression tests for be-gdpr-closure-erasure Pass 6 audit fixes.

Covers:
1. Cross-part handoff from ``be-auth-agent-keys`` pass 7:
   ``erasure.erase_account`` locking user-owned ``OAuthClient`` rows in
   ascending ID order BEFORE ``Organization`` / ``Company`` locks, and
   ``strip_personal_data`` enforcing canonical ``OAuthClient -> OAuthAuthCode
   -> AgentKey (ASC) -> AgentToken -> IdempotencyRecord`` order (both via
   ``erase_account`` and standalone as called by ``pitr_scrub``) to prevent
   AB-BA deadlocks with ``authorize_oauth``, ``exchange_oauth_code``, and
   ``revoke_oauth_client``.
2. ``erasure.strip_personal_data`` deleting ``CompanyMembership`` (and flushing)
   BEFORE detaching ``Employee.user_id`` (canonical ``CompanyMembership ->
   Employee`` lock order matching ``link_employee_user``, ``remove_member``,
   and ``closure.close_company``), preventing AB-BA deadlock and TOCTOU
   re-linking of a tombstoned user.
3. ``closure.close_company`` and ``closure._delete_books`` locking ``AgentKey``
   in ascending ID order AFTER deleting ``OAuthAuthCode`` and purging
   ``IdempotencyRecord`` AFTER ``AgentKey`` / ``AgentToken`` (preventing
   AB-BA deadlock with ``revoke_oauth_client``).
4. ``pitr_scrub.scrub_database(..., apply=True)`` sweeping unreferenced expired
   tombstones even when ``actions`` is empty (closing the PITR restore window
   between ``closure.purge_expired`` commit and daily tombstone pruning).
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.core.clock import utc_now
from myntos.domain.identity import closure, erasure, pitr_ledger, pitr_scrub
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentToken,
    AgentTokenKind,
    IdempotencyRecord,
    User,
)
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from tests.conftest import PASSWORD, join_company, login_with_password, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit6@example.no"
OLA = "ola.audit6@example.no"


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


# --- 1 & 2. erasure.erase_account & strip_personal_data canonical lock order -


def test_erase_account_follows_canonical_oauth_agent_and_employee_lock_order(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Laas")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"], name="Laas AS")
    cid = int(company["id"])
    # Post a voucher as Kari so Kari stays as a tombstone (exercising all
    # explicit FK detachments and row deletions).
    assert record(client, cid, type_code="varekjop", gross_amount="250.00").status_code == 201
    join_company(client, cid, email=OLA, role="owner", full_name="Ola Medeier")
    _sign_in(client, KARI)

    now = utc_now()
    sessions = _sessions(client)

    async def _exercise() -> tuple[list[str], int, int]:
        async with sessions() as db:
            oauth_client = OAuthClient(
                client_id="myntos_oc_audit6_1",
                name="Audit6 App",
                redirect_uris_json='["https://app.example.no/cb"]',
                created_by_user_id=kari_id,
                created_at=now,
            )
            db.add(oauth_client)
            await db.flush()
            oauth_client_pk = oauth_client.id

            db.add(
                OAuthAuthCode(
                    code_hash="a" * 64,
                    client_id=oauth_client.client_id,
                    user_id=kari_id,
                    company_id=cid,
                    redirect_uri="https://app.example.no/cb",
                    scopes="read",
                    code_challenge="c" * 43,
                    code_challenge_method="S256",
                    created_at=now,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            key = AgentKey(
                company_id=cid,
                user_id=kari_id,
                oauth_client_id=oauth_client.client_id,
                name="OAuthBot",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash="b" * 64,
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now,
                expires_at=now + timedelta(days=365),
            )
            db.add(key)
            await db.flush()
            db.add(
                AgentToken(
                    key_id=key.id,
                    kind=AgentTokenKind.ACCESS,
                    token_hash="c" * 64,
                    created_at=now,
                    expires_at=now + timedelta(minutes=15),
                )
            )
            db.add(
                IdempotencyRecord(
                    actor_key=f"key:{key.id}",
                    company_scope=cid,
                    method="POST",
                    path=f"/api/v1/companies/{cid}/cashflow",
                    idempotency_key="idem-audit6-key",
                    request_hash="d" * 64,
                    state="completed",
                    status_code=201,
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
            )
            emp = Employee(
                company_id=cid,
                full_name="Kari Ansatt",
                email=KARI,
                user_id=kari_id,
                fnr_encrypted=b"enc-k",
                fnr_hmac="5" * 64,
                fnr_masked="010190 *****",
            )
            db.add(emp)
            await db.commit()
            emp_id = emp.id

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
            oc = await db.get(OAuthClient, oauth_client_pk)
            assert oc is not None and oc.created_by_user_id is None
            assert (
                await db.scalar(select(OAuthAuthCode.id).where(OAuthAuthCode.user_id == kari_id))
                is None
            )
            assert await db.scalar(select(AgentToken.id)) is None
            assert (
                await db.scalar(
                    select(IdempotencyRecord.id).where(IdempotencyRecord.company_scope == cid)
                )
                is None
            )
            emp_after = await db.get(Employee, emp_id)
            assert emp_after is not None and emp_after.user_id is None

        return executed, oauth_client_pk, emp_id

    executed, _, _ = _run(client, _exercise)

    def _first(needle: str) -> int:
        matches = [i for i, sql in enumerate(executed) if needle in sql]
        assert matches, f"Expected SQL containing {needle!r}; saw:\n" + "\n".join(executed)
        return matches[0]

    # Canonical lock hierarchy:
    # User -> OAuthClient (ASC) -> Organization (ASC) -> Company (ASC)
    # -> OAuthAuthCode -> AgentKey (ASC) -> AgentToken -> IdempotencyRecord
    # and CompanyMembership -> Employee.
    idx_lock_user = _first("FROM app_user WHERE app_user.id =")
    idx_lock_oc = _first("SELECT oauth_client.id FROM oauth_client")
    idx_lock_org = _first("SELECT organization.id FROM organization")
    idx_lock_comp = _first("FROM company WHERE company.id IN")
    idx_upd_oc = _first("UPDATE oauth_client SET created_by_user_id=")
    idx_del_code = _first("DELETE FROM oauth_auth_code")
    idx_lock_key = _first("SELECT agent_key.id FROM agent_key")
    idx_upd_key = _first("UPDATE agent_key SET")
    idx_del_tok = _first("DELETE FROM agent_token")
    idx_del_idem = _first("DELETE FROM idempotency_record")
    idx_del_mem = _first("DELETE FROM company_membership")
    idx_upd_emp = _first("UPDATE employee SET user_id=")

    assert idx_lock_user < idx_lock_oc < idx_lock_org < idx_lock_comp
    assert idx_upd_oc < idx_del_code < idx_lock_key < idx_upd_key < idx_del_tok < idx_del_idem
    assert idx_del_mem < idx_upd_emp
    # OAuthClient was locked once up front in erase_account (no second lock after Company).
    oc_locks = [sql for sql in executed if "SELECT oauth_client.id FROM oauth_client" in sql]
    assert len(oc_locks) == 1
    assert "ORDER BY oauth_client.id ASC" in oc_locks[0]
    assert "ORDER BY agent_key.id ASC" in executed[idx_lock_key]


def test_strip_personal_data_standalone_orders_oauth_client_before_codes_keys_and_idem(
    client: TestClient,
) -> None:
    """Standalone strip_personal_data (as used by pitr_scrub) keeps canonical OAuth order."""
    reg = register(client, KARI, full_name="Kari Standalone")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    now = utc_now()
    sessions = _sessions(client)

    async def _exercise() -> list[str]:
        async with sessions() as db:
            db.add(
                OAuthClient(
                    client_id="myntos_oc_standalone",
                    name="Standalone App",
                    redirect_uris_json='["https://app.example.no/cb"]',
                    created_by_user_id=kari_id,
                    created_at=now,
                )
            )
            await db.commit()

        async with sessions() as db:
            executed: list[str] = []
            sync_engine = db.get_bind()

            def _record(_conn: Any, _cur: Any, stmt: str, *_a: Any, **_kw: Any) -> None:
                executed.append(" ".join(stmt.split()))

            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            sa.event.listen(sync_engine, "before_cursor_execute", _record)
            try:
                await erasure.strip_personal_data(db, kari_row)
            finally:
                sa.event.remove(sync_engine, "before_cursor_execute", _record)
            await db.rollback()
            return executed

    executed = _run(client, _exercise)
    idx_lock_oc = next(
        i for i, s in enumerate(executed) if "SELECT oauth_client.id FROM oauth_client" in s
    )
    idx_upd_oc = next(i for i, s in enumerate(executed) if "UPDATE oauth_client SET" in s)
    idx_del_code = next(i for i, s in enumerate(executed) if "DELETE FROM oauth_auth_code" in s)
    idx_lock_key = next(
        i for i, s in enumerate(executed) if "SELECT agent_key.id FROM agent_key" in s
    )
    idx_del_idem = next(i for i, s in enumerate(executed) if "DELETE FROM idempotency_record" in s)
    idx_del_mem = next(i for i, s in enumerate(executed) if "DELETE FROM company_membership" in s)
    idx_upd_emp = next(i for i, s in enumerate(executed) if "UPDATE employee SET user_id=" in s)
    assert idx_lock_oc < idx_upd_oc < idx_del_code < idx_lock_key < idx_del_idem
    assert idx_del_mem < idx_upd_emp
    assert cid > 0


# --- 3. closure.close_company & _delete_books canonical AgentKey/Idem order --


def test_close_company_and_immediate_purge_order_oauth_keys_before_idempotency(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari StengLaas")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    kept_comp = create_company(client, org_id, orgnr="984851006", name="Beholdt AS")
    kept_cid = int(kept_comp["id"])
    empty_comp = create_company(client, org_id, orgnr="923609016", name="Tomt AS")
    empty_cid = int(empty_comp["id"])
    assert record(client, kept_cid, type_code="varekjop", gross_amount="300.00").status_code == 201

    now = utc_now()
    sessions = _sessions(client)
    storage = _storage(client)

    async def _seed_and_close(cid: int, tag: str) -> list[str]:
        async with sessions() as db:
            oc = OAuthClient(
                client_id=f"myntos_oc_{tag}",
                name=f"App {tag}",
                redirect_uris_json='["https://app.example.no/cb"]',
                created_by_user_id=kari_id,
                created_at=now,
            )
            db.add(oc)
            await db.flush()
            db.add(
                OAuthAuthCode(
                    code_hash=(tag[0] * 64)[:64],
                    client_id=oc.client_id,
                    user_id=kari_id,
                    company_id=cid,
                    redirect_uri="https://app.example.no/cb",
                    scopes="read",
                    code_challenge="e" * 43,
                    code_challenge_method="S256",
                    created_at=now,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            key = AgentKey(
                company_id=cid,
                user_id=kari_id,
                oauth_client_id=oc.client_id,
                name=f"Key {tag}",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash=(tag[1] * 64)[:64],
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now,
                expires_at=now + timedelta(days=365),
            )
            db.add(key)
            await db.flush()
            db.add(
                AgentToken(
                    key_id=key.id,
                    kind=AgentTokenKind.ACCESS,
                    token_hash=(tag[2] * 64)[:64],
                    created_at=now,
                    expires_at=now + timedelta(minutes=15),
                )
            )
            db.add(
                IdempotencyRecord(
                    actor_key=f"key:{key.id}",
                    company_scope=cid,
                    method="POST",
                    path=f"/api/v1/companies/{cid}/cashflow",
                    idempotency_key=f"idem-{tag}",
                    request_hash=(tag[3] * 64)[:64],
                    state="completed",
                    status_code=201,
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
            )
            await db.commit()

        async with sessions() as db:
            executed: list[str] = []
            sync_engine = db.get_bind()

            def _record(_conn: Any, _cur: Any, stmt: str, *_a: Any, **_kw: Any) -> None:
                executed.append(" ".join(stmt.split()))

            comp = await db.get(Company, cid)
            assert comp is not None
            sa.event.listen(sync_engine, "before_cursor_execute", _record)
            try:
                await closure.close_company(db, comp, user_id=kari_id, storage=storage)
            finally:
                sa.event.remove(sync_engine, "before_cursor_execute", _record)
            await db.commit()

        async with sessions() as db:
            assert (
                await db.scalar(
                    select(IdempotencyRecord.id).where(IdempotencyRecord.company_scope == cid)
                )
                is None
            )
        return executed

    # 1. KEPT closure path: OAuthAuthCode -> AgentKey (ASC) -> AgentToken -> IdempotencyRecord
    kept_sql = _run(client, lambda: _seed_and_close(kept_cid, "1234"))
    k_code = next(i for i, s in enumerate(kept_sql) if "DELETE FROM oauth_auth_code" in s)
    k_lock = next(i for i, s in enumerate(kept_sql) if "SELECT agent_key.id FROM agent_key" in s)
    k_upd = next(i for i, s in enumerate(kept_sql) if "UPDATE agent_key SET" in s)
    k_tok = next(i for i, s in enumerate(kept_sql) if "DELETE FROM agent_token" in s)
    k_idem = next(i for i, s in enumerate(kept_sql) if "DELETE FROM idempotency_record" in s)
    assert k_code < k_lock < k_upd < k_tok < k_idem
    assert "ORDER BY agent_key.id ASC" in kept_sql[k_lock]

    # 2. Immediate DELETED purge path (_delete_books):
    #    OAuthAuthCode -> AgentKey (ASC) -> DELETE company -> IdempotencyRecord
    empty_sql = _run(client, lambda: _seed_and_close(empty_cid, "6789"))
    e_code = next(i for i, s in enumerate(empty_sql) if "DELETE FROM oauth_auth_code" in s)
    e_lock = next(i for i, s in enumerate(empty_sql) if "SELECT agent_key.id FROM agent_key" in s)
    e_comp = next(i for i, s in enumerate(empty_sql) if "DELETE FROM company WHERE" in s)
    e_idem = next(i for i, s in enumerate(empty_sql) if "DELETE FROM idempotency_record" in s)
    assert e_code < e_lock < e_comp < e_idem
    assert "ORDER BY agent_key.id ASC" in empty_sql[e_lock]


# --- 4. pitr_scrub --apply sweeps orphaned tombstones even when actions == () -


def test_pitr_scrub_apply_prunes_unreferenced_tombstone_when_company_already_purged(
    client: TestClient, tmp_path: Path
) -> None:
    """PITR landing after company purge but before daily tombstone pruning still cleans up."""
    reg = register(client, KARI, full_name="Kari Aktiv")
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id, name="Beholdt Regnskap AS")
    cid = int(company["id"])
    # Post a voucher as Ola so Ola's tombstone stays referenced and must survive.
    ola = join_company(client, cid, email=OLA, role="member", full_name="Ola Beholdt")
    ola_id = int(ola["user"]["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="150.00").status_code == 201
    assert (
        write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD}).status_code
        == 204
    )

    sessions = _sessions(client)
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger-orphan", include_prefix=False)

    async def _exercise() -> None:
        async with sessions() as db:
            # Orphaned tombstone whose referencing company was already purged
            # before the PITR snapshot timestamp, and whose original user_erasure
            # marker expired years earlier.
            orphan = User(
                email="deleted-77777@erased.invalid",
                full_name="Per Utlopt Gravstein",
                password_hash=None,
                is_active=False,
                deleted_at=utc_now() - timedelta(days=365 * 5),
            )
            db.add(orphan)
            await db.commit()
            orphan_id = orphan.id

        # Ledger only names an already-absent purged company -> actions will be empty!
        await pitr_ledger.record_company_purge(company_id=999_999, ledger_store=store)

        dry = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=False)
        assert dry.actions == ()
        assert dry.pruned_tombstones == 0

        applied = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert applied.actions == ()
        assert applied.pruned_tombstones == 1

        async with sessions() as db:
            assert await db.get(User, orphan_id) is None
            # Referenced tombstone Ola must remain intact.
            ola_after = await db.get(User, ola_id)
            assert ola_after is not None and ola_after.deleted_at is not None

        # Second --apply pass is strictly idempotent.
        again = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert again.actions == ()
        assert again.pruned_tombstones == 0

    _run(client, _exercise)
