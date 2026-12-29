"""Pass-9 audit regression tests for be-faktura-portal-recurring.

Covers:
- Preserving DocumentEmailLog(SENDT) without FK IntegrityError when a draft or
  non-draft Quote is deleted concurrently during outbound SMTP/HTTP email delivery
- Locking affected SalesDocument rows (and credited parent invoice for credit-note
  refunds) in canonical ascending ID order inside reverse_cashflow_voucher for
  REMINDER_VOUCHER_TYPE, BAD_DEBT_VOUCHER_TYPE, and CREDIT_NOTE_REFUND_VOUCHER_TYPE
- Capping reclaimed tapPåKrav VAT (mval § 4-7) in write_off_invoice at total
  remaining uncredited output VAT when partial credit notes used different VAT rates
- Acquiring canonical Company FOR NO KEY UPDATE (and CustomerGroup FOR UPDATE on
  update) in customer group create/update to serialize Unicode case-insensitive names
- Enforcing the 300-second Neon scale-to-zero floor in recurring sweep_regularly
  and normalizing -0.00 decimals in validate_and_serialize_lines
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload

from myntos.api.deps import CompanyContext
from myntos.api.v1.dokument_portal import mass_purring as mass_purring_api
from myntos.api.v1.dokument_portal.schemas import UpdateAutoPurringPlanRequest
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.db.session import has_active_tx_locks
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura.errors import (
    InvoiceNotFoundError,
    PaymentNotFoundError,
    RecurringInvoiceNotFoundError,
    ReminderNotFoundError,
)
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunTrigger,
    ReminderKind,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_errors import (
    CustomerGroupNotFoundError,
    DuplicateCustomerGroupError,
    InvoiceExtraAttachmentNotFoundError,
    ShareLinkNotFoundError,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
    ShareDocumentKind,
)
from myntos.domain.faktura.recurring import sweeper as recurring_sweeper
from myntos.domain.faktura.service import LineInput
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    OrganizationRole,
    User,
)
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError, VoucherNotFoundError
from myntos.domain.ledger.models import Company, PartyType, Transaction
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import PeppolRegistration
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteStatus
from myntos.integrations import ademico, peppol_smp
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company

TODAY = payment_service.today_in_norway()


def _async_engine_and_sessions(
    database_url: str,
    *,
    enforce_sqlite_fks: bool = False,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    if enforce_sqlite_fks and engine.dialect.name == "sqlite":

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragma(dbapi_conn: Any, _conn_record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _create_issued_invoice(
    client: TestClient,
    company_id: int,
    **overrides: Any,
) -> dict[str, Any]:
    draft = create_draft(client, company_id, **overrides)
    resp = issue(client, company_id, draft["id"])
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- 1. Concurrent Quote deletion during email delivery preserves SENDT audit log -------


def test_send_quote_email_survives_concurrent_quote_delete_and_preserves_audit_log(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting a draft (or reopened) quote during SMTP must not fail FK or drop SENDT log."""
    company_data = signed_in_company(client)
    cid = company_data["id"]

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea.local")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "tilbud@selger.no")
    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url, enforce_sqlite_fks=True)
        try:
            # Case A: draft quote (pending_quote_send_id is set) deleted mid-SMTP.
            # Case B: previously-declined quote (pending_quote_send_id is None) deleted mid-SMTP.
            for status_before in (QuoteStatus.UTKAST, QuoteStatus.AVSLATT):
                async with sessions() as db:
                    co = await db.scalar(
                        select(Company)
                        .options(selectinload(Company.bank_accounts))
                        .where(Company.id == cid)
                    )
                    assert co is not None
                    quote = await tilbud_service.create_quote(
                        db,
                        company=co,
                        buyer_name="Kunde AS",
                        buyer_is_business=False,
                        lines=[
                            tilbud_service.QuoteLineInput(
                                description="Tilbudslinje",
                                quantity=Decimal("1"),
                                unit_price=Decimal("1000.00"),
                                tax_code="3",
                            )
                        ],
                    )
                    if status_before is QuoteStatus.AVSLATT:
                        quote.status = QuoteStatus.AVSLATT
                    await db.commit()
                    quote_id = quote.id

                async def _delete_quote_other_session(qid: int = quote_id) -> None:
                    async with sessions() as other_db:
                        await other_db.execute(delete(Quote).where(Quote.id == qid))
                        await other_db.commit()

                orig_send = doc_mail.send_document_email

                async def _send_while_deleting(
                    *args: Any,
                    _orig_send: Any = orig_send,
                    _delete_fn: Any = _delete_quote_other_session,
                    **kwargs: Any,
                ) -> Any:
                    await _delete_fn()
                    return await _orig_send(*args, **kwargs)

                monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, settings: None)
                monkeypatch.setattr(doc_mail, "send_document_email", _send_while_deleting)

                async with sessions() as db:
                    co = await db.scalar(
                        select(Company)
                        .options(selectinload(Company.bank_accounts))
                        .where(Company.id == cid)
                    )
                    assert co is not None
                    log, portal_url = await portal_service.send_company_document_email(
                        db,
                        storage,
                        company=co,
                        document_kind=DocumentEmailKind.TILBUD,
                        document_ref_id=quote_id,
                        recipient_email="mottaker@eksempel.no",
                        include_share_link=True,
                        include_pdf=True,
                    )
                    await db.commit()
                    assert log.status is DocumentEmailStatus.SENDT
                    assert portal_url is None

                monkeypatch.setattr(doc_mail, "send_document_email", orig_send)

                async with sessions() as verify_db:
                    saved_log = await verify_db.scalar(
                        select(DocumentEmailLog).where(
                            DocumentEmailLog.company_id == cid,
                            DocumentEmailLog.document_kind == DocumentEmailKind.TILBUD,
                            DocumentEmailLog.document_ref_id == quote_id,
                        )
                    )
                    assert saved_log is not None
                    assert saved_log.status is DocumentEmailStatus.SENDT
                    links = list(
                        await verify_db.scalars(
                            select(DocumentShareLink).where(
                                DocumentShareLink.company_id == cid,
                                DocumentShareLink.document_kind == ShareDocumentKind.TILBUD,
                                DocumentShareLink.quote_id == quote_id,
                            )
                        )
                    )
                    assert links == []
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 2. reverse_cashflow_voucher locks SalesDocument(ASC) for non-payment vouchers ------


