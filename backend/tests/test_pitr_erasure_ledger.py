"""Tests for the Neon PITR GDPR-erasure ledger and restore-scrub workflow.

Covers:
- Strict zero-PII serialization and key grammar validation.
- External storage under ``ERASURE_LEDGER_DIR``, ``LocalDocumentStorage``
  (graceful no-op in tests, active outside tests), and ``R2ErasureLedgerStore``
  (SigV4 PUT / ListObjectsV2 pagination / GET / DELETE + optional AES-256-GCM).
- Post-commit hook behavior in ``erasure.erase_account`` (writes only on commit,
  discards on rollback, handles both outright deletion and tombstones) and
  ``closure.purge_expired``.
- Failure resilience: a broken ledger backend logs a static zero-PII ``ERROR``
  and never aborts erasure or retention purge.
- Retention pruning (35-day default).
- End-to-end simulated PITR database restore + idempotent ``pitr_scrub``
  (``--dry-run`` / ``--apply``) for deleted users, tombstones, dirty tombstones,
  blocked-by-rolled-back-transfer users, purged companies, and CLI zero-PII output.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.identity import closure, erasure, pitr_ledger, pitr_scrub
from myntos.domain.identity.models import (
    CompanyMembership,
    User,
    UserIdentity,
    UserSession,
)
from myntos.domain.ledger.models import Company
from myntos.storage.base import StorageError
from myntos.storage.crypto import is_encrypted_blob, resolve_storage_cipher
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.r2 import R2DocumentStorage
from tests.conftest import PASSWORD, join_company, register, write
from tests.test_cashflow_api import PDF_BYTES, create_company, record, upload

KARI = "kari.pitr@example.no"
OLA = "ola.pitr@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run_on_portal(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


def _sqlite_path(database_url: str) -> Path:
    prefix = "sqlite+aiosqlite:///"
    assert database_url.startswith(prefix), database_url
    return Path(database_url[len(prefix) :])


def _make_sqlite_sessions(db_path: Path) -> tuple[Any, Any]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- Entry model & key grammar ----------------------------------------------


def test_ledger_entry_is_strictly_zero_pii_and_validates_inputs() -> None:
    now = datetime(2026, 12, 23, 19, 30, 15, 123456, tzinfo=UTC)
    user_entry = pitr_ledger.ErasureLedgerEntry(
        kind="user_erasure",
        user_id=42,
        keeps_name=True,
        erased_at=now,
    )
    user_raw = user_entry.to_bytes()
    assert json.loads(user_raw) == {
        "kind": "user_erasure",
        "user_id": 42,
        "keeps_name": True,
        "erased_at": "2026-12-23T19:30:15.123456Z",
    }
    assert pitr_ledger.ErasureLedgerEntry.from_bytes(user_raw) == user_entry
    assert pitr_ledger.LEDGER_KEY_PATTERN.match(user_entry.build_key())

    company_entry = pitr_ledger.ErasureLedgerEntry(
        kind="company_purge",
        company_id=7,
        purged_at=now,
    )
    company_raw = company_entry.to_bytes()
    assert json.loads(company_raw) == {
        "kind": "company_purge",
        "company_id": 7,
        "purged_at": "2026-12-23T19:30:15.123456Z",
    }
    assert pitr_ledger.ErasureLedgerEntry.from_bytes(company_raw) == company_entry
    assert pitr_ledger.LEDGER_KEY_PATTERN.match(company_entry.build_key())

    # Unexpected extra fields in a JSON payload are ignored on parse.
    noisy = json.dumps(
        {
            "kind": "company_purge",
            "company_id": 9,
            "purged_at": "2026-12-23T19:30:15Z",
            "email": "should-never-exist@example.no",
        }
    ).encode()
    parsed = pitr_ledger.ErasureLedgerEntry.from_bytes(noisy)
    assert parsed.company_id == 9
    assert "email" not in parsed.to_json_dict()

    # Invalid inputs and traversal keys are refused.
    with pytest.raises(ValueError):
        pitr_ledger.ErasureLedgerEntry(
            kind="user_erasure", user_id=0, keeps_name=False, erased_at=now
        )
    with pytest.raises(ValueError):
        pitr_ledger.ErasureLedgerEntry(
            kind="user_erasure", user_id=True, keeps_name=False, erased_at=now
        )
    with pytest.raises(ValueError):
        pitr_ledger.ErasureLedgerEntry(kind="company_purge", company_id=1, purged_at=now, user_id=2)
    for bad_key in (
        "../secret.json",
        "2026/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.pdf",
        "_erasure_ledger/../escape.json",
        "_erasure_ledger/user-abc-20261223T000000000000Z.json",
    ):
        with pytest.raises(pitr_ledger.InvalidLedgerKeyError):
            pitr_ledger.validate_ledger_key(bad_key)


# --- Local directory, test-mode no-op, and R2 store -------------------------


def test_resolve_ledger_store_respects_test_noop_and_explicit_dir(tmp_path: Path) -> None:
    storage_root = tmp_path / "bilag"
    local_storage = LocalDocumentStorage(storage_root)

    # In test mode without ERASURE_LEDGER_DIR -> graceful no-op.
    test_cfg = Settings(environment="test", erasure_ledger_dir=None)
    store, _ = pitr_ledger.resolve_ledger_store(storage=local_storage, settings=test_cfg)
    assert store is None
    assert pitr_ledger.is_ledger_configured(test_cfg) is False

    # With explicit ERASURE_LEDGER_DIR -> active even in test mode.
    ledger_dir = tmp_path / "ledger"
    test_with_dir = Settings(environment="test", erasure_ledger_dir=ledger_dir)
    store, _ = pitr_ledger.resolve_ledger_store(storage=local_storage, settings=test_with_dir)
    assert isinstance(store, pitr_ledger.LocalErasureLedgerStore)
    assert store.directory == ledger_dir
    assert pitr_ledger.is_ledger_configured(test_with_dir) is True

    # Outside test mode with LocalDocumentStorage -> _erasure_ledger/ under storage root.
    dev_cfg = Settings(environment="development", erasure_ledger_dir=None)
    store, _ = pitr_ledger.resolve_ledger_store(storage=local_storage, settings=dev_cfg)
    assert isinstance(store, pitr_ledger.LocalErasureLedgerStore)
    assert store.directory == storage_root / "_erasure_ledger"


def test_r2_erasure_ledger_store_put_list_get_delete_and_encryption() -> None:
    objects: dict[str, bytes] = {}
    list_calls: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization", "").startswith("AWS4-HMAC-SHA256 ")
        bucket_prefix = "/myntos-eu/"
        assert request.url.path.startswith("/myntos-eu")
        if request.method == "GET" and request.url.path == "/myntos-eu":
            params = parse_qs(request.url.query.decode("ascii"))
            list_calls.append(params)
            assert params.get("list-type") == ["2"]
            assert params.get("prefix") == ["_erasure_ledger/"]
            all_keys = sorted(k for k in objects if k.startswith("_erasure_ledger/"))
            # Paginate 1 key per page to prove continuation token handling.
            start = int(params.get("continuation-token", ["0"])[0])
            page_keys = all_keys[start : start + 1]
            truncated = start + 1 < len(all_keys)
            contents = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in page_keys)
            next_tok = (
                f"<NextContinuationToken>{start + 1}</NextContinuationToken>" if truncated else ""
            )
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>"
                f"{next_tok}{contents}</ListBucketResult>"
            )
            return httpx.Response(200, content=xml.encode("utf-8"))

        assert request.url.path.startswith(bucket_prefix)
        key = request.url.path[len(bucket_prefix) :]
        if request.method == "PUT":
            objects[key] = request.content
            return httpx.Response(200)
        if request.method == "GET":
            if key not in objects:
                return httpx.Response(404)
            return httpx.Response(200, content=objects[key])
        if request.method == "DELETE":
            objects.pop(key, None)
            return httpx.Response(204)
        raise AssertionError(f"unexpected {request.method} {request.url}")

    cipher = resolve_storage_cipher(
        Settings(environment="test", storage_encryption_key=Fernet.generate_key().decode())
    )
    assert cipher is not None
    r2_storage = R2DocumentStorage(
        access_key_id="AKIA",
        secret_access_key="SECRET",
        bucket="myntos-eu",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        cipher=cipher,
    )

    async def exercise() -> None:
        try:
            now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
            old_ts = now - timedelta(days=40)
            recent_ts = now - timedelta(days=5)

            k1 = await pitr_ledger.record_user_erasure(
                user_id=101, keeps_name=False, erased_at=old_ts, storage=r2_storage
            )
            k2 = await pitr_ledger.record_company_purge(
                company_id=202, purged_at=recent_ts, storage=r2_storage
            )
            assert k1 is not None and k1.startswith("_erasure_ledger/user-101-")
            assert k2 is not None and k2.startswith("_erasure_ledger/company-202-")
            # Cipher encrypted the wire payload in R2.
            assert is_encrypted_blob(objects[k1])
            assert is_encrypted_blob(objects[k2])

            all_entries = await pitr_ledger.read_entries(storage=r2_storage)
            assert [e.kind for e in all_entries] == ["user_erasure", "company_purge"]
            assert len(list_calls) == 2  # paginated across 2 pages

            active_entries = await pitr_ledger.read_entries(
                storage=r2_storage, retention_days=35, now=now
            )
            assert len(active_entries) == 1
            assert active_entries[0].company_id == 202

            pruned = await pitr_ledger.prune_expired_entries(
                storage=r2_storage, retention_days=35, now=now
            )
            assert pruned == 1
            assert k1 not in objects
            assert k2 in objects
        finally:
            await r2_storage.aclose()

    asyncio.run(exercise())


# --- Post-commit hooks, rollback safety, and failure resilience -------------


def test_erase_account_post_commit_hook_and_rollback_safety(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_dir = tmp_path / "erasure-ledger"
    monkeypatch.setenv("ERASURE_LEDGER_DIR", str(ledger_dir))
    get_settings.cache_clear()
    try:
        reg = register(client, KARI, full_name="Kari Hemmelig")
        user_id = int(reg["user"]["id"])
        sessions = _sessions(client)

        async def test_rollback_then_commit() -> None:
            # 1. Rollback after erase_account must NOT write to the external ledger.
            async with sessions() as db:
                user = await db.scalar(select(User).where(User.id == user_id))
                assert user is not None
                await erasure.erase_account(db, user, storage=_storage(client))
                await db.rollback()

            assert await pitr_ledger.read_entries() == []

            # 2. Commit after erase_account writes exactly one zero-PII ledger entry.
            async with sessions() as db:
                user = await db.scalar(select(User).where(User.id == user_id))
                assert user is not None
                await erasure.erase_account(db, user, storage=_storage(client))
                await db.commit()

            entries = await pitr_ledger.read_entries()
            assert len(entries) == 1
            assert entries[0].kind == "user_erasure"
            assert entries[0].user_id == user_id
            assert entries[0].keeps_name is False

        _run_on_portal(client, test_rollback_then_commit)

        # Raw JSON files on disk must contain ZERO PII.
        files = list(ledger_dir.glob("*.json"))
        assert len(files) == 1
        raw_text = files[0].read_text("utf-8")
        assert KARI not in raw_text
        assert "Kari" not in raw_text
        assert "Hemmelig" not in raw_text
    finally:
        get_settings.cache_clear()


def test_ledger_failure_logs_static_zero_pii_error_and_never_aborts_erasure_or_purge(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FailingStore:
        async def put(self, key: str, payload: bytes) -> None:
            del key, payload
            raise StorageError("disk full for kari.pitr@example.no")

        async def get(self, key: str) -> bytes | None:
            del key
            return None

        async def list_keys(self) -> list[str]:
            return []

        async def delete(self, key: str) -> None:
            del key

    monkeypatch.setattr(
        pitr_ledger,
        "resolve_ledger_store",
        lambda **kwargs: (FailingStore(), False),
    )

    reg = register(client, KARI, full_name="Kari Feiltest")
    user_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    company_id = int(company["id"])
    # Put a voucher in the company, close it, then purge it.
    res = record(client, company_id, type_code="salg_hoy_sats", gross_amount="1250.00")
    assert res.status_code == 201, res.text
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/sletting",
        json={"password": PASSWORD, "company_name": company["name"]},
    )
    assert closed.status_code == 200, closed.text

    sessions = _sessions(client)
    caplog.clear()
    caplog.set_level(logging.ERROR, logger="myntos.domain.identity.pitr_ledger")

    async def exercise() -> None:
        # 1. Account erasure still succeeds even when the ledger fails.
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.id == user_id))
            assert user is not None
            await erasure.erase_account(db, user, storage=_storage(client))
            await db.commit()
        async with sessions() as db:
            tombstone = await db.scalar(select(User).where(User.id == user_id))
            assert tombstone is not None and tombstone.deleted_at is not None

        # 2. Retention purge still succeeds even when the ledger fails.
        async with sessions() as db:
            purged = await closure.purge_expired(
                db,
                _storage(client),
                today=utc_now().date() + timedelta(days=365 * 7),
            )
            assert purged == [company_id]
        async with sessions() as db:
            assert await db.scalar(select(Company).where(Company.id == company_id)) is None

    _run_on_portal(client, exercise)

    error_records = [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR and r.name == "myntos.domain.identity.pitr_ledger"
    ]
    assert len(error_records) == 2
    templates = {r.msg for r in error_records}
    assert templates == {
        "Failed to record PITR erasure ledger entry for user erasure",
        "Failed to record PITR erasure ledger entry for company purge",
    }
    for rec in error_records:
        assert rec.args == ()
        assert KARI not in rec.getMessage()
        assert "Kari" not in rec.getMessage()
        assert company["name"] not in rec.getMessage()


# --- End-to-end PITR restore scrub (users, tombstones, blocked, companies) --


def test_pitr_scrub_replays_erased_user_and_tombstone_idempotently(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_dir = tmp_path / "pitr-ledger"
    monkeypatch.setenv("ERASURE_LEDGER_DIR", str(ledger_dir))
    get_settings.cache_clear()
    try:
        # User A: no retained records -> outright deletion (keeps_name=False).
        reg_a = register(client, KARI, full_name="Kari Uten Bilag")
        user_a_id = int(reg_a["user"]["id"])

        # User B: co-owner of a company with a voucher -> tombstone (keeps_name=True).
        reg_b = register(client, OLA, full_name="Ola Med Bilag")
        user_b_id = int(reg_b["user"]["id"])
        company = create_company(client, reg_b["memberships"][0]["organization_id"])
        company_id = int(company["id"])
        # Add a third co-owner so Ola can erase cleanly.
        join_company(client, company_id, email="per.pitr@example.no", role="owner")
        # Sign back in as Ola and post a voucher so Ola is named by retained books.
        write(client, "POST", "/api/v1/auth/logout")
        assert (
            write(
                client, "POST", "/api/v1/auth/login", json={"email": OLA, "password": PASSWORD}
            ).status_code
            == 200
        )
        assert (
            record(
                client, company_id, type_code="salg_hoy_sats", gross_amount="1250.00"
            ).status_code
            == 201
        )

        # Snapshot SQLite DB BEFORE erasures (simulating a Neon PITR restore point).
        src_db = _sqlite_path(database_url)
        restored_db = tmp_path / "restored.sqlite3"
        shutil.copy2(src_db, restored_db)

        # Erase Ola via HTTP endpoint and Kari via erasure service -> both recorded in ledger.
        resp_b = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
        assert resp_b.status_code == 204, resp_b.text

        sessions = _sessions(client)

        async def erase_a() -> None:
            async with sessions() as db:
                u = await db.scalar(select(User).where(User.id == user_a_id))
                assert u is not None
                await erasure.erase_account(db, u, storage=_storage(client))
                await db.commit()

        _run_on_portal(client, erase_a)

        entries = asyncio.run(pitr_ledger.read_entries())
        assert {(e.kind, e.user_id, e.keeps_name) for e in entries} == {
            ("user_erasure", user_a_id, False),
            ("user_erasure", user_b_id, True),
        }

        # Now run pitr_scrub against the RESTORED pre-erasure database!
        async def scrub_restored() -> None:
            engine, restored_sessions = _make_sqlite_sessions(restored_db)
            store = pitr_ledger.LocalErasureLedgerStore(ledger_dir, include_prefix=False)
            try:
                # 1. Dry-run reports both resurrected accounts without modifying DB.
                dry = await pitr_scrub.scrub_database(
                    restored_sessions, ledger_store=store, apply=False
                )
                assert dry.applied is False
                assert dry.resurrected_count == 2
                assert {(a.target_id, a.action) for a in dry.actions} == {
                    (user_a_id, "would_erase_user"),
                    (user_b_id, "would_erase_user"),
                }
                async with restored_sessions() as db:
                    assert await db.scalar(select(User).where(User.id == user_a_id)) is not None
                    ola = await db.scalar(select(User).where(User.id == user_b_id))
                    assert ola is not None and ola.deleted_at is None and ola.email == OLA

                # 2. Apply replays clean erasure (user A deleted, user B tombstoned).
                applied = await pitr_scrub.scrub_database(
                    restored_sessions, ledger_store=store, apply=True
                )
                assert applied.applied is True
                assert {(a.target_id, a.action) for a in applied.actions} == {
                    (user_a_id, "erased_user"),
                    (user_b_id, "erased_user"),
                }
                async with restored_sessions() as db:
                    assert await db.scalar(select(User).where(User.id == user_a_id)) is None
                    assert (
                        await db.scalar(select(UserSession).where(UserSession.user_id == user_a_id))
                        is None
                    )
                    ola = await db.scalar(select(User).where(User.id == user_b_id))
                    assert ola is not None
                    assert ola.deleted_at is not None
                    assert ola.email == erasure.TOMBSTONE_EMAIL.format(id=user_b_id)
                    assert ola.password_hash is None
                    assert ola.is_active is False
                    assert ola.full_name == "Ola Med Bilag"
                    assert (
                        await db.scalar(select(UserSession).where(UserSession.user_id == user_b_id))
                        is None
                    )
                    assert (
                        await db.scalar(
                            select(CompanyMembership).where(CompanyMembership.user_id == user_b_id)
                        )
                        is None
                    )

                # 3. Re-running dry-run and apply is strictly idempotent (0 actions).
                second_dry = await pitr_scrub.scrub_database(
                    restored_sessions, ledger_store=store, apply=False
                )
                assert second_dry.resurrected_count == 0
                second_apply = await pitr_scrub.scrub_database(
                    restored_sessions, ledger_store=store, apply=True
                )
                assert second_apply.resurrected_count == 0
            finally:
                await engine.dispose()

        asyncio.run(scrub_restored())
    finally:
        get_settings.cache_clear()


def test_pitr_scrub_handles_dirty_tombstone_and_blocked_user_from_rolled_back_transfer(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
) -> None:
    # Kari is sole owner of a company with a voucher (so live plan_erasure is blocked,
    # simulating an ownership transfer that happened after the PITR restore point).
    reg = register(client, KARI, full_name="Kari Aleneeier")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    assert (
        record(
            client, int(company["id"]), type_code="salg_hoy_sats", gross_amount="1250.00"
        ).status_code
        == 201
    )

    # Ola is already a tombstone but has a leftover session + identity row (dirty tombstone).
    reg_ola = register(client, OLA, full_name="Ola Skitten Gravstein")
    ola_id = int(reg_ola["user"]["id"])
    company_ola = create_company(client, reg_ola["memberships"][0]["organization_id"])
    assert (
        record(
            client, int(company_ola["id"]), type_code="salg_hoy_sats", gross_amount="500.00"
        ).status_code
        == 201
    )

    restored_db = tmp_path / "restored-edge.sqlite3"
    shutil.copy2(_sqlite_path(database_url), restored_db)

    ledger_dir = tmp_path / "ledger-edge"
    store = pitr_ledger.LocalErasureLedgerStore(ledger_dir, include_prefix=False)

    async def exercise() -> None:
        engine, restored_sessions = _make_sqlite_sessions(restored_db)
        try:
            # Make Ola a dirty tombstone (deleted_at set, but real email + session + identity left).
            async with restored_sessions() as db:
                ola = await db.scalar(select(User).where(User.id == ola_id))
                assert ola is not None
                ola.deleted_at = utc_now() - timedelta(hours=2)
                db.add(
                    UserIdentity(
                        user_id=ola_id,
                        provider="google",
                        subject="sub-ola-123",
                        email_at_provider=OLA,
                    )
                )
                await db.commit()

            await pitr_ledger.record_user_erasure(
                user_id=kari_id, keeps_name=True, ledger_store=store
            )
            await pitr_ledger.record_user_erasure(
                user_id=ola_id, keeps_name=True, ledger_store=store
            )

            dry = await pitr_scrub.scrub_database(
                restored_sessions, ledger_store=store, apply=False
            )
            assert {(a.target_id, a.action) for a in dry.actions} == {
                (kari_id, "would_tombstone_blocked_user"),
                (ola_id, "would_strip_tombstone"),
            }

            applied = await pitr_scrub.scrub_database(
                restored_sessions, ledger_store=store, apply=True
            )
            assert {(a.target_id, a.action) for a in applied.actions} == {
                (kari_id, "tombstoned_blocked_user"),
                (ola_id, "stripped_tombstone"),
            }

            async with restored_sessions() as db:
                for uid in (kari_id, ola_id):
                    u = await db.scalar(select(User).where(User.id == uid))
                    assert u is not None
                    assert u.deleted_at is not None
                    assert u.email == erasure.TOMBSTONE_EMAIL.format(id=uid)
                    assert u.password_hash is None
                    assert u.is_active is False
                    assert (
                        await db.scalar(select(UserSession).where(UserSession.user_id == uid))
                        is None
                    )
                    assert (
                        await db.scalar(select(UserIdentity).where(UserIdentity.user_id == uid))
                        is None
                    )
                    assert (
                        await db.scalar(
                            select(CompanyMembership).where(CompanyMembership.user_id == uid)
                        )
                        is None
                    )
                # Statutory company books remain intact!
                assert (
                    await db.scalar(select(Company).where(Company.id == int(company["id"])))
                    is not None
                )

            # Idempotent on re-run.
            after = await pitr_scrub.scrub_database(
                restored_sessions, ledger_store=store, apply=False
            )
            assert after.resurrected_count == 0
        finally:
            await engine.dispose()

    asyncio.run(exercise())


def test_pitr_scrub_purges_resurrected_company_files_and_prunes_tombstone_via_cli(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ledger_dir = tmp_path / "pitr-company-ledger"
    monkeypatch.setenv("ERASURE_LEDGER_DIR", str(ledger_dir))
    get_settings.cache_clear()
    try:
        reg = register(client, KARI, full_name="Kari Selskapsslett")
        user_id = int(reg["user"]["id"])
        company = create_company(client, reg["memberships"][0]["organization_id"])
        company_id = int(company["id"])
        entry = record(client, company_id, type_code="salg_hoy_sats", gross_amount="1250.00")
        assert entry.status_code == 201, entry.text
        tx_id = entry.json()["id"]
        att = upload(client, company_id, tx_id, PDF_BYTES, "kvittering.pdf")
        assert att.status_code == 201, att.text

        # Close company for 5-year retention and erase user (becomes tombstone).
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{company_id}/sletting",
                json={"password": PASSWORD, "company_name": company["name"]},
            ).status_code
            == 200
        )
        assert (
            write(
                client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD}
            ).status_code
            == 204
        )

        # Snapshot DB + storage BEFORE the company retention purge (simulated PITR point).
        restored_db = tmp_path / "restored-company.sqlite3"
        shutil.copy2(_sqlite_path(database_url), restored_db)
        restored_storage_dir = tmp_path / "restored-storage"
        shutil.copytree(_storage(client)._root, restored_storage_dir)

        # Run retention purge on live DB -> records company_purge in ledger.
        sessions = _sessions(client)

        async def do_purge() -> None:
            async with sessions() as db:
                purged = await closure.purge_expired(
                    db,
                    _storage(client),
                    today=utc_now().date() + timedelta(days=365 * 7),
                )
                assert purged == [company_id]

        _run_on_portal(client, do_purge)

        # Point storage at restored_storage_dir and invoke CLI main()!
        monkeypatch.setattr(
            pitr_scrub,
            "get_storage",
            lambda: LocalDocumentStorage(restored_storage_dir),
        )
        restored_url = f"sqlite+aiosqlite:///{restored_db}"

        rc_dry = pitr_scrub.main(
            ["--dry-run", "--database-url", restored_url, "--ledger-dir", str(ledger_dir)]
        )
        assert rc_dry == 0
        dry_out = capsys.readouterr().out
        assert "DRY-RUN" in dry_out
        assert f"company_purge id={company_id}" in dry_out
        assert KARI not in dry_out
        assert "Kari" not in dry_out
        assert company["name"] not in dry_out
        assert company["orgnr"] not in dry_out

        rc_apply = pitr_scrub.main(
            ["--apply", "--database-url", restored_url, "--ledger-dir", str(ledger_dir)]
        )
        assert rc_apply == 0
        apply_out = capsys.readouterr().out
        assert "APPLY" in apply_out
        assert f"[purged_company] company_purge id={company_id}" in apply_out
        assert f"[deleted_tombstone] user_erasure id={user_id}" in apply_out
        assert KARI not in apply_out
        assert company["name"] not in apply_out

        # Verify restored DB has neither company nor orphaned tombstone, and bilag PDF is gone.
        async def verify_clean() -> None:
            engine, restored_sessions = _make_sqlite_sessions(restored_db)
            try:
                async with restored_sessions() as db:
                    assert await db.scalar(select(Company).where(Company.id == company_id)) is None
                    assert await db.scalar(select(User).where(User.id == user_id)) is None
            finally:
                await engine.dispose()

        asyncio.run(verify_clean())
        remaining_pdfs = list(restored_storage_dir.rglob("*.pdf"))
        assert remaining_pdfs == []
    finally:
        get_settings.cache_clear()
