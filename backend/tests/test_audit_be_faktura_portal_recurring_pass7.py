"""Pass-7 audit regression tests for be-faktura-portal-recurring.

Covers:
- Canonical lock order: auto-seeding optional accounts BEFORE locking a single
  FinancialYear in create_reminder, write_off_invoice, and transfer_payments_between_invoices
- Refusing deactivated FX accounts (8060/8160) in transfer_payments_between_invoices
- Pre-locking both gl_posting_date and transaction_date years in payment reallocation
  reversal chains before acquiring Journal FOR UPDATE locks
- Clean 409 domain refusals (NotPayableError / NotRefundableError) when FX partial
  credit notes or payments leave 0.00 NOK carrying value on account 1500
- Read-only GL booking preflight in automated auto-purring (manual=False) so locked
  periods, closed years, or inactive accounts never email unbookable fee demands
- Concurrent delete and expiry handling in get_public_document (clean 404/400, no 500)
- Pre-checking MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES before downloading R2 extra blobs
- Rejecting oversized extended line amounts and document_discount_amount > line subtotal
  on recurring template create, update, and preview
- Failing fast without redundant locked Norges Bank HTTP calls when FX prefetch returns
  None in recurring execute_template
- Preserving partial BCC refusal/suppression warnings on RecurringInvoiceRun without
  falsely reporting BCC delivered, and logging uncertain outcomes in sweep_regularly
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.db.session import has_active_tx_locks
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import (
    InvalidDiscountError,
    InvalidLineError,
    InvalidRecurringInvoiceError,
    NotPayableError,
    NotRefundableError,
)
from myntos.domain.faktura.models import (
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringRunStatus,
    RecurringRunTrigger,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.payments import reversals as payment_reversals
from myntos.domain.faktura.portal_errors import (
    InvalidPortalRequestError,
    ShareLinkInactiveError,
    ShareLinkNotFoundError,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
    InvoiceExtraAttachment,
    ShareDocumentKind,
)
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.domain.faktura.recurring import sweeper as recurring_sweeper
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger import kontoplan, period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_ACCOUNT,
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    REMINDER_FEE_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company, Transaction
from myntos.integrations import norgesbank
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company

TODAY = payment_service.today_in_norway()


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _run_in_db(database_url: str, fn: Any) -> Any:
    async def _runner() -> Any:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                result = await fn(db)
                await db.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(_runner())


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


# --- 1. Canonical lock order: ensure_seeded_account BEFORE ensure_financial_year --------


def test_seed_accounts_before_financial_year_lock_in_reminders_write_off_and_transfer(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Optional accounts must be seeded before locking a single FinancialYear."""
    company = signed_in_company(client)
    cid = company["id"]
    due = TODAY - timedelta(days=20)
    inv1 = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )
    inv2 = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )
    inv_fx = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="10.00",
        exchange_rate_date=(TODAY - timedelta(days=10)).isoformat(),
        issue_date=(TODAY - timedelta(days=10)).isoformat(),
        delivery_date=(TODAY - timedelta(days=10)).isoformat(),
        due_date=(TODAY + timedelta(days=4)).isoformat(),
        lines=[
            {
                "description": "EUR tjeneste",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_fx['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "1000.00",
            "settled_foreign_amount": "100.00",
            "payment_method": "bank",
        },
    )
    assert pay.status_code == 201, pay.text
    repl_fx = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="11.00",
        exchange_rate_date=TODAY.isoformat(),
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "EUR tjeneste",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )

    events: list[str] = []
    orig_seed = kontoplan.ensure_seeded_account
    orig_fy = ledger_service.ensure_financial_year

    async def _spy_seed(db: AsyncSession, *, company: Company, number: str) -> Account:
        events.append(f"seed:{number}")
        return await orig_seed(db, company=company, number=number)

    async def _spy_fy(db: AsyncSession, company: Company, year: int, *, on: Any = None) -> Any:
        events.append(f"fy:{year}")
        return await orig_fy(db, company, year, on=on)

    monkeypatch.setattr(kontoplan, "ensure_seeded_account", _spy_seed)
    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_fy)

    storage = LocalDocumentStorage(tmp_path)

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None

        # A: create_reminder with fee + interest
        events.clear()
        await reminder_service.create_reminder(
            db,
            storage,
            company=co,
            document_pk=inv1["id"],
            kind=ReminderKind.PURRING,
            sent_date=TODAY,
            include_interest=True,
            today=TODAY,
        )
        first_fy = next(i for i, e in enumerate(events) if e.startswith("fy:"))
        seed_indices = [i for i, e in enumerate(events) if e.startswith("seed:")]
        assert seed_indices and all(i < first_fy for i in seed_indices), events

        # B: write_off_invoice
        events.clear()
        await reminder_service.write_off_invoice(
            db,
            company=co,
            document_pk=inv2["id"],
            written_off_on=TODAY,
            today=TODAY,
        )
        first_fy = next(i for i, e in enumerate(events) if e.startswith("fy:"))
        assert events.index(f"seed:{BAD_DEBT_ACCOUNT}") < first_fy, events

        # C: transfer_payments_between_invoices with FX difference
        events.clear()
        orig_doc = await faktura_service.get_document(db, company=co, document_pk=inv_fx["id"])
        repl_doc = await faktura_service.get_document(db, company=co, document_pk=repl_fx["id"])
        settlement = await payment_service.settlement_of(db, company=co, document=orig_doc)
        assert settlement is not None
        await payment_service.transfer_payments_between_invoices(
            db,
            company=co,
            original=orig_doc,
            replacement=repl_doc,
            settlement=settlement,
            transfer_date=TODAY,
        )
        first_fy = next(i for i, e in enumerate(events) if e.startswith("fy:"))
        assert events.index(f"seed:{FX_LOSS_ACCOUNT}") < first_fy, events

    _run_in_db(database_url, _run)


