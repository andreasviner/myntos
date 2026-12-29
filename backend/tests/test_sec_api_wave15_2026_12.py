"""Wave 15 regression tests for api/v1 lock-free I/O, orphan-blob safety, and FIFO transfers."""

from __future__ import annotations

import asyncio
import concurrent.futures
from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import get_document_storage
from myntos.api.v1 import (
    leverandorfaktura,
    leverandorfaktura_extras,
    mottak,
    mottak_helpers,
    peppol,
)
from myntos.api.v1.cashflow import documents as cashflow_documents
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.integrations import ademico, norgesbank, peppol_smp, peppol_sync
from myntos.storage.base import ObjectNotFoundError
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_cashflow_api import create_company, record

ORG_WAVE15 = "910000101"
_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _storage(client: TestClient) -> LocalDocumentStorage:
    app: Any = client.app
    storage: LocalDocumentStorage = app.dependency_overrides[get_document_storage]()
    return storage


def _on_loop[T](client: TestClient, func: Callable[[], Coroutine[Any, Any, T]]) -> T:
    portal = client.portal
    assert portal is not None, "helper needs TestClient inside its with-block"
    return cast("T", portal.call(func))


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORG_WAVE15,
    name: str = "Wave15 Sikkerhet AS",
) -> int:
    session = register(client, email=email, full_name="Wave15 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return int(company["id"])


# --- #4: sync_peppol releases DB before peppol_sync.sync_once ---


def test_sync_peppol_releases_db_before_sync_once(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#4: POST /peppol/synkroniser releases DB before sync_once HTTP & nested sessions."""
    cid = _setup_company(client, email="wave15-peppol-sync@example.no")
    events: list[str] = []

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    async def _fake_sync_once(
        sessions: Any, *, respect_cooldown: bool = False
    ) -> peppol_sync.SyncSummary:
        events.append(f"sync_once:cooldown={respect_cooldown}")
        return peppol_sync.SyncSummary(
            received_by_company={cid: 2},
            deliveries_updated_by_company={cid: 1},
        )

    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    monkeypatch.setattr(peppol, "release_db_before_io", _spy_release)
    monkeypatch.setattr(peppol_sync, "sync_once", _fake_sync_once)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/peppol/synkroniser")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"received": 2, "deliveries_updated": 1}
    assert events == ["release:True", "sync_once:cooldown=True"]


# --- #36: arsoppgjor _archive_opening_pdf commits IB before R2 save + orphan cleanup ---


def test_arsoppgjor_archive_opening_pdf_releases_locks_and_handles_abort(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#36: IB voucher commits before R2 upload, cleans orphan on abort, keeps blob if committed."""
    cid = _setup_company(client, email="wave15-ib-archive@example.no")
    storage = _storage(client)
    saved_keys: list[str] = []
    orig_save = storage.save
    orig_link = bilag_service.link_prepared_attachment

    async def _spy_save(*, content: bytes, filename: str, content_type: str) -> str:
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    monkeypatch.setattr(storage, "save", _spy_save)

    # 1) Pre-commit failure in link_prepared_attachment deletes orphaned R2 blob,
    #    while the already-committed IB voucher stays persisted (locks released pre-R2).
    async def _fail_link(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated db failure during IB PDF link")

    monkeypatch.setattr(bilag_service, "link_prepared_attachment", _fail_link)
    csv_bytes = b"Konto;Navn;Debet;Kredit\n1920;Bankinnskudd;10000;0\n2000;Aksjekapital;0;10000\n"
    fail_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse/csv",
        files={"file": ("saldobalanse.csv", csv_bytes, "text/csv")},
    )
    assert fail_resp.status_code == 500, fail_resp.text

    assert len(saved_keys) == 1
    orphan_key = saved_keys[0]

    async def _assert_orphan_deleted() -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(orphan_key)

    _on_loop(client, _assert_orphan_deleted)

    # Confirm the IB voucher was committed before R2 upload (standing is populated).
    state = client.get(f"/api/v1/companies/{cid}/inngaende-balanse")
    assert state.status_code == 200, state.text
    assert state.json()["standing"] is not None

    # 2) Happy path on post_opening with korriger=True + archive_saldobalanse=True:
    #    verify DB is NOT in transaction when prepare_attachment runs and blob persists.
    monkeypatch.setattr(bilag_service, "link_prepared_attachment", orig_link)
    seen_tx_during_save: list[bool] = []
    sessions = _sessions(client)
    orig_prepare = bilag_service.prepare_attachment

    async def _spy_prepare(store: Any, **kwargs: Any) -> Any:
        # Opening a separate read verifies no write lock / uncommited state blocks us.
        async with sessions() as probe:
            seen_tx_during_save.append(probe.in_transaction())
        return await orig_prepare(store, **kwargs)

    monkeypatch.setattr(bilag_service, "prepare_attachment", _spy_prepare)
    saved_keys.clear()
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "korriger": True,
            "archive_saldobalanse": True,
            "source_kind": "saldobalanse",
            "source_filename": "ib-korrigert.csv",
            "lines": [
                {"account_number": "1920", "debit": "12000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "12000.00"},
            ],
        },
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["attachment_id"] is not None
    assert len(saved_keys) == 1
    assert seen_tx_during_save == [False]

    async def _assert_blob_kept() -> None:
        data = await storage.load(saved_keys[0])
        assert data.startswith(b"%PDF-")

    _on_loop(client, _assert_blob_kept)


# --- #37: cashflow & leverandorfaktura document upload lock-free + orphan cleanup ---


def test_cashflow_upload_document_lock_free_and_orphan_cleanup_and_commit_guard(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#37: cashflow upload_document releases DB pre-R2, cleans orphans, and preserves commits."""
    cid = _setup_company(client, email="wave15-cf-doc@example.no")
    storage = _storage(client)
    voucher_resp = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="500.00",
        description="Kontorrekvisita",
    )
    assert voucher_resp.status_code == 201, voucher_resp.text
    voucher_id = int(voucher_resp.json()["id"])

    events: list[str] = []
    saved_keys: list[str] = []
    orig_save = storage.save
    orig_link = bilag_service.link_prepared_attachment

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    async def _spy_save(*, content: bytes, filename: str, content_type: str) -> str:
        events.append("storage.save")
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    monkeypatch.setattr(cashflow_documents, "release_db_before_io", _spy_release)
    monkeypatch.setattr(storage, "save", _spy_save)

    # 1) Happy path: release_db_before_io runs before storage.save.
    ok_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/dokument",
        files={"file": ("kvittering.pdf", _MINIMAL_PDF, "application/pdf")},
    )
    assert ok_resp.status_code == 201, ok_resp.text
    assert events == ["release:True", "storage.save"]
    assert len(saved_keys) == 1

    # 2) Pre-commit CancelledError inside link_prepared_attachment deletes orphaned blob.
    saved_keys.clear()

    async def _cancel_link(*_args: Any, **_kwargs: Any) -> Any:
        raise asyncio.CancelledError

    monkeypatch.setattr(bilag_service, "link_prepared_attachment", _cancel_link)
    with pytest.raises((asyncio.CancelledError, concurrent.futures.CancelledError)):
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow/{voucher_id}/dokument",
            files={"file": ("avbrutt.pdf", _MINIMAL_PDF, "application/pdf")},
        )
    assert len(saved_keys) == 1
    cancelled_key = saved_keys[0]

    async def _assert_deleted() -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(cancelled_key)

    _on_loop(client, _assert_deleted)

    # 3) CancelledError AFTER db.commit() completes inside run_uninterruptible must NOT
    #    delete the committed blob.
    monkeypatch.setattr(bilag_service, "link_prepared_attachment", orig_link)
    saved_keys.clear()

    async def _cancel_after_commit(coro: Any) -> Any:
        await coro
        raise asyncio.CancelledError

    monkeypatch.setattr(cashflow_documents, "run_uninterruptible", _cancel_after_commit)
    with pytest.raises((asyncio.CancelledError, concurrent.futures.CancelledError)):
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow/{voucher_id}/dokument",
            files={"file": ("committed-cancel.pdf", _MINIMAL_PDF, "application/pdf")},
        )
    assert len(saved_keys) == 1
    committed_key = saved_keys[0]

    async def _assert_kept() -> None:
        assert await storage.load(committed_key) == _MINIMAL_PDF

    _on_loop(client, _assert_kept)


