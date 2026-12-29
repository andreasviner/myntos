"""Regression tests for be-gdpr-closure-erasure Pass 4 audit fixes.

Covers:
1. ``pitr_scrub`` CLI failing closed (exit code 2 + stderr error, never silently
   reporting 0 resurrected entries) when ``--ledger-dir`` is missing or not a
   directory, when ``ERASURE_LEDGER_DIR`` is not a directory, when document
   storage fails to initialize without an explicit ledger directory, or when no
   external erasure ledger store is configured.
2. ``pitr_scrub`` clearing ``get_storage``'s cache after closing a cached
   ``R2DocumentStorage`` client so subsequent calls never receive a closed pool.
3. ``pitr_ledger.R2ErasureLedgerStore._send`` percent-encoding the wire URL path
   with ``canonical_path`` to match SigV4 signing (parity with ``R2DocumentStorage``).
4. ``closure.close_company`` revoking active ``BankPaymentFeeAgreement`` consent
   (while preserving ``billing_email`` and fee snapshot metadata for accrued
   unbilled fees) so reopening closed books requires explicit re-acceptance.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.errors import OpenBankingFeeAgreementRequiredError
from myntos.domain.bank.payment_models import BankPaymentFeeAgreement
from myntos.domain.identity import closure, pitr_ledger, pitr_scrub
from myntos.domain.ledger.models import Company
from myntos.integrations.ztl_service.gating import (
    PSD2_FEE_TERMS_VERSION,
    require_payment_fee_agreement,
)
from myntos.storage import StorageNotConfiguredError
from myntos.storage.r2 import R2DocumentStorage
from myntos.storage.sigv4 import canonical_path
from tests.conftest import register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit4@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


# --- 1. pitr_scrub CLI fail-closed guards ------------------------------------


def test_pitr_scrub_cli_fails_closed_on_missing_or_invalid_ledger_dir(
    database_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing_dir = tmp_path / "does-not-exist"
    rc_missing = pitr_scrub.main(
        ["--dry-run", "--database-url", database_url, "--ledger-dir", str(missing_dir)]
    )
    assert rc_missing == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "does not exist or is not a directory" in captured.err

    not_a_dir = tmp_path / "not-a-dir.txt"
    not_a_dir.write_text("oops", encoding="utf-8")
    rc_file = pitr_scrub.main(
        ["--dry-run", "--database-url", database_url, "--ledger-dir", str(not_a_dir)]
    )
    assert rc_file == 2
    captured_file = capsys.readouterr()
    assert captured_file.out == ""
    assert "does not exist or is not a directory" in captured_file.err


def test_pitr_scrub_cli_fails_closed_when_storage_or_ledger_unconfigured(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. No --ledger-dir, no ERASURE_LEDGER_DIR, and get_storage() raises -> exit 2.
    monkeypatch.delenv("ERASURE_LEDGER_DIR", raising=False)
    get_settings.cache_clear()
    try:

        def _broken_storage() -> Any:
            raise StorageNotConfiguredError("STORAGE_BACKEND=r2 mangler konfigurasjon: R2_BUCKET")

        monkeypatch.setattr(pitr_scrub, "get_storage", _broken_storage)
        rc_broken = pitr_scrub.main(["--apply", "--database-url", database_url])
        assert rc_broken == 2
        err_broken = capsys.readouterr()
        assert err_broken.out == ""
        assert "refusing to skip PITR GDPR scrub" in err_broken.err

        # 2. ENVIRONMENT=test without ERASURE_LEDGER_DIR -> resolve_ledger_store is None -> exit 2.
        monkeypatch.setattr(pitr_scrub, "get_storage", lambda: None)
        rc_none = pitr_scrub.main(["--dry-run", "--database-url", database_url])
        assert rc_none == 2
        err_none = capsys.readouterr()
        assert err_none.out == ""
        assert "no external PITR erasure ledger is configured" in err_none.err

        # 3. ERASURE_LEDGER_DIR pointing to an existing regular file -> exit 2.
        bad_env_file = tmp_path / "ledger-file"
        bad_env_file.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("ERASURE_LEDGER_DIR", str(bad_env_file))
        get_settings.cache_clear()
        rc_bad_env = pitr_scrub.main(["--dry-run", "--database-url", database_url])
        assert rc_bad_env == 2
        err_bad_env = capsys.readouterr()
        assert err_bad_env.out == ""
        assert "ERASURE_LEDGER_DIR exists but is not a directory" in err_bad_env.err
    finally:
        get_settings.cache_clear()


# --- 2. pitr_scrub clears get_storage LRU cache after closing R2 client ------


def test_pitr_scrub_cli_clears_cached_r2_storage_after_closing(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_ledger = tmp_path / "empty-ledger"
    empty_ledger.mkdir()
    created: list[R2DocumentStorage] = []

    @lru_cache
    def _cached_r2() -> R2DocumentStorage:
        inst = R2DocumentStorage(
            access_key_id="AKIA",
            secret_access_key="SECRET",
            bucket="myntos-eu",
            endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
            client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(200))
            ),
        )
        created.append(inst)
        return inst

    monkeypatch.setattr(pitr_scrub, "get_storage", _cached_r2)

    rc = pitr_scrub.main(
        ["--dry-run", "--database-url", database_url, "--ledger-dir", str(empty_ledger)]
    )
    assert rc == 0
    assert len(created) == 1
    assert created[0]._client.is_closed is True
    # Cache must be cleared so a subsequent get_storage() gets a fresh open client.
    assert _cached_r2.cache_info().currsize == 0


# --- 3. pitr_ledger R2ErasureLedgerStore canonical_path URL parity -----------


def test_r2_erasure_ledger_store_canonicalizes_wire_path_for_sigv4() -> None:
    seen_raw_paths: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_raw_paths.append(request.url.raw_path)
        if request.method == "PUT":
            return httpx.Response(200)
        if request.method == "GET" and request.url.query:
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                "<IsTruncated>false</IsTruncated>"
                "</ListBucketResult>"
            )
            return httpx.Response(200, content=xml.encode("utf-8"))
        return httpx.Response(404)

    bucket_with_special = "myntos eu"
    store = pitr_ledger.R2ErasureLedgerStore(
        access_key_id="AKIA",
        secret_access_key="SECRET",
        bucket=bucket_with_special,
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com/prefix%20v1",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    entry = pitr_ledger.ErasureLedgerEntry(
        kind="company_purge",
        company_id=42,
        purged_at=datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC),
    )
    key = entry.build_key()

    async def _exercise() -> None:
        try:
            await store.put(key, entry.to_bytes())
            await store.list_keys()
        finally:
            await store.aclose()

    asyncio.run(_exercise())

    expected_put = canonical_path(f"/prefix v1/{bucket_with_special}/{key}").encode("ascii")
    expected_list_prefix = canonical_path(f"/prefix v1/{bucket_with_special}").encode("ascii")
    assert seen_raw_paths[0] == expected_put
    assert b" " not in seen_raw_paths[0]
    assert seen_raw_paths[1].startswith(expected_list_prefix + b"?")
    assert b" " not in seen_raw_paths[1]


# --- 4. closure.close_company revokes active BankPaymentFeeAgreement ---------


def test_close_company_revokes_active_payment_fee_agreement_and_reopen_requires_reacceptance(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = register(client, KARI, full_name="Kari Gebyr")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="200.00").status_code == 201

    now = utc_now()
    sessions = _sessions(client)
    storage = _storage(client)

    async def _seed_and_close() -> None:
        async with sessions() as db:
            db.add(
                BankPaymentFeeAgreement(
                    company_id=cid,
                    accepted=True,
                    accepted_at=now,
                    accepted_by_user_id=kari_id,
                    terms_version=PSD2_FEE_TERMS_VERSION,
                    billing_email="faktura@audit4.example.no",
                )
            )
            await db.commit()

        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            plan = await closure.close_company(db, comp, user_id=kari_id, storage=storage)
            assert plan.outcome is closure.ClosureOutcome.KEPT
            await db.commit()

        async with sessions() as db:
            agr = await db.scalar(
                select(BankPaymentFeeAgreement).where(BankPaymentFeeAgreement.company_id == cid)
            )
            assert agr is not None
            assert agr.accepted is False
            assert agr.revoked_at is not None
            # Billing email and prior terms snapshot remain intact for accrued unbilled fees.
            assert agr.billing_email == "faktura@audit4.example.no"
            assert agr.terms_version == PSD2_FEE_TERMS_VERSION

    _run(client, _seed_and_close)

    # Reopen the company and confirm outgoing PSD2 payment gating requires fresh fee acceptance.
    reopened = write(client, "POST", f"/api/v1/companies/slettede/{cid}/gjenapne")
    assert reopened.status_code == 200, reopened.text

    monkeypatch.setenv("ZTL_REQUIRE_FEE_AGREEMENT", "true")
    get_settings.cache_clear()
    try:

        async def _verify_reacceptance_required() -> None:
            async with sessions() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                with pytest.raises(OpenBankingFeeAgreementRequiredError):
                    await require_payment_fee_agreement(db, company=comp)

        _run(client, _verify_reacceptance_required)
    finally:
        get_settings.cache_clear()