# --- 2. transfer_payments_between_invoices refuses deactivated FX accounts --------------


def test_transfer_payments_rejects_deactivated_fx_accounts(
    client: TestClient,
    database_url: str,
) -> None:
    """Deactivated 8060/8160 accounts must raise InactiveAccountError on FX reallocation."""
    company = signed_in_company(client)
    cid = company["id"]
    inv_fx = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="10.00",
        exchange_rate_date=(TODAY - timedelta(days=5)).isoformat(),
        issue_date=(TODAY - timedelta(days=5)).isoformat(),
        delivery_date=(TODAY - timedelta(days=5)).isoformat(),
        due_date=(TODAY + timedelta(days=9)).isoformat(),
        lines=[{"description": "EUR", "quantity": "1", "unit_price": "100.00", "tax_code": "0"}],
    )
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_fx['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "1000.00",
            "settled_foreign_amount": "100.00",
            "payment_method": "bank",
        },
    )
    assert pay.status_code == 201, pay.text
    repl_gain = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="9.50",
        exchange_rate_date=TODAY.isoformat(),
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[{"description": "EUR", "quantity": "1", "unit_price": "100.00", "tax_code": "0"}],
    )

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        fx_gain = await kontoplan.ensure_seeded_account(db, company=co, number=FX_GAIN_ACCOUNT)
        fx_gain.is_active = False
        await db.flush()

        orig_doc = await faktura_service.get_document(db, company=co, document_pk=inv_fx["id"])
        repl_doc = await faktura_service.get_document(db, company=co, document_pk=repl_gain["id"])
        settlement = await payment_service.settlement_of(db, company=co, document=orig_doc)
        assert settlement is not None

        with pytest.raises(InactiveAccountError, match=FX_GAIN_ACCOUNT):
            await payment_service.transfer_payments_between_invoices(
                db,
                company=co,
                original=orig_doc,
                replacement=repl_doc,
                settlement=settlement,
                transfer_date=TODAY,
            )

    _run_in_db(database_url, _run)