def test_reverse_cashflow_voucher_locks_sales_documents_for_reminder_writeoff_and_refund(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reversing reminder, bad-debt, or credit-note refund locks affected SalesDocuments first."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    due = TODAY - timedelta(days=20)

    inv_rem = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )
    inv_wo = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )
    inv_cn = _create_issued_invoice(
        client,
        cid,
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
    )
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_cn['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "amount": inv_cn["gross_total"],
            "payment_method": "bank",
        },
    )
    assert pay.status_code == 201, pay.text
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_cn['id']}/kreditnota",
        json={},
    )
    assert cn.status_code == 201, cn.text
    cn_id = int(cn.json()["id"])
    ref = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_id}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "amount": inv_cn["gross_total"],
            "payment_method": "bank",
        },
    )
    assert ref.status_code == 201, ref.text
    refund_voucher_id = int(ref.json()["refunds"][0]["voucher_id"])

    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None
                rem_rec = await reminder_service.create_reminder(
                    db,
                    storage,
                    company=co,
                    document_pk=inv_rem["id"],
                    kind=ReminderKind.PURRING,
                    sent_date=TODAY,
                    fee_amount=Decimal("35.00"),
                    today=TODAY,
                )
                assert rem_rec.reminder.transaction_pk is not None
                rem_voucher_id = int(rem_rec.reminder.transaction_pk)

                wo_res = await reminder_service.write_off_invoice(
                    db,
                    company=co,
                    document_pk=inv_wo["id"],
                    written_off_on=TODAY,
                    today=TODAY,
                )
                wo_voucher_id = wo_res.voucher_id
                await db.commit()

            orig_reverse = ledger_service.reverse_cash_flow
            observed: list[tuple[int, bool, list[tuple[str, Any]]]] = []

            for label_voucher_id, expected_doc_ids in (
                (rem_voucher_id, [int(inv_rem["id"])]),
                (wo_voucher_id, [int(inv_wo["id"])]),
                (refund_voucher_id, sorted([int(inv_cn["id"]), cn_id])),
            ):
                locked_queries: list[tuple[str, Any]] = []

                async with sessions() as db:
                    co = await db.get(Company, cid)
                    assert co is not None
                    orig_exec = db.execute

                    async def _spy_execute(
                        stmt: Any,
                        *args: Any,
                        _orig: Any = orig_exec,
                        _locked: list[tuple[str, Any]] = locked_queries,
                        **kwargs: Any,
                    ) -> Any:
                        if getattr(stmt, "_for_update_arg", None) is not None:
                            sql = str(stmt)
                            if "sales_document" in sql:
                                _locked.append((sql, stmt.compile().params))
                        return await _orig(stmt, *args, **kwargs)

                    async def _spy_reverse(
                        session: AsyncSession,
                        *,
                        company: Company,
                        voucher_pk: int,
                        _locked: list[tuple[str, Any]] = locked_queries,
                        **kwargs: Any,
                    ) -> Transaction:
                        observed.append((voucher_pk, has_active_tx_locks(session), list(_locked)))
                        return await orig_reverse(
                            session, company=company, voucher_pk=voucher_pk, **kwargs
                        )

                    monkeypatch.setattr(db, "execute", _spy_execute)
                    monkeypatch.setattr(ledger_service, "reverse_cash_flow", _spy_reverse)

                    rev = await payment_service.reverse_cashflow_voucher(
                        db, company=co, voucher_pk=label_voucher_id
                    )
                    await db.commit()
                    assert rev.reverses_transaction_pk == label_voucher_id

                    last_vpk, had_locks, lock_stmts = observed[-1]
                    assert last_vpk == label_voucher_id
                    assert had_locks is True
                    assert len(lock_stmts) == 1
                    sql_text, params = lock_stmts[0]
                    assert "ORDER BY sales_document.id ASC" in sql_text
                    locked_param_values = next(
                        val for key, val in params.items() if isinstance(val, list)
                    )
                    assert locked_param_values == expected_doc_ids
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 3. write_off_invoice caps reclaimed VAT at remaining uncredited output VAT ---------


