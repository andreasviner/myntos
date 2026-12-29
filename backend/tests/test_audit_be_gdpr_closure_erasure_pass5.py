"""Regression tests for be-gdpr-closure-erasure Pass 5 audit fixes.

Covers:
1. ``POST /api/v1/companies/{company_id}/sletting`` and ``closure.close_company``
   re-verifying mandatory company 2FA policy under ``Company FOR UPDATE`` after
   CPU-bound Argon2 reauthentication (closing the Argon2 TOCTOU window).
2. ``pitr_ledger.schedule_post_commit`` clearing pre-autobegin pending callbacks
   (sentinel key ``0``) when an outer transaction closes without committing and
   hooking ``after_soft_rollback`` so aborted hooks never fire on later commits.
3. ``pitr_ledger.ErasureLedgerEntry`` enforcing PostgreSQL ``int32`` upper
   bounds on ``user_id`` and ``company_id`` so corrupt out-of-range ledger
   entries are rejected on parse and skipped safely during ``read_entries`` /
   ``prune_expired_entries`` rather than crashing ``pitr_scrub`` on PostgreSQL.
4. ``pitr_scrub._run_cli`` installing ``install_sqlite_savepoint_support`` on
   SQLite engines alongside ``install_closed_connection_guard``.
5. ``_erasure_checks.has_books`` treating standalone ``PeriodLock`` rows as
   statutory books in parity with ``is_named_by_records``.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity import closure, erasure, pitr_ledger, pitr_scrub
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import TwoFactorRequiredError
from myntos.domain.identity.models import UserSession, UserTotp
from myntos.domain.ledger.models import Company, PeriodLock
from tests.conftest import PASSWORD, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit5@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


# --- 1. close_company re-verifies mandatory 2FA under Company FOR UPDATE -----


def test_close_company_rechecks_company_2fa_policy_after_argon2_reauth(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari ToFaktor")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"], name="Sikker AS")
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="250.00").status_code == 201

    sessions = _sessions(client)
    storage = _storage(client)

    # Simulate a co-owner enabling mandatory company 2FA DURING confirm_identity's
    # Argon2 window (after CurrentCompany already allowed the request in).
    real_confirm = identity_service.confirm_identity

    async def _confirm_with_concurrent_2fa_enable(*args: Any, **kwargs: Any) -> None:
        async with sessions() as other_db:
            other_db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=True,
                    require_2fa_accountants=True,
                )
            )
            await other_db.commit()
        await real_confirm(*args, **kwargs)

    monkeypatch.setattr(identity_service, "confirm_identity", _confirm_with_concurrent_2fa_enable)

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"password": PASSWORD, "company_name": "Sikker AS"},
    )
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"

    # Company must remain open after the 2FA refusal, and direct service call
    # with a non-MFA session must also raise TwoFactorRequiredError.
    async def _verify_direct_and_mfa_allowed() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is None
            sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id, UserSession.revoked_at.is_(None)
                )
            )
            assert sess is not None and sess.mfa_verified_at is None
            with pytest.raises(TwoFactorRequiredError):
                await closure.close_company(
                    db, comp, user_id=kari_id, storage=storage, session=sess
                )
            await db.rollback()

        # Once Kari has confirmed TOTP and an MFA-verified session, closing succeeds.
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

        async with sessions() as db:
            comp = await db.get(Company, cid)
            sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id, UserSession.revoked_at.is_(None)
                )
            )
            assert comp is not None and sess is not None
            plan = await closure.close_company(
                db, comp, user_id=kari_id, storage=storage, session=sess
            )
            assert plan.outcome is closure.ClosureOutcome.KEPT
            await db.commit()

    _run(client, _verify_direct_and_mfa_allowed)


# --- 2. pitr_ledger post-commit hooks do not leak after close / rollback -----


def test_pitr_ledger_post_commit_discards_pre_autobegin_callbacks_on_close_and_rollback() -> None:
    async def _exercise() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        session_local = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # 1. Pre-autobegin callback (tx_key=0) -> SQL starts tx -> close()
            #    without commit -> subsequent commit on same session must NOT run it.
            leaked: list[str] = []
            async with session_local() as db:

                async def _should_not_run() -> None:
                    leaked.append("leaked")

                pitr_ledger.schedule_post_commit(db, _should_not_run)
                await db.execute(text("SELECT 1"))
                await db.close()

                await db.execute(text("SELECT 1"))
                await db.commit()
            assert leaked == []

            # 2. Outer callback survives a failed nested savepoint while the
            #    nested callback is discarded.
            ran: list[str] = []
            async with session_local() as db:
                await db.execute(text("SELECT 1"))

                async def _outer_cb() -> None:
                    ran.append("outer")

                pitr_ledger.schedule_post_commit(db, _outer_cb)
                try:
                    async with db.begin_nested():

                        async def _inner_cb() -> None:
                            ran.append("inner")

                        pitr_ledger.schedule_post_commit(db, _inner_cb)
                        raise RuntimeError("savepoint abort")
                except RuntimeError:
                    pass
                await db.commit()
            assert ran == ["outer"]
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 3. pitr_ledger int32 ID bounds & resilient corrupt-file skipping --------


def test_pitr_ledger_rejects_out_of_int32_ids_and_skips_corrupt_entries(tmp_path: Path) -> None:
    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)

    # Max int32 is accepted; int32 + 1 is rejected for both user_id and company_id.
    ok_user = pitr_ledger.ErasureLedgerEntry(
        kind="user_erasure", user_id=2_147_483_647, keeps_name=False, erased_at=now
    )
    assert ok_user.user_id == 2_147_483_647
    ok_company = pitr_ledger.ErasureLedgerEntry(
        kind="company_purge", company_id=2_147_483_647, purged_at=now
    )
    assert ok_company.company_id == 2_147_483_647

    with pytest.raises(ValueError, match="int32"):
        pitr_ledger.ErasureLedgerEntry(
            kind="user_erasure", user_id=2_147_483_648, keeps_name=False, erased_at=now
        )
    with pytest.raises(ValueError, match="int32"):
        pitr_ledger.ErasureLedgerEntry(
            kind="company_purge", company_id=9_999_999_999_999, purged_at=now
        )

    # A corrupt ledger file with an out-of-range integer ID is skipped safely
    # while valid sibling entries are still returned and pruned cleanly.
    ledger_dir = tmp_path / "ledger-bounds"
    store = pitr_ledger.LocalErasureLedgerStore(ledger_dir, include_prefix=False)
    valid_key = asyncio.run(
        pitr_ledger.record_user_erasure(
            user_id=42, keeps_name=False, erased_at=now - timedelta(days=40), ledger_store=store
        )
    )
    assert valid_key is not None
    corrupt_key = "_erasure_ledger/user-9999999999999-20261223T120000000000Z-abcdef.json"
    corrupt_payload = json.dumps(
        {
            "kind": "user_erasure",
            "user_id": 9_999_999_999_999,
            "keeps_name": False,
            "erased_at": "2026-12-23T12:00:00Z",
        }
    ).encode("utf-8")
    store.put_sync(corrupt_key, corrupt_payload)

    entries = asyncio.run(pitr_ledger.read_entries(ledger_store=store))
    assert [(e.kind, e.user_id) for e in entries] == [("user_erasure", 42)]

    pruned = asyncio.run(
        pitr_ledger.prune_expired_entries(ledger_store=store, retention_days=35, now=now)
    )
    assert pruned == 1


# --- 4. pitr_scrub CLI installs SQLite savepoint support ---------------------


def test_pitr_scrub_cli_installs_sqlite_savepoint_support(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_ledger = tmp_path / "empty-ledger"
    empty_ledger.mkdir()
    installed_dialects: list[str] = []
    real_installer = install_sqlite_savepoint_support

    def _spy(engine: Any) -> None:
        installed_dialects.append(engine.dialect.name)
        real_installer(engine)

    monkeypatch.setattr(pitr_scrub, "install_sqlite_savepoint_support", _spy)
    rc = pitr_scrub.main(
        ["--dry-run", "--database-url", database_url, "--ledger-dir", str(empty_ledger)]
    )
    assert rc == 0
    assert installed_dialects == ["sqlite"]


# --- 5. has_books detects standalone PeriodLock rows -------------------------


def test_has_books_detects_standalone_period_lock(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari Periodelaas")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"], name="Laas AS")
    cid = int(company["id"])
    sessions = _sessions(client)

    async def _exercise() -> tuple[bool, bool, bool]:
        async with sessions() as db:
            before = await erasure.has_books(db, cid)
            db.add(
                PeriodLock(
                    company_id=cid,
                    year=2026,
                    month=1,
                    locked_at=utc_now(),
                    locked_by_user_id=kari_id,
                )
            )
            await db.flush()
            after_books = await erasure.has_books(db, cid)
            named = await erasure.is_named_by_records(db, kari_id)
            await db.rollback()
            return before, after_books, named

    before, after_books, named = _run(client, _exercise)
    assert before is False
    assert after_books is True
    assert named is True