# --- 3. _prelock_years_and_journals guards transaction_date as well as gl_posting_date --


def test_reallocation_chain_prelock_guards_transaction_date_year(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_prelock_years_and_journals must guard both gl_posting_date and transaction_date."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
    )
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": inv["gross_total"], "payment_method": "bank"},
    )
    assert pay.status_code == 201, pay.text
    voucher_id = int(pay.json()["payments"][0]["voucher_id"])

    seen_guards: list[tuple[int, date]] = []
    orig_fy = ledger_service.ensure_financial_year

    async def _spy_fy(db: AsyncSession, co: Company, year: int, *, on: date | None = None) -> Any:
        assert on is not None
        seen_guards.append((year, on))
        return await orig_fy(db, co, year, on=on)

    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_fy)

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        tx = await db.get(Transaction, voucher_id)
        assert tx is not None
        # Simulate a voucher whose transaction_date differs from gl_posting_date.
        earlier_day = date(TODAY.year, 1, 2)
        if earlier_day == tx.gl_posting_date:
            earlier_day = date(TODAY.year, 1, 3)
        tx.transaction_date = earlier_day
        await db.flush()

        seen_guards.clear()
        await payment_reversals._prelock_years_and_journals(
            db, company=co, seed_voucher_pks=[voucher_id]
        )
        assert (tx.financial_year, tx.gl_posting_date) in seen_guards
        assert (earlier_day.year, earlier_day) in seen_guards
        assert seen_guards == sorted(seen_guards)

    _run_in_db(database_url, _run)


# --- 4. FX 0.00 NOK carrying value gives clean 409 domain refusals ----------------------


def test_fx_zero_carrying_nok_gives_clean_not_payable_and_not_refundable_errors(
    client: TestClient,
    database_url: str,
) -> None:
    """Zero remaining NOK carrying balance on FX invoice/credit note raises clean 409."""
    company = signed_in_company(client)
    cid = company["id"]

    # Case A: 1.01 EUR @ 10.10 = 10.20 NOK; 20 partial credit notes of 0.05 EUR @ 10.10
    # = 0.51 NOK each -> 1.00 EUR / 10.20 NOK credited -> leaves 0.01 EUR / 0.00 NOK!
    inv_a = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="10.10",
        exchange_rate_date=TODAY.isoformat(),
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[{"description": "FX", "quantity": "1", "unit_price": "1.01", "tax_code": "0"}],
    )
    for _ in range(20):
        cn = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/kreditnota",
            json={
                "lines": [
                    {
                        "description": "Del",
                        "quantity": "1",
                        "unit_price": "0.05",
                        "tax_code": "0",
                    }
                ]
            },
        )
        assert cn.status_code == 201, cn.text

    # Case B: 10.00 SEK @ 1.004 = 10.04 NOK; 9 partial payments of 1.00 SEK -> 1.00 NOK each
    # (9.00 SEK / 9.00 NOK paid); partial CN of 1.01 SEK -> 1.01 NOK credited ->
    # net_paid_excess = 0.01 SEK, net_paid_excess_nok = max(0, 9.00 + 1.01 - 10.04) = 0.00 NOK!
    inv_b = _create_issued_invoice(
        client,
        cid,
        currency_code="SEK",
        exchange_rate="1.004",
        exchange_rate_date=TODAY.isoformat(),
        issue_date=TODAY.isoformat(),
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[{"description": "SEK", "quantity": "1", "unit_price": "10.00", "tax_code": "0"}],
    )
    for _ in range(9):
        p = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv_b['id']}/innbetalinger",
            json={
                "paid_on": TODAY.isoformat(),
                "paid_nok": "1.00",
                "settled_foreign_amount": "1.00",
                "payment_method": "bank",
            },
        )
        assert p.status_code == 201, p.text
    cn_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b['id']}/kreditnota",
        json={
            "lines": [
                {"description": "Del SEK", "quantity": "1", "unit_price": "1.01", "tax_code": "0"}
            ]
        },
    )
    assert cn_b.status_code == 201, cn_b.text
    cn_b_id = int(cn_b.json()["id"])

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None

        with pytest.raises(NotPayableError, match="0,00 kr"):
            await payment_service.register_payment(
                db,
                company=co,
                document_pk=inv_a["id"],
                paid_on=TODAY,
                paid_nok=Decimal("0.10"),
                settled_foreign_amount=Decimal("0.01"),
                today=TODAY,
            )

        with pytest.raises(NotRefundableError, match="0,00 kr"):
            await payment_service.register_credit_note_refund(
                db,
                company=co,
                credit_note_pk=cn_b_id,
                refunded_on=TODAY,
                paid_nok=Decimal("0.01"),
                settled_foreign_amount=Decimal("0.01"),
                today=TODAY,
            )

    _run_in_db(database_url, _check)