def test_write_off_invoice_caps_reclaimed_vat_at_uncredited_output_vat(
    client: TestClient,
    database_url: str,
) -> None:
    """Bad-debt tapPåKrav VAT reclamation must never exceed uncredited invoice output VAT."""
    company_data = signed_in_company(client)
    cid = company_data["id"]

    # Case A: Mixed invoice (1000 + 250 @ 25% = 1250; 1000 + 0 @ 0% = 1000; total = 2250, VAT = 250)
    # with a historical partial credit note at 15% (1000 + 150 = 1150; remaining VAT = 100,
    # remaining gross = 1100).
    inv_a = _create_issued_invoice(
        client,
        cid,
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Avgiftspliktig del",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            },
            {
                "description": "Unntatt del",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "5",
            },
        ],
    )

    # Case B: 0% invoice (1000 @ 0%) with a historical partial credit note carrying VAT
    # (500 + 125 = 625) -> net remaining output VAT is 0.00, so write-off reclaims 0.00 VAT.
    inv_b = _create_issued_invoice(
        client,
        cid,
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Fritatt salg",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "5",
            }
        ],
    )

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None
                doc_a = await db.get(SalesDocument, inv_a["id"])
                doc_b = await db.get(SalesDocument, inv_b["id"])
                assert doc_a is not None and doc_b is not None

                # Seed historical partial credit notes carrying mismatched VAT codes
                # (possible in pre-validation historical databases).
                cn_a = SalesDocument(
                    company_id=cid,
                    document_type=DocumentType.KREDITNOTA,
                    status=InvoiceStatus.UTSTEDT,
                    document_number="HIST-CN-A",
                    issue_date=TODAY,
                    issued_at=utc_now(),
                    credits_document_pk=doc_a.id,
                    party_id=doc_a.party_id,
                    buyer_name=doc_a.buyer_name,
                    buyer_country=doc_a.buyer_country,
                    seller_name=doc_a.seller_name,
                    seller_country=doc_a.seller_country,
                    seller_vat_registered=True,
                    currency_code="NOK",
                    lines=[
                        SalesDocumentLine(
                            line_no=1,
                            description="Historisk delkreditering 15%",
                            quantity=Decimal("1"),
                            unit_code="EA",
                            unit_price=Decimal("1000.00"),
                            discount_rate=Decimal("0"),
                            tax_code="31",
                            tax_rate=Decimal("0.15"),
                            income_account_number="3000",
                            net_amount=Decimal("1000.00"),
                            vat_amount=Decimal("150.00"),
                        )
                    ],
                )
                cn_b = SalesDocument(
                    company_id=cid,
                    document_type=DocumentType.KREDITNOTA,
                    status=InvoiceStatus.UTSTEDT,
                    document_number="HIST-CN-B",
                    issue_date=TODAY,
                    issued_at=utc_now(),
                    credits_document_pk=doc_b.id,
                    party_id=doc_b.party_id,
                    buyer_name=doc_b.buyer_name,
                    buyer_country=doc_b.buyer_country,
                    seller_name=doc_b.seller_name,
                    seller_country=doc_b.seller_country,
                    seller_vat_registered=True,
                    currency_code="NOK",
                    lines=[
                        SalesDocumentLine(
                            line_no=1,
                            description="Historisk delkreditering 25%",
                            quantity=Decimal("1"),
                            unit_code="EA",
                            unit_price=Decimal("500.00"),
                            discount_rate=Decimal("0"),
                            tax_code="3",
                            tax_rate=Decimal("0.25"),
                            income_account_number="3000",
                            net_amount=Decimal("500.00"),
                            vat_amount=Decimal("125.00"),
                        )
                    ],
                )
                db.add_all([cn_a, cn_b])
                await db.commit()

                res_a = await reminder_service.write_off_invoice(
                    db,
                    company=co,
                    document_pk=inv_a["id"],
                    written_off_on=TODAY,
                    reclaim_vat=True,
                    today=TODAY,
                )
                assert res_a.gross_written_off == Decimal("1100.00")
                assert res_a.vat_reclaimed == Decimal("100.00")
                assert res_a.net_loss == Decimal("1000.00")
                assert res_a.net_loss + res_a.vat_reclaimed == res_a.gross_written_off
                assert len(res_a.vat_lines) == 1
                assert res_a.vat_lines[0].vat_amount == Decimal("100.00")
                assert res_a.vat_lines[0].net_amount == Decimal("400.00")

                res_b = await reminder_service.write_off_invoice(
                    db,
                    company=co,
                    document_pk=inv_b["id"],
                    written_off_on=TODAY,
                    reclaim_vat=True,
                    today=TODAY,
                )
                assert res_b.gross_written_off == Decimal("375.00")
                assert res_b.vat_reclaimed == Decimal("0.00")
                assert res_b.net_loss == Decimal("375.00")
                assert res_b.vat_lines == ()
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 4. Customer group create/update acquire canonical Company FOR NO KEY UPDATE lock ---