def test_supplier_invoice_attach_document_lock_free_and_orphan_cleanup(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#37: leverandorfaktura attach_document releases DB pre-R2 and cleans orphan on abort."""
    cid = _setup_company(client, email="wave15-ap-doc@example.no")
    storage = _storage(client)
    supplier_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Test Leverandør AS", "orgnr": "910000004"},
    )
    assert supplier_resp.status_code == 201, supplier_resp.text
    supplier_id = int(supplier_resp.json()["id"])

    today = date.today().isoformat()
    inv_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "LF-W15-1",
            "invoice_date": today,
            "due_date": today,
            "lines": [
                {
                    "type_code": "kontorrekvisita",
                    "description": "Kontorrekvisita",
                    "gross_amount": "1250.00",
                }
            ],
        },
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv_id = int(inv_resp.json()["id"])

    events: list[str] = []
    saved_keys: list[str] = []
    orig_save = storage.save
    orig_link = bilag_service.link_prepared_attachment

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    async def _spy_save(*, content: bytes, filename: str, content_type: str) -> str:
        events.append("storage.save")
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    monkeypatch.setattr(leverandorfaktura, "release_db_before_io", _spy_release)
    monkeypatch.setattr(storage, "save", _spy_save)

    ok_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_id}/dokument",
        files={"file": ("faktura.pdf", _MINIMAL_PDF, "application/pdf")},
    )
    assert ok_resp.status_code == 201, ok_resp.text
    assert events == ["release:True", "storage.save"]
    assert len(saved_keys) == 1

    # Pre-commit failure cleans up orphaned blob.
    saved_keys.clear()

    async def _boom_link(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("db link error")

    monkeypatch.setattr(bilag_service, "link_prepared_attachment", _boom_link)
    fail_ap = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_id}/dokument",
        files={"file": ("orphan.pdf", _MINIMAL_PDF, "application/pdf")},
    )
    assert fail_ap.status_code == 500, fail_ap.text
    assert len(saved_keys) == 1
    orphan_key = saved_keys[0]
    monkeypatch.setattr(bilag_service, "link_prepared_attachment", orig_link)

    async def _assert_orphan_gone() -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(orphan_key)

    _on_loop(client, _assert_orphan_gone)