# --- 5. Automated auto-purring preflight checks GL bookability BEFORE emailing ----------


def test_automated_auto_purring_skips_before_email_when_period_locked_or_account_inactive(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Automated sweep must never email fee/interest demands when GL booking is blocked."""
    company = signed_in_company(client)
    cid = company["id"]
    due_purring = TODAY - timedelta(days=20)
    inv_fee = _create_issued_invoice(
        client,
        cid,
        issue_date=(due_purring - timedelta(days=14)).isoformat(),
        delivery_date=(due_purring - timedelta(days=14)).isoformat(),
        due_date=due_purring.isoformat(),
    )
    due_informal = TODAY - timedelta(days=9)
    inv_informal = _create_issued_invoice(
        client,
        cid,
        issue_date=(due_informal - timedelta(days=14)).isoformat(),
        delivery_date=(due_informal - timedelta(days=14)).isoformat(),
        due_date=due_informal.isoformat(),
    )

    emailed_docs: list[int] = []

    async def _fake_staged_email(
        db: AsyncSession,
        storage: Any,
        *,
        company: Company,
        document: SalesDocument,
        preview: Any,
        recipient_email: str,
        **kwargs: Any,
    ) -> tuple[DocumentEmailLog, str | None]:
        emailed_docs.append(document.id)
        log = DocumentEmailLog(
            company_id=company.id,
            document_kind=DocumentEmailKind.PURRING,
            document_ref_id=portal_delivery.staged_purring_ref_id(document.id, preview.sequence_no),
            recipient_email=recipient_email,
            subject="Purring",
            status=DocumentEmailStatus.SENDT,
            sent_at=utc_now(),
        )
        db.add(log)
        await db.flush()
        return log, "https://myntos.no/vis-dokument/#token=test"

    monkeypatch.setattr(mass_service.auto_purring, "is_eea_doc_mail_configured", lambda: True)
    monkeypatch.setattr(portal_delivery, "send_staged_purring_email", _fake_staged_email)

    storage = LocalDocumentStorage(tmp_path)

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await mass_service.upsert_auto_purring_plan(
            db,
            company=co,
            enabled=True,
            reminder_days_after_due=7,
            purring_days_after_due=15,
            inkassovarsel_days_after_due=30,
            include_default_interest=True,
            auto_email_via_eea=True,
        )
        # Lock current month -> fee-bearing purring (inv_fee) must skip BEFORE emailing,
        # while informal betalingspaminnelse (inv_informal, no GL voucher) still succeeds!
        await period_locks.lock_month(db, company=co, year=TODAY.year, month=TODAY.month)
        await db.commit()

        res_locked = await mass_service.run_due_auto_purring(
            db,
            storage,
            company=co,
            recipient_emails={
                inv_fee["id"]: "kunde1@eksempel.no",
                inv_informal["id"]: "kunde2@eksempel.no",
            },
            send_emails=True,
            today=TODAY,
            manual=False,
        )
        assert inv_fee["id"] in res_locked.skipped_document_ids
        assert inv_fee["id"] not in emailed_docs
        assert [c.document_id for c in res_locked.created] == [inv_informal["id"]]
        assert emailed_docs == [inv_informal["id"]]

        # Unlock period, but deactivate 3900 (purregebyr) -> inv_fee still skipped BEFORE email!
        await period_locks.unlock_month(
            db, company=co, year=TODAY.year, month=TODAY.month, reason="Test"
        )
        fee_acct = await kontoplan.ensure_seeded_account(
            db, company=co, number=REMINDER_FEE_ACCOUNT
        )
        fee_acct.is_active = False
        await db.commit()

        emailed_docs.clear()
        res_inactive = await mass_service.run_due_auto_purring(
            db,
            storage,
            company=co,
            document_ids=[inv_fee["id"]],
            recipient_emails={inv_fee["id"]: "kunde1@eksempel.no"},
            send_emails=True,
            today=TODAY,
            manual=False,
        )
        assert res_inactive.created == ()
        assert inv_fee["id"] in res_inactive.skipped_document_ids
        assert emailed_docs == []
        # Zero orphaned negative-ref DocumentEmailLog rows for inv_fee.
        orphan_logs = list(
            await db.scalars(
                select(DocumentEmailLog).where(
                    DocumentEmailLog.company_id == co.id,
                    DocumentEmailLog.document_ref_id < 0,
                )
            )
        )
        assert orphan_logs == []

    _run_in_db(database_url, _run)


# --- 6. Public portal concurrent delete & expiry handling -------------------------------


def test_public_portal_get_document_handles_concurrent_delete_and_expiry_cleanly(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent link deletion returns 404 (never 500) and concurrent expiry returns 400."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        link_del, tok_del, _ = await portal_service.create_share_link(
            db,
            company=co,
            document_kind=ShareDocumentKind.FAKTURA,
            sales_document_id=inv["id"],
        )
        link_exp, tok_exp, _ = await portal_service.create_share_link(
            db,
            company=co,
            document_kind=ShareDocumentKind.FAKTURA,
            sales_document_id=inv["id"],
            expires_in_days=1,
        )
        await db.commit()

        orig_load_co = portal_service._load_company_for_link

        # Case A: link cascade-deleted between _resolve_active_link and UPDATE.
        async def _delete_link_mid_flight(session: AsyncSession, company_id: int) -> Company:
            loaded = await orig_load_co(session, company_id)
            await session.execute(
                delete(DocumentShareLink).where(DocumentShareLink.id == link_del.id)
            )
            return loaded

        monkeypatch.setattr(portal_service, "_load_company_for_link", _delete_link_mid_flight)
        with pytest.raises(ShareLinkNotFoundError):
            await portal_service.get_public_document(db, tok_del, record_view=True)

        # Case B: link expires right before UPDATE -> view_count stays 0, raises 400 inactive.
        async def _expire_link_mid_flight(session: AsyncSession, company_id: int) -> Company:
            loaded = await orig_load_co(session, company_id)
            row = await session.get(DocumentShareLink, link_exp.id)
            assert row is not None
            row.expires_at = utc_now() - timedelta(seconds=5)
            await session.flush()
            return loaded

        monkeypatch.setattr(portal_service, "_load_company_for_link", _expire_link_mid_flight)
        with pytest.raises(ShareLinkInactiveError):
            await portal_service.get_public_document(db, tok_exp, record_view=True)

        refreshed = await db.scalar(
            select(DocumentShareLink)
            .where(DocumentShareLink.id == link_exp.id)
            .execution_options(populate_existing=True)
        )
        assert refreshed is not None
        assert refreshed.view_count == 0

    _run_in_db(database_url, _run)


# --- 7. Extra attachment total email cap checked BEFORE downloading R2 blobs ------------


def test_send_company_document_email_checks_attachment_size_cap_before_loading_blobs(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized extra attachment sets must fail 422 before pulling > 20 MB from storage."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)

    class _CountingStorage(LocalDocumentStorage):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.loaded_keys: list[str] = []

        async def load(self, key: str) -> bytes:
            self.loaded_keys.append(key)
            return await super().load(key)

    storage = _CountingStorage(tmp_path)
    monkeypatch.setattr(portal_delivery, "is_eea_doc_mail_configured", lambda: True)

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        eight_mb = 8 * 1024 * 1024
        keys: list[str] = []
        for idx in range(3):
            key = await storage.save(
                content=b"%PDF-1.4\nplaceholder",
                filename=f"vedlegg-{idx}.pdf",
                content_type="application/pdf",
            )
            keys.append(key)
            db.add(
                InvoiceExtraAttachment(
                    company_id=co.id,
                    sales_document_id=inv["id"],
                    filename=f"vedlegg-{idx}.pdf",
                    content_type="application/pdf",
                    size_bytes=eight_mb,
                    storage_key=key,
                    sha256="a" * 64,
                )
            )
        await db.flush()

        with pytest.raises(InvalidPortalRequestError, match="20 MB"):
            await portal_service.send_company_document_email(
                db,
                storage,
                company=co,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=inv["id"],
                recipient_email="kunde@eksempel.no",
                include_pdf=True,
                include_extra_attachments=True,
            )
        # None of the 3 oversized blobs (24 MB > 20 MB cap) should have been loaded from R2!
        assert not any(k in storage.loaded_keys for k in keys)

    _run_in_db(database_url, _run)


# --- 8. Recurring validation: extended line cap & discount <= line subtotal -------------


def test_recurring_validation_rejects_excessive_extended_line_and_discount_exceeding_subtotal(
    client: TestClient,
    database_url: str,
) -> None:
    """Recurring create, update, and preview reject invalid extended amounts & over-discounts."""
    company = signed_in_company(client)
    cid = company["id"]
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Testkunde AS", "email": "kunde@test.no"},
    )
    assert cust.status_code == 201, cust.text
    party_id = int(cust.json()["id"])

    async def _run(db: AsyncSession) -> None:
        co = await db.scalar(
            select(Company).options(selectinload(Company.bank_accounts)).where(Company.id == cid)
        )
        assert co is not None
        co.email = "faktura@selskap.no"
        co.recurring_setup_completed_at = utc_now()
        await db.flush()

        # A: quantity * unit_price exceeds _MAX_MONEY_AMOUNT even with 100% discount
        huge_line = [
            LineInput(
                description="Overflow",
                quantity=Decimal("1000000"),
                unit_price=Decimal("10000000"),
                tax_code="3",
                discount_rate=Decimal("1"),
            )
        ]
        with pytest.raises(InvalidLineError, match="for høyt"):
            await recurring_service.create_recurring(
                db,
                company=co,
                party_id=party_id,
                title="Huge",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=TODAY,
                lines=huge_line,
            )

        # B: document_discount_amount > positive_line_sum rejected on create & preview
        normal_line = [
            LineInput(
                description="Abonnement",
                quantity=Decimal("1"),
                unit_price=Decimal("500.00"),
                tax_code="3",
            )
        ]
        with pytest.raises(InvalidDiscountError, match="linjesummen"):
            await recurring_service.create_recurring(
                db,
                company=co,
                party_id=party_id,
                title="OverDiscount",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=TODAY,
                lines=normal_line,
                document_discount_amount=Decimal("600.00"),
            )

        spec_over = recurring_preview.RecurringPreviewSpec(
            party_id=party_id,
            title="PreviewOver",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            lines=tuple(normal_line),
            document_discount_amount=Decimal("600.00"),
        )
        with pytest.raises(InvalidDiscountError, match="linjesummen"):
            await recurring_service.preview_recurring(
                db, company=co, spec=spec_over, check_peppol_smp=False
            )

        # C: update_recurring rejects raising discount above lines or shrinking lines below discount
        tpl = await recurring_service.create_recurring(
            db,
            company=co,
            party_id=party_id,
            title="Gyldig",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            lines=normal_line,
            document_discount_amount=Decimal("400.00"),
        )
        with pytest.raises(InvalidDiscountError, match="linjesummen"):
            await recurring_service.update_recurring(
                db,
                company=co,
                recurring_id=tpl.id,
                document_discount_amount=Decimal("550.00"),
            )
        with pytest.raises(InvalidDiscountError, match="linjesummen"):
            await recurring_service.update_recurring(
                db,
                company=co,
                recurring_id=tpl.id,
                lines=[
                    LineInput(
                        description="Mindre linje",
                        quantity=Decimal("1"),
                        unit_price=Decimal("200.00"),
                        tax_code="3",
                    )
                ],
            )

    _run_in_db(database_url, _run)


# --- 9. Recurring execute_template fails fast when FX prefetch returns None -------------


def test_recurring_execute_template_fails_fast_when_fx_prefetch_returns_none(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing FX rate must fail fast before creating a draft or re-calling HTTP under lock."""
    company = signed_in_company(client)
    cid = company["id"]
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Euro Kunde GmbH", "email": "euro@kunde.de"},
    )
    assert cust.status_code == 201, cust.text
    party_id = int(cust.json()["id"])

    fx_calls: list[bool] = []

    async def _fake_rate_for(currency_code: str, *, on: date) -> Any:
        raise norgesbank.RateUnavailableError("simulated outage")

    from myntos.domain.faktura.recurring import runner as recurring_runner
    from myntos.domain.faktura.service import validation as faktura_validation

    orig_prefetch = faktura_validation.prefetch_norgesbank_rate

    async def _spy_prefetch(db: AsyncSession, *, currency_code: str, on: date) -> Any:
        fx_calls.append(has_active_tx_locks(db))
        return await orig_prefetch(db, currency_code=currency_code, on=on)

    monkeypatch.setattr(norgesbank, "rate_for", _fake_rate_for)
    monkeypatch.setattr(recurring_runner, "prefetch_norgesbank_rate", _spy_prefetch)
    monkeypatch.setattr(faktura_validation, "prefetch_norgesbank_rate", _spy_prefetch)

    storage = LocalDocumentStorage(tmp_path)

    async def _run(db: AsyncSession) -> None:
        co = await db.scalar(
            select(Company).options(selectinload(Company.bank_accounts)).where(Company.id == cid)
        )
        assert co is not None
        co.email = "faktura@selskap.no"
        co.recurring_setup_completed_at = utc_now()
        tpl = await recurring_service.create_recurring(
            db,
            company=co,
            party_id=party_id,
            title="EUR Auto",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            currency_code="EUR",
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.INGEN,
            lines=[
                LineInput(
                    description="Tjeneste {periode}",
                    quantity=Decimal("1"),
                    unit_price=Decimal("100.00"),
                    tax_code="0",
                )
            ],
        )
        await db.commit()

        before_docs = len(
            list(await db.scalars(select(SalesDocument.id).where(SalesDocument.company_id == cid)))
        )
        with pytest.raises(InvalidRecurringInvoiceError, match="valutakurs"):
            await recurring_service.execute_template(
                db,
                storage,
                company=co,
                recurring_id=tpl.id,
                trigger=RecurringRunTrigger.AUTOMATISK,
                due_on_or_before=TODAY,
                require_automated=True,
            )
        # Must only have been called ONCE (strictly lock-free), never inside issue()!
        assert fx_calls == [False]
        after_docs = len(
            list(await db.scalars(select(SalesDocument.id).where(SalesDocument.company_id == cid)))
        )
        assert after_docs == before_docs

    _run_in_db(database_url, _run)


