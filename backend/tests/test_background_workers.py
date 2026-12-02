"""Resilience tests for background loops, supervision, outbox delivery, and purges.

Verifies that long-lived lifespan workers isolate per-item failures, never die
silently, cap poison-pill retries, commit financial side-effects before external
delivery, and honor retention windows cleanly.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.auth import idempotency
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.mail import NullMailer
from myntos.db.base import Base
from myntos.domain.feedback import service as feedback_service
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.identity.models import IdempotencyRecord, Organization
from myntos.domain.ki import invoicing as ki_invoicing
from myntos.domain.ki.models import (
    KiBillingInvoice,
    KiInvoiceDeliveryStatus,
    KiSubscription,
    KiSubscriptionStatus,
)
from myntos.domain.ledger.models import Company
from myntos.domain.server_errors import recorder
from myntos.domain.server_errors import service as error_service
from myntos.domain.server_errors.models import ServerError
from myntos.domain.server_errors.recorder import Occurrence
from myntos.integrations import ademico, peppol_sync
from myntos.main import _supervise_task
from myntos.storage.local import LocalDocumentStorage


def _session_factory(tmp_path: Path, name: str = "workers.db") -> async_sessionmaker[AsyncSession]:
    db_path = tmp_path / name
    sync_engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    sync_engine.dispose()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    return async_sessionmaker(engine, expire_on_commit=False)


# --- 1. Lifespan task supervision -------------------------------------------------------


@pytest.mark.asyncio
async def test_supervise_task_logs_crash_and_ignores_cancellation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def _boom() -> None:
        raise RuntimeError("boom")

    async def _sleep() -> None:
        await asyncio.sleep(60)

    with caplog.at_level(logging.WARNING, logger="myntos.main"):
        t_worker = asyncio.create_task(_boom())
        _supervise_task(t_worker, name="demo-worker")
        t_recorder = asyncio.create_task(_boom())
        _supervise_task(t_recorder, name="demo-recorder", is_recorder=True)
        t_cancel = asyncio.create_task(_sleep())
        _supervise_task(t_cancel, name="demo-cancel")
        t_cancel.cancel()

        await asyncio.gather(t_worker, t_recorder, t_cancel, return_exceptions=True)
        await asyncio.sleep(0)

    error_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("demo-worker" in m for m in error_msgs)
    assert any("demo-recorder" in m for m in warn_msgs)
    assert not any("demo-cancel" in r.getMessage() for r in caplog.records)


# --- 2. ErrorRecorder poison-pill isolation & loop resilience ---------------------------


def _occurrence(fp: str, template: str) -> Occurrence:
    now = utc_now()
    return Occurrence(
        fingerprint=fp,
        logger="myntos.test",
        template=template,
        route="/test",
        exception="RuntimeError",
        causes=[],
        frames=[],
        first_seen_at=now,
        last_seen_at=now,
    )


@pytest.mark.asyncio
async def test_error_recorder_isolates_poison_pill_and_drops_after_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _session_factory(tmp_path, "recorder.db")
    real_store = error_service.store
    poison_fp = "a" * 64
    good_fp = "b" * 64

    async def flaky_store(db: AsyncSession, items: list[Occurrence]) -> list[ServerError]:
        if any(item.fingerprint == poison_fp for item in items):
            raise RuntimeError("simulated DB constraint failure on poison pill")
        return await real_store(db, items)

    monkeypatch.setattr(error_service, "store", flaky_store)

    recorder.RECORDER.record(_occurrence(poison_fp, "poison %s"))
    recorder.RECORDER.record(_occurrence(good_fp, "healthy %s"))

    # Attempt 1: batch fails, per-item fallback stores good_fp and re-queues poison_fp (attempt 1).
    stored_1 = await recorder.store_pending(sessions, NullMailer())
    assert stored_1 == 1

    async with sessions() as db:
        rows = list(await db.scalars(select(ServerError)))
    assert [r.fingerprint for r in rows] == [good_fp]

    # Attempt 2: poison_fp fails again -> still re-queued (attempt 2).
    assert await recorder.store_pending(sessions, NullMailer()) == 0
    # Attempt 3: poison_fp reaches max_attempts=3 -> dropped, queue is now empty!
    assert await recorder.store_pending(sessions, NullMailer()) == 0
    assert recorder.RECORDER.take() == []


@pytest.mark.asyncio
async def test_error_recorder_store_regularly_survives_transient_fault(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    async def failing_once(_sessions: Any, _mailer: Any = None) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient flush crash")
        raise asyncio.CancelledError

    monkeypatch.setattr(recorder, "STORE_EVERY_SECONDS", 0.001)
    monkeypatch.setattr(recorder, "store_pending", failing_once)

    with pytest.raises(asyncio.CancelledError):
        await recorder.store_regularly(None)  # type: ignore[arg-type]
    assert calls == 2


# --- 3. KI billing outbox commit-before-deliver & per-subscription isolation ------------


@pytest.mark.asyncio
async def test_ki_billing_commits_invoice_before_delivery_and_isolates_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _session_factory(tmp_path, "ki_billing.db")
    storage = LocalDocumentStorage(tmp_path / "bilag")
    outbox = NullMailer()

    now = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)
    past_start = now - timedelta(days=32)
    past_end = now - timedelta(days=1)

    async with sessions() as db:
        org = Organization(name="Billing Org", slug="billing-org")
        db.add(org)
        await db.flush()

        seller = Company(
            organization_id=org.id,
            orgnr="910000004",
            name="Myntos AS",
            vat_registered=True,
            verified_at=now,
        )
        buyer_ok = Company(
            organization_id=org.id,
            orgnr="915933149",
            name="Kunde Aktiv AS",
            vat_registered=True,
            verified_at=now,
            ki_enabled=True,
        )
        buyer_cancel = Company(
            organization_id=org.id,
            orgnr="923609016",
            name="Kunde Avsluttet AS",
            vat_registered=True,
            verified_at=now,
            ki_enabled=True,
        )
        db.add_all([seller, buyer_ok, buyer_cancel])
        await db.flush()

        sub_ok = KiSubscription(
            company_id=buyer_ok.id,
            plan="basis",
            status=KiSubscriptionStatus.ACTIVE.value,
            weekly_value_nok=Decimal("50.00"),
            price_excl_vat=Decimal("199.00"),
            vat_amount=Decimal("49.75"),
            price_incl_vat=Decimal("248.75"),
            currency="NOK",
            started_at=past_start,
            current_period_start=past_start,
            current_period_end=past_end,
            billing_email="ok@kunde.no",
        )
        sub_cancel = KiSubscription(
            company_id=buyer_cancel.id,
            plan="basis",
            status=KiSubscriptionStatus.CANCELING.value,
            cancel_at_period_end=True,
            weekly_value_nok=Decimal("50.00"),
            price_excl_vat=Decimal("199.00"),
            vat_amount=Decimal("49.75"),
            price_incl_vat=Decimal("248.75"),
            currency="NOK",
            started_at=past_start,
            current_period_start=past_start,
            current_period_end=past_end,
            billing_email="cancel@kunde.no",
        )
        db.add_all([sub_ok, sub_cancel])
        await db.commit()
        seller_id = seller.id
        sub_ok_id = sub_ok.id
        sub_cancel_id = sub_cancel.id

    monkeypatch.setenv("KI_BILLING_COMPANY_ID", str(seller_id))
    get_settings.cache_clear()

    async def fake_issue_invoice(
        db: AsyncSession,
        _storage: Any,
        _mailer: Any,
        *,
        buyer: Company,
        subscription: KiSubscription,
        now: datetime,
        deliver: bool = True,
    ) -> KiBillingInvoice:
        assert deliver is False  # process_due_subscriptions must commit BEFORE delivery
        inv = KiBillingInvoice(
            company_id=buyer.id,
            subscription_id=subscription.id,
            plan=subscription.plan,
            period_start=subscription.current_period_start.date(),
            period_end=subscription.current_period_end.date(),
            seller_company_id=seller_id,
            seller_document_id=None,
            invoice_number="90001",
            amount_excl_vat=Decimal("199.00"),
            vat_amount=Decimal("49.75"),
            amount_incl_vat=Decimal("248.75"),
            currency="NOK",
            issued_on=now.date(),
            due_date=now.date() + timedelta(days=14),
            delivery_method="portal",
            delivery_status=KiInvoiceDeliveryStatus.PENDING.value,
            recipient_email=subscription.billing_email,
        )
        db.add(inv)
        await db.flush()
        return inv

    delivery_attempts: list[int] = []

    async def failing_deliver(_db: AsyncSession, *, mailer: Any, invoice_id: int) -> None:
        delivery_attempts.append(invoice_id)
        raise RuntimeError("SMTP relay exploded")

    monkeypatch.setattr(ki_invoicing, "issue_subscription_invoice", fake_issue_invoice)
    monkeypatch.setattr(ki_invoicing, "deliver_billing_invoice", failing_deliver)

    renewed, ended = await ki_invoicing.process_due_subscriptions(
        sessions, storage, outbox, now=now
    )
    assert renewed == 1
    assert ended == 1
    assert len(delivery_attempts) == 1

    # Despite delivery crashing, the renewed period + pending invoice stayed committed.
    async with sessions() as db:
        reloaded_ok = await db.get(KiSubscription, sub_ok_id)
        reloaded_cancel = await db.get(KiSubscription, sub_cancel_id)
        invoices = list(await db.scalars(select(KiBillingInvoice)))

    assert reloaded_ok is not None
    assert as_utc(reloaded_ok.current_period_end) > now
    assert reloaded_cancel is not None
    assert reloaded_cancel.status == KiSubscriptionStatus.CANCELED.value
    assert len(invoices) == 1
    assert invoices[0].invoice_number == "90001"
    assert invoices[0].delivery_status == KiInvoiceDeliveryStatus.PENDING.value


# --- 4. Peppol sweep per-document isolation & cooldown ----------------------------------


@pytest.mark.asyncio
async def test_peppol_sweep_isolates_per_document_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _session_factory(tmp_path, "peppol.db")
    rec_bad = ademico.DocumentRecord(
        transmission_id="tx-bad",
        direction="RECEIVING",
        document_type="INVOICE",
        document_status="RECEIVED",
        receiver="0192:910000004",
        sender="0192:915933149",
        sbdh_transmission_id=None,
        created_at=utc_now(),
    )
    rec_good = ademico.DocumentRecord(
        transmission_id="tx-good",
        direction="RECEIVING",
        document_type="INVOICE",
        document_status="RECEIVED",
        receiver="0192:910000004",
        sender="0192:915933149",
        sbdh_transmission_id=None,
        created_at=utc_now(),
    )

    async def fake_list_documents(**_kwargs: Any) -> tuple[list[ademico.DocumentRecord], int]:
        return [rec_bad, rec_good], 2

    async def fake_store_received(
        _sessions: Any, incoming: peppol_sync._Incoming, **_kwargs: Any
    ) -> tuple[peppol_sync._Received, int | None]:
        if incoming.transmission_id == "tx-bad":
            raise RuntimeError("unexpected XML quirk")
        return peppol_sync._Received.STORED, 42

    monkeypatch.setattr(ademico, "list_documents", fake_list_documents)
    monkeypatch.setattr(peppol_sync, "_store_received", fake_store_received)

    tally = peppol_sync._Tally()
    await peppol_sync._sweep_received(sessions, tally)
    assert tally.skipped == 1
    assert tally.received[42] == 1


@pytest.mark.asyncio
async def test_peppol_sync_once_respects_cooldown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _session_factory(tmp_path, "peppol_cd.db")
    clock = [1000.0]
    sweeps = 0

    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    monkeypatch.setattr(peppol_sync, "_monotonic", lambda: clock[0])

    async def fake_noop(_sessions: Any, _tally: Any) -> None:
        nonlocal sweeps
        sweeps += 1

    monkeypatch.setattr(peppol_sync, "_drain_queue", fake_noop)
    monkeypatch.setattr(peppol_sync, "_sweep_received", fake_noop)
    monkeypatch.setattr(peppol_sync, "_sweep_pending", fake_noop)

    await peppol_sync.sync_once(sessions, respect_cooldown=True)
    assert sweeps == 3

    # Within 30s cooldown: skipped cleanly without hitting Ademico.
    clock[0] += 10.0
    await peppol_sync.sync_once(sessions, respect_cooldown=True)
    assert sweeps == 3

    # Past 30s cooldown: runs again.
    clock[0] += 35.0
    await peppol_sync.sync_once(sessions, respect_cooldown=True)
    assert sweeps == 6


# --- 5. Feedback retention purge & idempotency pruning ----------------------------------


@pytest.mark.asyncio
async def test_feedback_purge_closed_and_idempotency_prune_expired(tmp_path: Path) -> None:
    sessions = _session_factory(tmp_path, "purges.db")
    now = utc_now()
    old = now - timedelta(days=200)
    recent = now - timedelta(days=5)

    async with sessions() as db:
        fb_old_done = Feedback(
            reference_hash="a" * 64,
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            text="Gammel løst sak",
            status=FeedbackStatus.DONE,
            created_at=old,
            changed_at=old,
        )
        fb_recent_done = Feedback(
            reference_hash="b" * 64,
            kind=FeedbackKind.BUG,
            source=FeedbackSource.PERSON,
            text="Ny løst sak",
            status=FeedbackStatus.DONE,
            created_at=recent,
            changed_at=recent,
        )
        fb_old_open = Feedback(
            reference_hash="c" * 64,
            kind=FeedbackKind.REQUEST,
            source=FeedbackSource.PERSON,
            text="Gammel åpen sak",
            status=FeedbackStatus.NEW,
            created_at=old,
            changed_at=old,
        )
        idem_expired = IdempotencyRecord(
            actor_key="user:1",
            company_scope=1,
            idempotency_key="k-old",
            method="POST",
            path="/api/v1/companies/1/parties",
            request_hash="0" * 64,
            status_code=201,
            expires_at=now - timedelta(minutes=1),
        )
        idem_live = IdempotencyRecord(
            actor_key="user:1",
            company_scope=1,
            idempotency_key="k-live",
            method="POST",
            path="/api/v1/companies/1/parties",
            request_hash="1" * 64,
            status_code=201,
            expires_at=now + timedelta(hours=12),
        )
        db.add_all([fb_old_done, fb_recent_done, fb_old_open, idem_expired, idem_live])
        await db.commit()

    async with sessions() as db:
        purged_fb = await feedback_service.purge_closed(db, retention_days=90, now=now)
        pruned_idem = await idempotency.prune_expired(db)
        await db.commit()

        remaining_refs = set(await db.scalars(select(Feedback.reference_hash)))
        remaining_keys = set(await db.scalars(select(IdempotencyRecord.idempotency_key)))

    assert purged_fb == 1
    assert remaining_refs == {"b" * 64, "c" * 64}
    assert pruned_idem == 1
    assert remaining_keys == {"k-live"}