# --- #38: get_supplier_exchange_rate releases DB before Norges Bank HTTP ---


def test_supplier_exchange_rate_releases_db_before_norgesbank_lookup(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#38: GET /leverandorfaktura/valutakurs releases DB before lookup_exchange_rate."""
    cid = _setup_company(client, email="wave15-fx-rate@example.no")
    events: list[str] = []

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    async def _fake_lookup(currency: str, *, on: date) -> norgesbank.Rate:
        events.append(f"lookup:{currency}:{on.isoformat()}")
        return norgesbank.Rate(
            currency_code=currency.upper(),
            quoted_on=on,
            kroner_per_unit=Decimal("11.4500"),
        )

    monkeypatch.setattr(leverandorfaktura_extras, "release_db_before_io", _spy_release)
    monkeypatch.setattr(faktura_service, "lookup_exchange_rate", _fake_lookup)

    resp = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutakurs?valuta=EUR&dato=2026-03-10"
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "currency_code": "EUR",
        "quoted_on": "2026-03-10",
        "exchange_rate": "11.4500",
    }
    assert events == ["release:True", "lookup:EUR:2026-03-10"]


# --- #39: recurring invoice preview routes release DB before SMP & R2 logo I/O ---


def test_recurring_preview_routes_release_db_before_smp_and_logo_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#39: All 4 recurring preview routes release DB before Peppol SMP and R2 logo fetches."""
    cid = _setup_company(client, email="wave15-recurring-prev@example.no")
    bank_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto", "is_default": True},
    )
    assert bank_resp.status_code == 201, bank_resp.text
    setup_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@example.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert setup_resp.status_code == 200, setup_resp.text
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Fast Kunde AS", "orgnr": "910000004"},
    )
    assert customer.status_code == 201, customer.text
    party_id = int(customer.json()["id"])

    payload = {
        "party_id": party_id,
        "title": "Månedlig rådgivning",
        "interval": "maanedlig",
        "next_issue_date": date.today().isoformat(),
        "payment_terms_days": 14,
        "lines": [
            {
                "description": "Rådgivning {periode}",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    }
    created = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=payload)
    assert created.status_code == 201, created.text
    recurring_id = int(created.json()["id"])

    events: list[str] = []

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        events.append(f"release:{ok}")
        return ok

    async def _spy_smp(orgnr: str, *, credit_note: bool = False) -> bool:
        events.append(f"smp:{orgnr}:{credit_note}")
        return True

    async def _spy_email_logo(*_args: Any, **_kwargs: Any) -> Any:
        events.append("load_email_logo")
        return None

    async def _spy_logo(*_args: Any, **_kwargs: Any) -> Any:
        events.append("load_logo")
        return None

    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    monkeypatch.setattr(recurring_preview, "release_db_before_io", _spy_release)
    monkeypatch.setattr(peppol_smp, "can_receive", _spy_smp)
    monkeypatch.setattr(logo_service, "load_email_logo", _spy_email_logo)
    monkeypatch.setattr(logo_service, "load_logo", _spy_logo)

    # 1) POST /faste-fakturaer/forhandsvis
    events.clear()
    r1 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis", json=payload)
    assert r1.status_code == 200, r1.text
    assert events == ["release:True", "smp:910000004:False", "load_email_logo"]

    # 2) POST /faste-fakturaer/forhandsvis-pdf
    events.clear()
    r2 = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis-pdf", json=payload
    )
    assert r2.status_code == 200, r2.text
    assert events == ["release:True", "load_logo"]

    # 3) GET /faste-fakturaer/{id}/forhandsvis
    events.clear()
    r3 = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{recurring_id}/forhandsvis")
    assert r3.status_code == 200, r3.text
    assert events == ["release:True", "smp:910000004:False", "load_email_logo"]

    # 4) GET /faste-fakturaer/{id}/forhandsvis-pdf
    events.clear()
    r4 = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{recurring_id}/forhandsvis-pdf")
    assert r4.status_code == 200, r4.text
    assert events == ["release:True", "load_logo"]