def test_customer_group_create_and_update_acquire_canonical_locks_and_enforce_unicode_uniqueness(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """create/update customer group serialize via Company FOR NO KEY UPDATE."""
    company_data = signed_in_company(client)
    cid = company_data["id"]

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None
                orig_exec = db.execute
                orig_scalar = db.scalar
                locks_seen: list[tuple[str, bool]] = []

                async def _spy_exec(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                    for_upd = getattr(stmt, "_for_update_arg", None)
                    if for_upd is not None:
                        locks_seen.append((str(stmt), bool(getattr(for_upd, "key_share", False))))
                    return await orig_exec(stmt, *args, **kwargs)

                async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                    for_upd = getattr(stmt, "_for_update_arg", None)
                    if for_upd is not None:
                        locks_seen.append((str(stmt), bool(getattr(for_upd, "key_share", False))))
                    return await orig_scalar(stmt, *args, **kwargs)

                monkeypatch.setattr(db, "execute", _spy_exec)
                monkeypatch.setattr(db, "scalar", _spy_scalar)

                g1 = await mass_service.create_customer_group(db, company=co, name="Årskunder")
                assert any("company.id" in sql and ks for sql, ks in locks_seen)

                with pytest.raises(DuplicateCustomerGroupError):
                    await mass_service.create_customer_group(db, company=co, name="årskunder")

                g2 = await mass_service.create_customer_group(db, company=co, name="Månedskunder")
                locks_seen.clear()
                updated = await mass_service.update_customer_group(
                    db, company=co, group_id=g2.id, name="Kvartalskunder"
                )
                assert updated.name == "Kvartalskunder"
                # Canonical lock order: Company (FOR NO KEY UPDATE) -> CustomerGroup (FOR UPDATE)
                assert len(locks_seen) >= 2
                assert "company.id" in locks_seen[0][0] and locks_seen[0][1] is True
                assert "customer_group.id" in locks_seen[1][0] and locks_seen[1][1] is False

                with pytest.raises(DuplicateCustomerGroupError):
                    await mass_service.update_customer_group(
                        db, company=co, group_id=g1.id, name="kvartalskunder"
                    )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 5. Recurring sweeper 300s Neon floor & -0.00 line JSON normalization ---------------


def test_recurring_sweeper_clamps_interval_to_300s_and_templates_normalize_negative_zero(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """sweep_regularly never sleeps < 300s; validate_and_serialize_lines normalizes -0.00."""
    company_data = signed_in_company(client)
    cid = company_data["id"]

    class _FakeSettings:
        recurring_invoice_sweep_interval_seconds = 30

    monkeypatch.setattr(recurring_sweeper, "get_settings", _FakeSettings)
    monkeypatch.setattr(
        recurring_sweeper,
        "utc_now",
        lambda: datetime(2026, 6, 15, 2, 0, tzinfo=UTC),  # 04:00 Oslo (< 07:00, skips DB sweep)
    )

    seen_intervals: list[int] = []

    def _spy_aligned(interval_seconds: int) -> float:
        seen_intervals.append(interval_seconds)
        return float(interval_seconds)

    sleep_calls = 0

    async def _fake_sleep(_seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(recurring_sweeper, "seconds_until_aligned_tick", _spy_aligned)
    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)

    async def _exercise() -> None:
        with pytest.raises(asyncio.CancelledError):
            await recurring_sweeper.sweep_regularly(
                lambda: None,  # type: ignore[arg-type,return-value]
                lambda: None,  # type: ignore[arg-type,return-value]
            )
        assert seen_intervals == [300]

        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None
                encoded = await recurring_service.validate_and_serialize_lines(
                    db,
                    co,
                    [
                        LineInput(
                            description="Gratis tjeneste",
                            quantity=Decimal("1"),
                            unit_price=Decimal("-0.00"),
                            tax_code="3",
                            discount_rate=Decimal("-0.00"),
                        )
                    ],
                )
                rows = json.loads(encoded)
                assert len(rows) == 1
                assert not rows[0]["unit_price"].startswith("-")
                assert not rows[0]["discount_rate"].startswith("-")
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 6. Closed company rejected with CompanyNotFoundError on all Company locks ----------


def test_closed_company_rejected_with_company_not_found_on_all_company_locks(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
) -> None:
    """All Company FOR NO KEY UPDATE locks enforce Company.closed_at.is_(None)."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None
                group = await mass_service.create_customer_group(db, company=co, name="Aktive")
                group_id = group.id
                co.closed_at = utc_now()
                await db.commit()

            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None

                with pytest.raises(CompanyNotFoundError):
                    await mass_service.upsert_auto_purring_plan(
                        db,
                        company=co,
                        enabled=True,
                        reminder_days_after_due=7,
                        purring_days_after_due=14,
                        inkassovarsel_days_after_due=28,
                        include_default_interest=False,
                        auto_email_via_eea=False,
                    )

                with pytest.raises(CompanyNotFoundError):
                    await mass_service.run_due_auto_purring(
                        db,
                        storage,
                        company=co,
                        send_emails=False,
                        today=TODAY,
                    )

                with pytest.raises(CompanyNotFoundError):
                    await mass_service.create_customer_group(db, company=co, name="Stengt")

                with pytest.raises(CompanyNotFoundError):
                    await mass_service.update_customer_group(
                        db, company=co, group_id=group_id, name="Endret"
                    )

                # Exercise mass_purring.update_purreplan's agent-key Company lock directly.
                dummy_user = User(id=1, email="owner@example.no", full_name="Owner")
                dummy_membership = CompanyMembership(
                    user_id=1, company_id=co.id, role=OrganizationRole.OWNER
                )
                dummy_key = AgentKey(
                    id=1,
                    user_id=1,
                    company_id=co.id,
                    name="agent",
                )
                ctx = CompanyContext(company=co, membership=dummy_membership, agent_key=dummy_key)
                post_stub = type("_Mail", (), {"configured": False})()
                payload = UpdateAutoPurringPlanRequest(
                    enabled=True,
                    reminder_days_after_due=7,
                    purring_days_after_due=14,
                    inkassovarsel_days_after_due=28,
                    include_default_interest=False,
                    auto_email_via_eea=False,
                )
                with pytest.raises(CompanyNotFoundError):
                    await mass_purring_api.update_purreplan(
                        payload=payload,
                        context=ctx,
                        user=dummy_user,
                        post=post_stub,
                        db=db,
                    )
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 7. execute_template post-lock on_delivery_planned callback -------------------------


def test_execute_template_on_delivery_planned_runs_post_lock_with_resolved_channels(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """on_delivery_planned runs under FOR UPDATE with resolved (send_ehf, send_email)."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    storage = LocalDocumentStorage(tmp_path / "bilag")

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea.local")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@selger.no")
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _fake_quota(*args: Any, **kwargs: Any) -> None:
        return None

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None
                co.email = "svar@selger.no"
                co.recurring_setup_completed_at = utc_now()
                db.add(
                    PeppolRegistration(
                        company_id=co.id,
                        remote_company_id="test-entity-1",
                        orgnr=co.orgnr or "999888777",
                        verified_at=utc_now(),
                    )
                )
                customer = await party_service.create_party(
                    db,
                    company=co,
                    party_type=PartyType.KUNDE,
                    name="Peppol Kunde AS",
                    orgnr="988888885",
                    email="kunde@eksempel.no",
                    country="NO",
                )
                await db.flush()
                tpl = await recurring_service.create_recurring(
                    db,
                    company=co,
                    party_id=customer.id,
                    title="Auto-kanal test",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=TODAY,
                    lines=[
                        LineInput(
                            description="Abonnement",
                            quantity=Decimal("1"),
                            unit_price=Decimal("500.00"),
                            tax_code="3",
                        )
                    ],
                    automation_mode=RecurringAutomationMode.AUTO_SEND,
                    delivery_channel=RecurringDeliveryChannel.AUTO,
                    recipient_email="kunde@eksempel.no",
                )
                await db.commit()
                tpl_id = tpl.id

            # Case A: channel=auto resolves to EHF-only (send_ehf=True, send_email=False).
            async def _can_receive_true(_orgnr: str, *, credit_note: bool = False) -> bool:
                return True

            monkeypatch.setattr(peppol_smp, "can_receive", _can_receive_true)
            monkeypatch.setattr(peppol_service, "require_ehf_monthly_quota", _fake_quota)
            monkeypatch.setattr(
                "myntos.domain.faktura.recurring.runner._dispatch_recurring_ehf",
                lambda *a, **kw: asyncio.sleep(0, result=(True, False, None)),
            )

            observed: list[tuple[int, bool, bool, bool]] = []
            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None

                def _cb(locked_tpl: RecurringInvoice, send_ehf: bool, send_email: bool) -> None:
                    observed.append((locked_tpl.id, has_active_tx_locks(db), send_ehf, send_email))

                res = await recurring_service.execute_template(
                    db,
                    storage,
                    company=co,
                    recurring_id=tpl_id,
                    trigger=RecurringRunTrigger.MANUELL,
                    commit_before_delivery=False,
                    on_delivery_planned=_cb,
                )
                assert res.document.is_issued
                assert observed == [(tpl_id, True, True, False)]
                await db.rollback()

            # Case B: channel=auto resolves to email-only and callback raises before issuing.
            async def _can_receive_false(_orgnr: str, *, credit_note: bool = False) -> bool:
                return False

            monkeypatch.setattr(peppol_smp, "can_receive", _can_receive_false)

            class _StopBeforeIssueError(RuntimeError):
                pass

            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None
                docs_before = list(
                    await db.scalars(
                        select(SalesDocument.id).where(SalesDocument.company_id == cid)
                    )
                )

                def _abort_email(
                    locked_tpl: RecurringInvoice, send_ehf: bool, send_email: bool
                ) -> None:
                    assert has_active_tx_locks(db) is True
                    assert send_ehf is False
                    assert send_email is True
                    raise _StopBeforeIssueError("blocked")

                with pytest.raises(_StopBeforeIssueError):
                    await recurring_service.execute_template(
                        db,
                        storage,
                        company=co,
                        recurring_id=tpl_id,
                        trigger=RecurringRunTrigger.MANUELL,
                        commit_before_delivery=False,
                        on_delivery_planned=_abort_email,
                    )
                await db.rollback()

            async with sessions() as verify_db:
                docs_after = list(
                    await verify_db.scalars(
                        select(SalesDocument.id).where(SalesDocument.company_id == cid)
                    )
                )
                assert docs_after == docs_before
                reloaded_tpl = await verify_db.get(RecurringInvoice, tpl_id)
                assert reloaded_tpl is not None
                assert reloaded_tpl.next_issue_date == TODAY
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


# --- 8. Defense-in-depth _MAX_PG_INT32 guards on non-API domain entry points ------------


def test_domain_int32_pk_guards_raise_clean_404_errors(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
) -> None:
    """Out-of-range int32 IDs raise domain 404s cleanly before hitting PostgreSQL INT4."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
    )
    storage = LocalDocumentStorage(tmp_path / "bilag")
    huge_id = 2_147_483_648

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None
                group = await mass_service.create_customer_group(db, company=co, name="Int32Test")
                await db.flush()

                for bad_id in (0, -5, huge_id):
                    with pytest.raises(RecurringInvoiceNotFoundError):
                        await recurring_service.get_recurring(db, company=co, recurring_id=bad_id)
                    with pytest.raises(RecurringInvoiceNotFoundError):
                        await recurring_service.generate_draft(db, company=co, recurring_id=bad_id)
                    with pytest.raises(RecurringInvoiceNotFoundError):
                        await recurring_service.execute_template(
                            db, storage, company=co, recurring_id=bad_id
                        )
                    with pytest.raises(InvoiceNotFoundError):
                        await payment_service.register_payment(
                            db,
                            company=co,
                            document_pk=bad_id,
                            paid_on=TODAY,
                            amount=Decimal("100.00"),
                        )
                    with pytest.raises(InvoiceNotFoundError):
                        await payment_service.register_credit_note_refund(
                            db,
                            company=co,
                            credit_note_pk=bad_id,
                            refunded_on=TODAY,
                            amount=Decimal("100.00"),
                        )
                    with pytest.raises(InvoiceNotFoundError):
                        await payment_service.reverse_payment(
                            db, company=co, document_pk=bad_id, voucher_pk=1
                        )
                    with pytest.raises(PaymentNotFoundError):
                        await payment_service.reverse_payment(
                            db, company=co, document_pk=inv["id"], voucher_pk=bad_id
                        )
                    with pytest.raises(InvoiceNotFoundError):
                        await payment_service.reverse_all_payments(
                            db, company=co, document_pk=bad_id
                        )
                    with pytest.raises(VoucherNotFoundError):
                        await payment_service.reverse_cashflow_voucher(
                            db, company=co, voucher_pk=bad_id
                        )
                    with pytest.raises(InvoiceNotFoundError):
                        await reminder_service.create_reminder(
                            db,
                            storage,
                            company=co,
                            document_pk=bad_id,
                            kind=ReminderKind.BETALINGSPAMINNELSE,
                            today=TODAY,
                        )
                    with pytest.raises(ReminderNotFoundError):
                        await reminder_service.get_reminder_pdf(
                            db, storage, company=co, document_pk=inv["id"], reminder_id=bad_id
                        )
                    with pytest.raises(InvoiceNotFoundError):
                        await reminder_service.write_off_invoice(
                            db, company=co, document_pk=bad_id, today=TODAY
                        )
                    with pytest.raises(CustomerGroupNotFoundError):
                        await mass_service.get_customer_group(db, company=co, group_id=bad_id)
                    with pytest.raises(CustomerGroupNotFoundError):
                        await mass_service.update_customer_group(
                            db, company=co, group_id=bad_id, name="X"
                        )
                    with pytest.raises(CustomerGroupNotFoundError):
                        await mass_service.add_group_members(
                            db, company=co, group_id=bad_id, party_ids=[1]
                        )
                    with pytest.raises(CustomerGroupNotFoundError):
                        await mass_service.remove_group_member(
                            db, company=co, group_id=group.id, party_id=bad_id
                        )
                    with pytest.raises(ShareLinkNotFoundError):
                        await portal_service.revoke_share_link(db, company=co, link_id=bad_id)
                    assert (
                        await portal_service.list_share_links(
                            db, company=co, sales_document_id=bad_id
                        )
                        == []
                    )
                    assert (
                        await portal_service.list_share_links(db, company=co, quote_id=bad_id) == []
                    )
                    with pytest.raises(InvoiceNotFoundError):
                        await portal_service.delete_extra_attachment(
                            db, storage, company=co, document_pk=bad_id, attachment_id=1
                        )
                    with pytest.raises(InvoiceExtraAttachmentNotFoundError):
                        await portal_service.delete_extra_attachment(
                            db, storage, company=co, document_pk=inv["id"], attachment_id=bad_id
                        )
                    with pytest.raises(InvoiceExtraAttachmentNotFoundError):
                        await portal_service.get_extra_attachment_bytes(
                            db, storage, company=co, document_pk=inv["id"], attachment_id=bad_id
                        )
                await db.rollback()
        finally:
            await engine.dispose()

    asyncio.run(_exercise())
