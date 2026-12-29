"""Regression tests for be-gdpr-closure-erasure Pass 3 audit fixes.

Covers:
1. ``closure.get_closed`` PostgreSQL int32 range guard (out-of-range ids return
   404 ``company_not_found`` without ever issuing an int4-overflowing query).
2. ``POST /api/v1/companies/slettede/{company_id}/gjenapne`` locking the caller's
   ``User`` row and re-verifying ``UserSession`` liveness and company 2FA under
   lock (blocking TOCTOU races against concurrent session revocation or MFA drop).
3. ``_erasure_checks.has_books`` treating standalone ``AmeldingReconciliation``
   rows (Skatteetaten A07 reconciliation reports) as statutory books.
4. ``erasure._settle_organizations`` savepoint retry on concurrent slug
   ``IntegrityError`` during placeholder organization settlement.
5. ``closure.purge_expired`` expunging purged ``Company`` instances from the
   caller session identity map.
6. ``pitr_ledger`` hardening: ``LocalErasureLedgerStore.get`` atomic symlink
   refusal (``O_NOFOLLOW``), ``R2ErasureLedgerStore.list_keys`` cycle detection
   and key deduplication, and negative ``retention_days`` fail-closed validation.
7. ``pitr_scrub`` ``--dry-run`` parity with ``--apply`` when both
   ``company_purge`` and ``user_erasure`` markers appear in the same ledger,
   plus CLI rejection of negative ``--retention-days``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding.models import AmeldingReconciliation
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.domain.identity import closure, erasure, pitr_ledger, pitr_scrub
from myntos.domain.identity.models import Organization, User, UserSession
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.storage.base import StorageError
from tests.conftest import PASSWORD, join_company, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit3@example.no"
OLA = "ola.audit3@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


# --- 1. closure.get_closed int32 bounds check --------------------------------


def test_get_closed_rejects_out_of_int32_range_without_hitting_db(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari Grense")
    kari_id = int(reg["user"]["id"])
    sessions = _sessions(client)

    # HTTP route must return 404 company_not_found for out-of-int32 and <=0 ids.
    for bad_id in (0, -1, 2_147_483_648, 99_999_999_999_999):
        resp = write(client, "POST", f"/api/v1/companies/slettede/{bad_id}/gjenapne")
        assert resp.status_code == 404, f"bad_id={bad_id}: {resp.text}"
        assert resp.json()["code"] == "company_not_found"

    # Direct service call must fail before executing any SQL statement.
    async def _verify_zero_sql() -> None:
        async with sessions() as db:
            executed: list[str] = []
            sync_engine = db.get_bind()

            def _record(_conn: Any, _cur: Any, stmt: str, *_a: Any, **_kw: Any) -> None:
                executed.append(stmt)

            sa.event.listen(sync_engine, "before_cursor_execute", _record)
            try:
                for bad_id in (0, -5, 2_147_483_648, 10**18):
                    with pytest.raises(CompanyNotFoundError):
                        await closure.get_closed(db, company_id=bad_id, user_id=kari_id)
            finally:
                sa.event.remove(sync_engine, "before_cursor_execute", _record)
            assert executed == []

    _run(client, _verify_zero_sql)


# --- 2. sletting.reopen_company locks user & verifies live session / 2FA -----


def test_reopen_company_refuses_revoked_session_and_enforces_2fa_under_lock(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Sikker")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="200.00").status_code == 201
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/sletting",
            json={"password": PASSWORD, "company_name": company["name"]},
        ).status_code
        == 200
    )

    sessions = _sessions(client)

    # Enable mandatory 2FA on the company -> current password-only session must be refused.
    async def _enable_2fa_policy() -> int:
        async with sessions() as db:
            db.add(
                CompanySecurityPolicy(
                    company_id=cid,
                    require_2fa_all=True,
                    require_2fa_accountants=True,
                )
            )
            sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == kari_id,
                    UserSession.revoked_at.is_(None),
                )
            )
            assert sess is not None
            await db.commit()
            return int(sess.id)

    session_id = _run(client, _enable_2fa_policy)

    blocked_2fa = write(client, "POST", f"/api/v1/companies/slettede/{cid}/gjenapne")
    assert blocked_2fa.status_code == 403, blocked_2fa.text
    assert blocked_2fa.json()["code"] == "two_factor_required"

    # Simulate a TOCTOU race where the session is revoked AFTER auth dependency
    # ran, by invoking the route handler directly with a pre-loaded session row
    # whose DB row has since been revoked.
    async def _invoke_with_revoked_session() -> None:
        from fastapi import HTTPException

        from myntos.api.v1.sletting import reopen_company as reopen_route

        async with sessions() as db:
            user_row = await db.get(User, kari_id)
            sess_row = await db.get(UserSession, session_id)
            assert user_row is not None and sess_row is not None
            # Revoke the session in a separate transaction so sess_row in hand is stale.
            async with sessions() as other_db:
                other_sess = await other_db.get(UserSession, session_id)
                assert other_sess is not None
                other_sess.revoked_at = utc_now()
                await other_db.commit()

            with pytest.raises(HTTPException) as exc_info:
                await reopen_route(cid, user=user_row, session=sess_row, db=db)
            assert exc_info.value.status_code == 401
            await db.rollback()

        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is not None

    _run(client, _invoke_with_revoked_session)


# --- 3. has_books detects standalone AmeldingReconciliation ------------------


def test_has_books_detects_standalone_amelding_reconciliation(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari A07")
    company = create_company(client, reg["memberships"][0]["organization_id"], name="A07 AS")
    cid = int(company["id"])
    sessions = _sessions(client)

    async def _exercise() -> tuple[bool, bool]:
        async with sessions() as db:
            before = await erasure.has_books(db, cid)
            db.add(
                AmeldingReconciliation(
                    company_id=cid,
                    year=2026,
                    month_from=1,
                    month_to=2,
                    a07_reference="A07-2026-01",
                    a07_gross=Decimal("50000.00"),
                    ledger_5000=Decimal("50000.00"),
                )
            )
            await db.flush()
            after = await erasure.has_books(db, cid)
            await db.rollback()
            return before, after

    before, after = _run(client, _exercise)
    assert before is False
    assert after is True


# --- 4. _settle_organizations retries on concurrent slug IntegrityError ------


def test_settle_organizations_retries_on_concurrent_slug_collision(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = register(client, KARI, full_name="Kari Kollisjon")
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id)
    cid = int(company["id"])
    join_company(client, cid, email=OLA, role="owner", full_name="Ola Medeier")
    sessions = _sessions(client)

    async def _exercise() -> tuple[str, str, bool]:
        async with sessions() as db:
            # Create an unrelated org that already holds the colliding base slug.
            taken_slug = f"konto-{org_id}"
            db.add(Organization(name="Taken", slug=taken_slug, name_is_placeholder=False))
            await db.commit()

        # Force the first _unique_slug call to return the colliding slug to simulate
        # a concurrent signup claiming the slug between SELECT and FLUSH.
        from myntos.domain.identity.service import _unique_slug as real_unique_slug

        calls = {"n": 0}

        async def _flaky_unique_slug(db: AsyncSession, name: str) -> str:
            calls["n"] += 1
            if calls["n"] == 1:
                return f"konto-{org_id}"
            return await real_unique_slug(db, name)

        monkeypatch.setattr(erasure, "_unique_slug", _flaky_unique_slug)

        async with sessions() as db:
            # Remove Kari's OrgMembership so org has 0 members + 1 company (triggers rename).
            await db.execute(
                sa.text("DELETE FROM organization_membership WHERE organization_id = :oid"),
                {"oid": org_id},
            )
            await erasure._settle_organizations(db, [org_id])
            await db.commit()

        async with sessions() as db:
            org = await db.get(Organization, org_id)
            assert org is not None
            return org.name, org.slug, org.name_is_placeholder

    name, slug, is_placeholder = _run(client, _exercise)
    assert name == f"Konto {org_id}"
    assert slug.startswith(f"konto-{org_id}-")
    assert is_placeholder is False


# --- 5. closure.purge_expired expunges purged Company from session -----------


def test_purge_expired_expunges_deleted_company_from_session(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari Expunge")
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="100.00").status_code == 201
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"password": PASSWORD, "company_name": company["name"]},
    )
    assert closed.status_code == 200
    sessions = _sessions(client)
    storage = _storage(client)

    async def _exercise() -> bool:
        async with sessions() as db:
            purged = await closure.purge_expired(
                db, storage, today=utc_now().date() + timedelta(days=365 * 7)
            )
            assert purged == [cid]
            # Session identity map must not retain the deleted Company instance.
            return any(
                isinstance(obj, Company) and obj.id == cid for obj in db.identity_map.values()
            )

    still_in_map = _run(client, _exercise)
    assert still_in_map is False


# --- 6. pitr_ledger symlink refusal, R2 cycle guard, negative retention ------


def test_local_ledger_store_get_refuses_symlinks_and_non_regular_files(tmp_path: Path) -> None:
    ledger_dir = tmp_path / "ledger"
    ledger_dir.mkdir()
    secret = tmp_path / "secret.json"
    entry = pitr_ledger.ErasureLedgerEntry(
        kind="user_erasure",
        user_id=55,
        keeps_name=False,
        erased_at=datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC),
    )
    secret.write_bytes(entry.to_bytes())
    key = entry.build_key()
    filename = key[len(pitr_ledger.LEDGER_PREFIX) :]
    (ledger_dir / filename).symlink_to(secret)

    store = pitr_ledger.LocalErasureLedgerStore(ledger_dir, include_prefix=False)
    assert asyncio.run(store.list_keys()) == []
    assert asyncio.run(store.get(key)) is None

    # A directory matching a valid ledger filename must also be ignored safely.
    dir_entry = pitr_ledger.ErasureLedgerEntry(
        kind="company_purge",
        company_id=56,
        purged_at=datetime(2026, 12, 23, 12, 0, 1, tzinfo=UTC),
    )
    dir_key = dir_entry.build_key()
    (ledger_dir / dir_key[len(pitr_ledger.LEDGER_PREFIX) :]).mkdir()
    assert asyncio.run(store.get(dir_key)) is None


def test_r2_ledger_list_keys_stops_on_repeated_token_and_deduplicates() -> None:
    calls = {"cycle": 0}

    def cycle_handler(_request: httpx.Request) -> httpx.Response:
        calls["cycle"] += 1
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<IsTruncated>TRUE</IsTruncated>"
            "<NextContinuationToken>stuck-token</NextContinuationToken>"
            "<Contents><Key>_erasure_ledger/user-1-20261223T120000000000Z-abcdef.json</Key></Contents>"
            "</ListBucketResult>"
        )
        return httpx.Response(200, content=xml.encode("utf-8"))

    cycle_store = pitr_ledger.R2ErasureLedgerStore(
        access_key_id="AKIA",
        secret_access_key="SECRET",
        bucket="myntos-eu",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(cycle_handler)),
    )

    async def _check_cycle() -> None:
        try:
            with pytest.raises(StorageError, match="continuation token"):
                await cycle_store.list_keys()
        finally:
            await cycle_store.aclose()

    asyncio.run(_check_cycle())
    assert calls["cycle"] == 2  # Fails immediately on the first repeated token

    # Overlapping key across 2 pages must be deduplicated cleanly.
    page_num = {"n": 0}
    dup_key = "_erasure_ledger/user-2-20261223T120000000000Z-abcdef.json"

    def overlap_handler(_request: httpx.Request) -> httpx.Response:
        page_num["n"] += 1
        if page_num["n"] == 1:
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                "<IsTruncated>True</IsTruncated>"
                "<NextContinuationToken>p2</NextContinuationToken>"
                f"<Contents><Key>{dup_key}</Key></Contents>"
                "</ListBucketResult>"
            )
        else:
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                "<IsTruncated>False</IsTruncated>"
                f"<Contents><Key>{dup_key}</Key></Contents>"
                "</ListBucketResult>"
            )
        return httpx.Response(200, content=xml.encode("utf-8"))

    dedup_store = pitr_ledger.R2ErasureLedgerStore(
        access_key_id="AKIA",
        secret_access_key="SECRET",
        bucket="myntos-eu",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(overlap_handler)),
    )

    async def _check_dedup() -> list[str]:
        try:
            return await dedup_store.list_keys()
        finally:
            await dedup_store.aclose()

    assert asyncio.run(_check_dedup()) == [dup_key]


def test_ledger_rejects_negative_retention_days(tmp_path: Path) -> None:
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger", include_prefix=False)
    with pytest.raises(ValueError, match="non-negative"):
        asyncio.run(pitr_ledger.read_entries(ledger_store=store, retention_days=-1))
    with pytest.raises(ValueError, match="non-negative"):
        asyncio.run(pitr_ledger.prune_expired_entries(ledger_store=store, retention_days=-5))
    with pytest.raises(SystemExit) as exc_info:
        pitr_scrub.main(["--dry-run", "--retention-days", "-1"])
    assert exc_info.value.code == 2


# --- 7. pitr_scrub --dry-run predicts actions matching --apply ---------------


def test_pitr_scrub_dry_run_accounts_for_companies_scheduled_for_purge(
    client: TestClient, tmp_path: Path
) -> None:
    # User 1 (Kari): active sole owner of Company A (with voucher), both in ledger.
    reg1 = register(client, KARI, full_name="Kari DryRun Aktiv")
    kari_id = int(reg1["user"]["id"])
    comp_a = create_company(client, reg1["memberships"][0]["organization_id"], orgnr="984851006")
    cid_a = int(comp_a["id"])
    assert record(client, cid_a, type_code="varekjop", gross_amount="150.00").status_code == 201

    # User 2 (Ola): already tombstoned, named ONLY by a voucher in Company B (also in ledger).
    write(client, "POST", "/api/v1/auth/logout")
    reg2 = register(client, OLA, full_name="Ola DryRun Gravstein")
    ola_id = int(reg2["user"]["id"])
    comp_b = create_company(client, reg2["memberships"][0]["organization_id"], orgnr="923609016")
    cid_b = int(comp_b["id"])
    assert record(client, cid_b, type_code="varekjop", gross_amount="150.00").status_code == 201
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid_b}/sletting",
            json={"password": PASSWORD, "company_name": comp_b["name"]},
        ).status_code
        == 200
    )
    assert (
        write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD}).status_code
        == 204
    )

    sessions = _sessions(client)
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger-dryrun", include_prefix=False)

    async def _exercise() -> None:
        await pitr_ledger.record_company_purge(company_id=cid_a, ledger_store=store)
        await pitr_ledger.record_company_purge(company_id=cid_b, ledger_store=store)
        await pitr_ledger.record_user_erasure(user_id=kari_id, keeps_name=False, ledger_store=store)
        await pitr_ledger.record_user_erasure(user_id=ola_id, keeps_name=True, ledger_store=store)

        dry = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=False)
        assert {(a.kind, a.target_id, a.action) for a in dry.actions} == {
            ("company_purge", cid_a, "would_purge_company"),
            ("company_purge", cid_b, "would_purge_company"),
            ("user_erasure", kari_id, "would_erase_user"),
            ("user_erasure", ola_id, "would_delete_tombstone"),
        }

        applied = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert {(a.kind, a.target_id, a.action) for a in applied.actions} == {
            ("company_purge", cid_a, "purged_company"),
            ("company_purge", cid_b, "purged_company"),
            ("user_erasure", kari_id, "erased_user"),
            ("user_erasure", ola_id, "deleted_tombstone"),
        }

    _run(client, _exercise)