# --- #40: mottak direct upload cleans orphan R2 blobs on post-return failure/cancel ---


def test_mottak_direct_upload_cleans_orphans_on_post_return_abort_and_keeps_committed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#40: /mottak/last-opp releases DB pre-read, cleans post-return orphans, keeps committed."""
    cid = _setup_company(client, email="wave15-mottak-up@example.no")
    storage = _storage(client)
    saved_keys: list[str] = []
    release_events: list[str] = []
    orig_save = storage.save
    orig_summaries = mottak_helpers.build_company_mail_summaries

    async def _spy_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        ok = await release_db_before_io(db, commit_dirty=commit_dirty)
        release_events.append(f"release:{ok}")
        return ok

    async def _spy_save(*, content: bytes, filename: str, content_type: str) -> str:
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    monkeypatch.setattr(mottak, "release_db_before_io", _spy_release)
    monkeypatch.setattr(storage, "save", _spy_save)

    # 1) Failure AFTER upload_mail_documents returns and BEFORE db.commit()
    #    (in build_company_mail_summaries) must roll back DB and delete the uploaded R2 blob.
    async def _boom_summaries(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("summary build failed before commit")

    monkeypatch.setattr(mottak_helpers, "build_company_mail_summaries", _boom_summaries)
    fail_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("kvittering-fail.pdf", _MINIMAL_PDF, "application/pdf"))],
    )
    assert fail_resp.status_code == 500, fail_resp.text
    assert release_events == ["release:True"]
    assert len(saved_keys) == 1
    orphan_key = saved_keys[0]

    async def _assert_orphan_removed() -> None:
        with pytest.raises(ObjectNotFoundError):
            await storage.load(orphan_key)

    _on_loop(client, _assert_orphan_removed)

    # Restore summary helper before reading inbox list and exercising post-commit cancellation.
    monkeypatch.setattr(mottak_helpers, "build_company_mail_summaries", orig_summaries)

    # Confirm zero IncomingMailDocument rows survived rollback.
    listed = client.get(f"/api/v1/companies/{cid}/mottak/epost")
    assert listed.status_code == 200 and listed.json() == []

    # 2) CancelledError AFTER db.commit() completes inside run_uninterruptible must NOT
    #    delete the committed R2 blob.
    saved_keys.clear()

    async def _cancel_after_commit(coro: Any) -> Any:
        await coro
        raise asyncio.CancelledError

    monkeypatch.setattr(mottak_helpers, "run_uninterruptible", _cancel_after_commit)
    with pytest.raises((asyncio.CancelledError, concurrent.futures.CancelledError)):
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mottak/last-opp",
            files=[("files", ("kvittering-ok.pdf", _MINIMAL_PDF, "application/pdf"))],
        )
    assert len(saved_keys) == 1
    committed_key = saved_keys[0]

    async def _assert_committed_kept() -> None:
        assert await storage.load(committed_key) == _MINIMAL_PDF

    _on_loop(client, _assert_committed_kept)
    listed2 = client.get(f"/api/v1/companies/{cid}/mottak/epost")
    assert listed2.status_code == 200 and len(listed2.json()) == 1