# --- 10. Recurring execute_template preserves partial BCC warning -----------------------


def test_recurring_execute_template_preserves_bcc_warning_and_omits_false_bcc_claim(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When primary email succeeds but BCC is refused/suppressed, surface the warning accurately."""
    company = signed_in_company(client)
    cid = company["id"]
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "BCC Kunde AS",
            "email": "kunde@bcc-test.no",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert cust.status_code == 201, cust.text
    party_id = int(cust.json()["id"])

    bcc_err = "Sendt til kunden, men blindkopi (BCC) ble avvist (SMTP 550)"

    async def _fake_send_doc_email(
        db: AsyncSession,
        storage: Any,
        *,
        company: Company,
        document_kind: DocumentEmailKind,
        document_ref_id: int,
        recipient_email: str,
        **kwargs: Any,
    ) -> tuple[DocumentEmailLog, str | None]:
        log = DocumentEmailLog(
            company_id=company.id,
            document_kind=document_kind,
            document_ref_id=document_ref_id,
            recipient_email=recipient_email,
            subject="Faktura",
            status=DocumentEmailStatus.SENDT,
            error_message=bcc_err,
            sent_at=utc_now(),
        )
        db.add(log)
        await db.flush()
        return log, None

    monkeypatch.setattr(doc_mail, "is_eea_doc_mail_configured", lambda: True)
    monkeypatch.setattr(portal_service, "send_company_document_email", _fake_send_doc_email)

    storage = LocalDocumentStorage(tmp_path)

    async def _run(db: AsyncSession) -> None:
        co = await db.scalar(
            select(Company).options(selectinload(Company.bank_accounts)).where(Company.id == cid)
        )
        assert co is not None
        co.email = "faktura@selskap.no"
        co.recurring_setup_completed_at = utc_now()
        tpl = await recurring_service.create_recurring(
            db,
            company=co,
            party_id=party_id,
            title="BCC-test",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EPOST,
            recipient_email="kunde@bcc-test.no",
            bcc_email="arkiv@selskap.no",
            lines=[
                LineInput(
                    description="Fast avtale",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                )
            ],
        )
        await db.commit()

        result = await recurring_service.execute_template(
            db,
            storage,
            company=co,
            recurring_id=tpl.id,
            trigger=RecurringRunTrigger.MANUELL,
        )
        assert result.run.status == RecurringRunStatus.SENDT.value
        assert result.run.delivery_summary == "E-post (kunde@bcc-test.no)"
        assert "blindkopi" not in (result.run.delivery_summary or "").lower()
        assert result.run.error_message == bcc_err
        assert result.template.last_run_error == bcc_err

    _run_in_db(database_url, _run)


# --- 11. Recurring sweep_regularly logs WARNING on uncertain-only sweeps ----------------


def test_recurring_sweep_regularly_logs_warning_when_uncertain_without_failures(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An EHF-timeout uncertain sweep must emit a WARNING log even when failed == 0."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from myntos.core import config

    class _FakeSettings:
        recurring_invoice_sweep_interval_seconds = 3600

    monkeypatch.setattr(recurring_sweeper, "get_settings", _FakeSettings)
    monkeypatch.setattr(
        recurring_sweeper,
        "utc_now",
        lambda: datetime(2026, 6, 15, 10, 0, tzinfo=ZoneInfo("Europe/Oslo")),
    )

    async def _fake_sweep(*_args: Any, **_kwargs: Any) -> recurring_sweeper.RecurringSweepSummary:
        return recurring_sweeper.RecurringSweepSummary(uncertain=1)

    sleep_calls = 0

    async def _fake_sleep(_seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(recurring_sweeper, "sweep_due_automated", _fake_sweep)
    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    assert config is not None

    fake_factory: Any = lambda: None  # noqa: E731
    with (
        caplog.at_level(logging.WARNING, logger="myntos.domain.faktura.recurring.runner"),
        pytest.raises(asyncio.CancelledError),
    ):
        asyncio.run(recurring_sweeper.sweep_regularly(fake_factory, fake_factory))

    assert any("uncertain=1" in rec.getMessage() for rec in caplog.records)