# --- #57: lager transfer serializes all incoming FIFO layers + backwards-compat summary ---


def test_lager_transfer_serializes_multi_layer_fifo_and_single_layer(
    client: TestClient,
) -> None:
    """#57: POST /lager/overforing returns all FIFO layers in incoming_movements + summary."""
    cid = _setup_company(client, email="wave15-lager-fifo@example.no")
    wh1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "HOVED", "name": "Hovedlager", "is_default": True},
    )
    wh2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "BUTIKK", "name": "Butikklager"},
    )
    assert wh1.status_code == 201 and wh2.status_code == 201
    wh1_id, wh2_id = int(wh1.json()["id"]), int(wh2.json()["id"])

    prod = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": "FIFO Vare",
            "unit": "stk",
            "unit_price": "900.00",
            "cost_price": "400.00",
            "tax_code": "3",
        },
    )
    assert prod.status_code == 201, prod.text
    prod_id = int(prod.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lager/innstillinger/{prod_id}",
            json={"track_stock": True, "valuation_method": "fifo"},
        ).status_code
        == 200
    )

    today = date.today().isoformat()
    for qty, cost in (("3.000", "400.00"), ("4.000", "500.00")):
        mv = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/bevegelser",
            json={
                "warehouse_id": wh1_id,
                "product_id": prod_id,
                "movement_kind": "mottak",
                "quantity_delta": qty,
                "unit_cost": cost,
                "moved_on": today,
            },
        )
        assert mv.status_code == 201, mv.text

    # Transfer 5 units spanning BOTH FIFO layers (3 @ 400 + 2 @ 500 = 2200 -> avg 440.00).
    tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/overforing",
        json={
            "from_warehouse_id": wh1_id,
            "to_warehouse_id": wh2_id,
            "product_id": prod_id,
            "quantity": "5.000",
            "moved_on": today,
        },
    )
    assert tr.status_code == 201, tr.text
    body = tr.json()
    assert body["outgoing"]["quantity_delta"] == "-5.000"
    assert body["outgoing"]["unit_cost"] == "440.00"
    assert body["incoming"]["quantity_delta"] == "5.000"
    assert body["incoming"]["unit_cost"] == "440.00"
    layers = body["incoming_movements"]
    assert [(layer["quantity_delta"], layer["unit_cost"]) for layer in layers] == [
        ("3.000", "400.00"),
        ("2.000", "500.00"),
    ]
    assert len({layer["id"] for layer in layers}) == 2

    # Transfer 1 remaining unit (single FIFO layer @ 500.00).
    tr2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/overforing",
        json={
            "from_warehouse_id": wh1_id,
            "to_warehouse_id": wh2_id,
            "product_id": prod_id,
            "quantity": "1.000",
            "moved_on": today,
        },
    )
    assert tr2.status_code == 201, tr2.text
    body2 = tr2.json()
    assert len(body2["incoming_movements"]) == 1
    assert body2["incoming"] == body2["incoming_movements"][0]
    assert body2["incoming"]["quantity_delta"] == "1.000"
    assert body2["incoming"]["unit_cost"] == "500.00"
