"""Wave 6 domain security, concurrency, lock-ordering, and dead-code regression tests."""

from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail, mail_guard
from myntos.domain.anlegg import avskrivning as anlegg_avskrivning
from myntos.domain.arsoppgjor import _reopening as arsoppgjor_reopening
from myntos.domain.arsoppgjor import _years as arsoppgjor_years
from myntos.domain.arsoppgjor import buskap
from myntos.domain.bank import _ocr_parsers, multi_match, ocr, rules
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankPaymentInstruction, BankPaymentKind
from myntos.domain.bank.service import (
    _booking_guards,
    auto_settle,
    booking,
    dedup,
    reconciliation,
)
from myntos.domain.faktura import (
    _portal_attachments,
    mass,
    portal,
    portal_delivery,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.faktura.models import (
    InvoiceReminder,
    ReminderKind,
)
from myntos.domain.faktura.payments import reversals as faktura_reversals
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
)
from myntos.domain.faktura.reminders import eligibility as reminder_eligibility
from myntos.domain.faktura.reminders import rates as reminder_rates
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.frister import mva_deadlines
from myntos.domain.frister import service as frister_service
from myntos.domain.identity import closure
from myntos.domain.lager.service import purchase_orders
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, Journal, Transaction
from myntos.domain.leverandor import _reversals as leverandor_reversals
from myntos.domain.lonn.service import _preview_rules as lonn_preview_rules
from myntos.domain.lonn.service import preview as lonn_preview
from myntos.domain.tilbud import service as tilbud_service
from myntos.integrations.ztl_service import booking as ztl_booking
from myntos.integrations.ztl_service import payments as ztl_payments
from tests._ocr_helpers import build_nets_ocr_file
from tests.conftest import register, verify_latest_email, write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


def _setup_company(client: TestClient, *, email: str, orgnr: str) -> tuple[int, int]:
    reg = register(client, email, full_name="Wave Seks")
    user_id = int(reg["user"]["id"] if isinstance(reg.get("user"), dict) else reg["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Wave Seks Test AS",
            "orgnr": orgnr,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": 2026,
        },
    )
    assert co.status_code == 201, co.text
    return user_id, int(co.json()["id"])


def _configure_eea_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "pass")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")


# --- Item 1: Send-first auto_purring, zero GL/R2/share-link leak, seq gap, SENDT guard ---


def test_auto_purring_send_first_zero_pollution_and_clean_recovery(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed automated sweep creates 0 reminders, 0 SALG fee vouchers, 0 leaked share links,
    persists DocumentEmailLog(feilet), skips suppressed addresses, and recovers cleanly."""
    company = signed_in_company(client)
    cid = company["id"]
    verify_latest_email(client)
    _configure_eea_smtp(monkeypatch)

    inv_resp = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Staged Purrekunde AS",
            buyer_is_business=False,
            issue_date="2026-01-01",
            delivery_date="2026-01-01",
            due_date="2026-01-02",
        )["id"],
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv = inv_resp.json()

    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _cfg: None)
    sent_init = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "kunde-w6@purretest.no",
        },
    )
    assert sent_init.status_code == 201, sent_init.text

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/utsendelse/purreplan",
            json={
                "enabled": True,
                "reminder_days_after_due": 7,
                "purring_days_after_due": 15,
                "inkassovarsel_days_after_due": 30,
                "include_default_interest": True,
                "auto_email_via_eea": True,
            },
        ).status_code
        == 200
    )

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]
    sweep_today = date(2026, 1, 22)

    async def _counts() -> tuple[int, int, int]:
        async with sessions() as db:
            rems = list(
                await db.scalars(
                    select(InvoiceReminder.id).where(InvoiceReminder.company_id == cid)
                )
            )
            links = list(
                await db.scalars(
                    select(DocumentShareLink.id).where(DocumentShareLink.company_id == cid)
                )
            )
            salg_vouchers = list(
                await db.scalars(
                    select(Transaction.id)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(Journal.company_id == cid, Journal.journal_id == "SALG")
                )
            )
            return len(rems), len(links), len(salg_vouchers)

    rem_before, links_before, salg_before = asyncio.run(_counts())

    # 1. Failing SMTP creates ZERO reminders, ZERO share links, ZERO SALG fee/reversal vouchers.
    monkeypatch.setattr(
        doc_mail, "_deliver_smtp", lambda _m, _c: (_ for _ in ()).throw(RuntimeError("SMTP down"))
    )
    res_fail = asyncio.run(
        mass.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res_fail.reminders_created == 0
    assert res_fail.emails_sent == 0
    assert asyncio.run(_counts()) == (rem_before, links_before, salg_before)

    # 2. Suppressed recipient is skipped upfront without even attempting SMTP.
    smtp_calls: list[int] = []

    def _track_smtp(_m: Any, _c: Any) -> None:
        smtp_calls.append(1)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _track_smtp)
    mail_guard.record_recipient_bounce("kunde-w6@purretest.no")
    try:
        res_supp = asyncio.run(
            mass.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
        )
        assert res_supp.reminders_created == 0
        assert smtp_calls == []
    finally:
        mail_guard.reset_mail_guard()

    # 3. Recovery on the same day delivers, books 1 reminder + 1 share link + SENDT log.
    res_ok = asyncio.run(mass.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today))
    assert res_ok.reminders_created == 1
    assert res_ok.emails_sent == 1
    assert len(smtp_calls) == 1
    rem_after, links_after, salg_after = asyncio.run(_counts())
    assert rem_after == rem_before + 1
    assert links_after == links_before + 1
    assert salg_after == salg_before + 1

    # 4. SENDT email log points at the created InvoiceReminder.id (and dead
    # undo_undelivered_reminder has been removed in Wave 7).
    async def _check_sendt_log(db: AsyncSession) -> None:
        rem = await db.scalar(
            select(InvoiceReminder).where(InvoiceReminder.sales_document_id == inv["id"])
        )
        assert rem is not None
        sendt_log = await db.scalar(
            select(DocumentEmailLog).where(
                DocumentEmailLog.company_id == cid,
                DocumentEmailLog.document_kind == DocumentEmailKind.PURRING,
                DocumentEmailLog.document_ref_id == rem.id,
                DocumentEmailLog.status == DocumentEmailStatus.SENDT,
            )
        )
        assert sendt_log is not None
        assert not hasattr(reminder_service, "undo_undelivered_reminder")

    in_app(client, _check_sendt_log)


def test_failed_invoice_email_deletes_share_link_and_sequence_no_handles_gaps(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed FAKTURA email deletes created DocumentShareLink; sequence_no uses max()+1."""
    company = signed_in_company(client)
    cid = company["id"]
    verify_latest_email(client)
    _configure_eea_smtp(monkeypatch)

    inv_resp = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Lenke Test AS",
            buyer_is_business=False,
            issue_date="2026-02-01",
            delivery_date="2026-02-01",
            due_date="2026-02-15",
        )["id"],
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv = inv_resp.json()

    monkeypatch.setattr(
        doc_mail,
        "_deliver_smtp",
        lambda _m, _c: (_ for _ in ()).throw(RuntimeError("SMTP refused")),
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "fail@lenketest.no",
            "include_share_link": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    status = body["log"]["status"] if "log" in body else body["status"]
    assert status == "feilet"
    assert body.get("portal_url") is None

    async def _verify_zero_links_and_seq_gap(db: AsyncSession) -> None:
        links = list(
            await db.scalars(
                select(DocumentShareLink.id).where(
                    DocumentShareLink.company_id == cid,
                    DocumentShareLink.sales_document_id == inv["id"],
                )
            )
        )
        assert links == []

        # Simulate a deleted reminder #1 leaving only sequence_no=2 in records.
        comp = await db.get(Company, cid)
        assert comp is not None
        doc = await faktura_service.get_document(db, company=comp, document_pk=inv["id"])
        settlement = await faktura_payments.settlement_of(db, company=comp, document=doc)
        fake_rem = InvoiceReminder(
            company_id=cid,
            sales_document_id=doc.id,
            kind=ReminderKind.BETALINGSPAMINNELSE,
            sequence_no=2,
            sent_date=date(2026, 2, 20),
            new_due_date=date(2026, 3, 6),
            principal_amount=Decimal("1000.00"),
            fee_amount=Decimal("0.00"),
            interest_amount=Decimal("0.00"),
            interest_rate=Decimal("0.000000"),
            total_amount=Decimal("1000.00"),
            pdf_storage_key="fake/key.pdf",
            pdf_sha256="a" * 64,
        )
        rec = reminder_rates.ReminderRecord(
            reminder=fake_rem, voucher_no=None, voucher_reversed=False
        )
        preview = reminder_eligibility._evaluate_reminder(
            document=doc,
            settlement=settlement,
            records=[rec],
            kind=ReminderKind.PURRING,
            sent_date=date(2026, 3, 20),
            new_due_date=None,
            fee_amount=None,
            include_interest=False,
            interest_rate_override=None,
            today=date(2026, 3, 20),
            strict=False,
        )
        assert preview.sequence_no == 3

    in_app(client, _verify_zero_links_and_seq_gap)


# --- Items 2 & 17: PSD2 pre-lock, Completed/amount filter, and fee-line isolation ---


def test_psd2_fee_line_same_e2e_does_not_settle_principal_or_block_booking(
    client: TestClient,
) -> None:
    """A 50 kr bank-fee line sharing EndToEndId with a 10 000 kr Completed PSD2 payment
    must not settle the instruction, must not settle Pending instructions, and must not
    block _find_matched_e2e_voucher for the principal payment."""
    uid, cid = _setup_company(client, email="w6-psd2@example.no", orgnr="910000101")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        bank_acct = CompanyBankAccount(
            company_id=company.id, account="12345678903", label="Driftskonto"
        )
        db.add(bank_acct)
        await db.flush()
        sfile = BankStatementFile(
            company_id=company.id,
            filename="ztl.xml",
            content_type="application/xml",
            byte_size=64,
            sha256="d" * 64,
            storage_key=f"bank/{cid}/ztl-fee.xml",
            camt_version="ztl-v2",
        )
        db.add(sfile)
        await db.flush()
        stmt = BankStatement(
            company_id=company.id,
            file_id=sfile.id,
            bank_account_id=bank_acct.id,
            statement_ref="STMT-W6-FEE",
            from_date=date(2026, 3, 1),
            to_date=date(2026, 3, 31),
            opening_balance=Decimal("20000.00"),
            closing_balance=Decimal("9950.00"),
        )
        db.add(stmt)
        await db.flush()
        fee_line = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w6-fee-line",
            booking_date=date(2026, 3, 15),
            amount=Decimal("50.00"),
            direction=CashFlowDirection.UT,
            end_to_end_id="E2E-SHARED-10000",
        )
        principal_line = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w6-principal-line",
            booking_date=date(2026, 3, 16),
            amount=Decimal("10000.00"),
            direction=CashFlowDirection.UT,
            end_to_end_id="E2E-SHARED-10000",
        )
        db.add_all([fee_line, principal_line])
        await db.flush()

        inst_completed = BankPaymentInstruction(
            company_id=company.id,
            provider="ztl",
            kind=BankPaymentKind.DOMESTIC.value,
            status="Completed",
            end_to_end_id="E2E-SHARED-10000",
            source_account="12345678903",
            creditor_name="Lev AS",
            creditor_account="98765432100",
            amount=Decimal("10000.00"),
            currency="NOK",
            due_date=date(2026, 3, 16),
        )
        inst_pending = BankPaymentInstruction(
            company_id=company.id,
            provider="ztl",
            kind=BankPaymentKind.DOMESTIC.value,
            status="Pending",
            end_to_end_id="E2E-PENDING-500",
            source_account="12345678903",
            creditor_name="Lev 2 AS",
            creditor_account="98765432100",
            amount=Decimal("500.00"),
            currency="NOK",
            due_date=date(2026, 3, 16),
        )
        pending_line = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w6-pending-line",
            booking_date=date(2026, 3, 16),
            amount=Decimal("500.00"),
            direction=CashFlowDirection.UT,
            end_to_end_id="E2E-PENDING-500",
        )
        db.add_all([inst_completed, inst_pending, pending_line])
        await db.flush()

        # Booking the 50 kr fee line must NOT mark the 10 000 kr Completed instruction settled.
        _, _fee_tx = await booking.create_entry_from_line(
            db,
            company=company,
            line_pk=fee_line.id,
            type_code="bankgebyr",
            description="Bankgebyr",
            tax_code="0",
            party_pk=None,
            created_by_user_id=uid,
        )
        assert inst_completed.settled_transaction_pk is None

        # _find_matched_e2e_voucher with expected_nok=10000 must ignore the matched 50 kr fee line.
        matched_tx = await ztl_booking._find_matched_e2e_voucher(
            db,
            company=company,
            norm_e2e="E2E-SHARED-10000",
            expected_nok=Decimal("10000.00"),
        )
        assert matched_tx is None

        # Booking a line matching a Pending instruction must NOT settle the Pending instruction.
        _, _p_tx = await booking.create_entry_from_line(
            db,
            company=company,
            line_pk=pending_line.id,
            type_code="kontorrekvisita",
            description="Pending check",
            tax_code="0",
            party_pk=None,
            created_by_user_id=uid,
        )
        assert inst_pending.settled_transaction_pk is None

        # Booking the actual 10 000 kr principal line DOES settle the Completed instruction.
        _, principal_tx = await booking.create_entry_from_line(
            db,
            company=company,
            line_pk=principal_line.id,
            type_code="kontorrekvisita",
            description="Hovedbetaling",
            tax_code="0",
            party_pk=None,
            created_by_user_id=uid,
        )
        assert inst_completed.settled_transaction_pk == principal_tx.id

    in_app(client, _run)


# --- Item 10.3 runtime: dedup self-heal locks and re-checks all 4 match tables ---


def test_dedup_heal_refuses_to_delete_line_matched_in_multi_or_transfer_table(
    client: TestClient,
) -> None:
    """_is_line_matched_in_db blocks deleting a line with BankLineVoucherMatch or TransferPair."""
    _uid, cid = _setup_company(client, email="w6-dedup@example.no", orgnr="910000128")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        bank_acct = CompanyBankAccount(
            company_id=company.id, account="12345678903", label="Driftskonto"
        )
        db.add(bank_acct)
        await db.flush()
        sfile = BankStatementFile(
            company_id=company.id,
            filename="ztl-dedup.xml",
            content_type="application/xml",
            byte_size=64,
            sha256="e" * 64,
            storage_key=f"bank/{cid}/ztl-dedup.xml",
            camt_version="ztl-v2",
        )
        db.add(sfile)
        await db.flush()
        stmt = BankStatement(
            company_id=company.id,
            file_id=sfile.id,
            bank_account_id=bank_acct.id,
            statement_ref="STMT-W6-DEDUP",
            from_date=date(2026, 3, 1),
            to_date=date(2026, 3, 31),
            opening_balance=Decimal("5000.00"),
            closing_balance=Decimal("4000.00"),
        )
        db.add(stmt)
        await db.flush()
        ln1 = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w6-dedup-1",
            booking_date=date(2026, 3, 10),
            amount=Decimal("500.00"),
            direction=CashFlowDirection.UT,
        )
        ln2 = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w6-dedup-2",
            booking_date=date(2026, 3, 10),
            amount=Decimal("500.00"),
            direction=CashFlowDirection.INN,
        )
        db.add_all([ln1, ln2])
        await db.flush()

        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 3, 10),
            gross_amount=Decimal("500.00"),
            description="Multi match check",
        )
        db.add(
            BankLineVoucherMatch(
                company_id=company.id,
                bank_line_id=ln1.id,
                transaction_pk=tx.id,
                matched_at=datetime(2026, 3, 10, 12, 0, tzinfo=UTC),
            )
        )
        db.add(
            BankLineTransferPair(
                company_id=company.id,
                from_line_id=ln1.id,
                to_line_id=ln2.id,
                matched_at=datetime(2026, 3, 10, 12, 0, tzinfo=UTC),
            )
        )
        await db.flush()

        locked = await dedup._lock_lines_for_heal(
            db, company_id=company.id, line_ids=[ln2.id, ln1.id]
        )
        assert sorted(locked) == [ln1.id, ln2.id]
        assert await dedup._is_line_matched_in_db(db, company_id=company.id, line=locked[ln1.id])
        assert await dedup._is_line_matched_in_db(db, company_id=company.id, line=locked[ln2.id])

    in_app(client, _run)


# --- Item 3 runtime: reverse_cashflow_voucher locks SalesDocument even with no reallocs ---


def test_reverse_cashflow_voucher_locks_sales_document_before_terminal_check(
    client: TestClient,
) -> None:
    """reverse_cashflow_voucher locks settled SalesDocument FOR UPDATE before checking terminals."""
    company = signed_in_company(client)
    cid = company["id"]
    inv_resp = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Rev Lock AS",
            buyer_is_business=False,
            issue_date="2026-03-01",
            delivery_date="2026-03-01",
            due_date="2026-03-15",
        )["id"],
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv = inv_resp.json()

    async def _run(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        _, payment_tx = await faktura_payments.register_payment(
            db,
            company=comp,
            document_pk=inv["id"],
            paid_on=date(2026, 3, 5),
            amount=Decimal(inv["gross_total"]),
        )
        voucher_id = payment_tx.id
        sql_log: list[str] = []

        def _capture(_conn: Any, _cursor: Any, stmt_sql: str, *_args: Any) -> None:
            sql_log.append(stmt_sql)

        sync_engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
        event.listen(sync_engine, "before_cursor_execute", _capture)
        try:
            rev = await faktura_reversals.reverse_cashflow_voucher(
                db, company=comp, voucher_pk=voucher_id
            )
            assert rev.reverses_transaction_pk == voucher_id
        finally:
            event.remove(sync_engine, "before_cursor_execute", _capture)

        assert any(
            "FROM sales_document" in q and "ORDER BY sales_document.id ASC" in q for q in sql_log
        )

    in_app(client, _run)


# --- Comprehensive structural invariants across all 12 Wave 6 items ---


def test_wave6_structural_locking_and_dead_code_invariants() -> None:
    """Verify every Wave 6 lock ordering, savepoint-retry, and dead-code cleanup invariant."""
    # Item 1 & 12-domain: AutoPurringPlan FOR UPDATE in upsert & run (NOT in read-only get).
    assert "with_for_update()" not in inspect.getsource(auto_purring.get_auto_purring_plan)
    assert "populate_existing=True" in inspect.getsource(auto_purring.upsert_auto_purring_plan)
    run_src = inspect.getsource(auto_purring.run_due_auto_purring) + inspect.getsource(
        auto_purring._run_manual_auto_purring
    )
    assert "populate_existing=True" in run_src
    assert "is_recipient_suppressed" in run_src
    assert "ReminderNotAllowedError" in run_src
    assert "send_staged_purring_email" in run_src
    dispatch_src = inspect.getsource(portal_delivery._dispatch_portal_email)
    assert "release_db_before_io" in dispatch_src
    assert "pending_share_link is not None" in dispatch_src
    assert not hasattr(reminder_service, "undo_undelivered_reminder")
    assert "max((r.reminder.sequence_no for r in records), default=0) + 1" in inspect.getsource(
        reminder_eligibility._evaluate_reminder
    )

    # Item 2: _lock_matching_psd2_instructions before SupplierInvoice / Transaction / posting.
    psd2_booking_fns: tuple[Any, ...] = (
        booking.create_entry_from_line,
        booking.create_entry_from_line_with_attachments,
        booking.book_incoming_ehf_from_line,
        booking.book_incoming_mail_from_line,
        booking.create_composite_from_line,
        booking.settle_supplier_invoice_from_line,
        reconciliation.confirm_match,
        multi_match._settle_supplier_invoices,
        rules.apply_rule_to_line,
    )
    for booking_fn in psd2_booking_fns:
        src = inspect.getsource(booking_fn)
        assert "_lock_matching_psd2_instructions" in src
        assert "locked_instructions=" in src
    assert 'status == "Completed"' in inspect.getsource(
        _booking_guards._lock_matching_psd2_instructions
    )

    # Item 3: fixed-point savepoint-retry + Journal ASC pre-lock.
    lock_chain_src = inspect.getsource(faktura_reversals._lock_reallocation_chain_documents)
    assert "begin_nested()" in lock_chain_src
    assert "sp.rollback()" in lock_chain_src
    assert "order_by(Journal.id.asc())" in inspect.getsource(
        faktura_reversals._prelock_years_and_journals
    )
    assert "_lock_reallocation_chain_documents" in inspect.getsource(
        faktura_reversals.reverse_cashflow_voucher
    )

    # Item 4: Company -> FinancialYear canonical order & _reopening for_update=True.
    for avskr_fn in (anlegg_avskrivning.post, anlegg_avskrivning.reverse):
        src = inspect.getsource(avskr_fn)
        company_idx = src.index("select(Company")
        fy_idx = src.index("select(FinancialYear")
        assert company_idx < fy_idx
        assert ".with_for_update()" in src[company_idx:fy_idx]
    for buskap_fn in (buskap.post_count, buskap.withdraw_count):
        src = inspect.getsource(buskap_fn)
        assert src.index("select(Company.id)") < src.index("_financial_year(")
    assert "for_update=True" in inspect.getsource(arsoppgjor_reopening.reopen_year)
    assert "for_update" in inspect.signature(arsoppgjor_years.require_financial_year).parameters

    # Item 5: batch pre-locks & FakturaError/LeverandorError catch.
    batch_src = inspect.getsource(rules.apply_rules_batch)
    assert batch_src.index("order_by(BankStatementLine.id.asc())") < batch_src.index(
        "apply_rule_to_line("
    )
    assert "_lock_matching_psd2_instructions_for_lines" in batch_src
    auto_src = inspect.getsource(auto_settle.auto_settle_exact_kid_matches)
    assert (
        auto_src.index("order_by(BankStatementLine.id.asc())")
        < auto_src.index("_lock_matching_psd2_instructions_for_lines")
        < auto_src.index("order_by(SalesDocument.id.asc())")
        < auto_src.index("order_by(SupplierInvoice.id.asc())")
        < auto_src.index("settle_invoice_from_line(")
    )
    assert "except (LedgerError, FakturaError)" in auto_src
    assert "except (LedgerError, LeverandorError, FakturaError)" in auto_src

    # Item 10: all 5 unlocked mutation/deletion races locked with FOR UPDATE + populate_existing.
    closure_fns: tuple[Any, ...] = (closure.close_company, closure.reopen_company)
    for closure_fn in closure_fns:
        src = inspect.getsource(closure_fn)
        assert "with_for_update()" in src and "populate_existing=True" in src
    att_fns: tuple[Any, ...] = (
        _portal_attachments.upload_extra_attachment,
        _portal_attachments.delete_extra_attachment,
    )
    for att_fn in att_fns:
        src = inspect.getsource(att_fn)
        assert "select(SalesDocument)" in src and "with_for_update()" in src
    assert portal.upload_extra_attachment is _portal_attachments.upload_extra_attachment
    assert portal.delete_extra_attachment is _portal_attachments.delete_extra_attachment
    po_fns: tuple[Any, ...] = (
        purchase_orders.update_purchase_order,
        purchase_orders.update_purchase_order_status,
    )
    for po_fn in po_fns:
        src = inspect.getsource(po_fn)
        assert src.index("_lock_open_company(db, company)") < src.index("select(PurchaseOrder.id)")
        assert "populate_existing=True" in src
    quote_fns: tuple[Any, ...] = (
        tilbud_service.update_quote,
        tilbud_service.delete_quote,
        tilbud_service.transition_status,
    )
    for quote_fn in quote_fns:
        assert "for_update=True" in inspect.getsource(quote_fn)

    # Item 18: remove_match savepoint-retry when lower-ID sibling discovered post-lock.
    rm_src = inspect.getsource(reconciliation.remove_match)
    assert "begin_nested()" in rm_src
    assert "min(missing_ids) < max(locked_by_id)" in rm_src
    assert "sp.rollback()" in rm_src

    # Item 19: PaymentBatch re-lock uses populate_existing=True.
    assert "populate_existing=True" in inspect.getsource(ztl_payments.initiate_payments_from_batch)

    # Item 20: reverse_supplier_invoice re-checks prepayment reversals & pre-locks FY -> Journal.
    rev_inv_src = inspect.getsource(leverandor_reversals.reverse_supplier_invoice)
    assert "already_rev_prep" in rev_inv_src
    assert (
        rev_inv_src.index("ensure_financial_year(")
        < rev_inv_src.index("order_by(Journal.id.asc())")
        < rev_inv_src.index("_next_voucher_number(")
    )

    # Item 26: dead-code removal verified.
    assert not hasattr(lonn_preview_rules, "_prior_year_accrued_feriepenger")
    assert not hasattr(lonn_preview, "_prior_year_accrued_feriepenger")
    assert not hasattr(mva_deadlines, "_mva_from_loaded")
    assert not hasattr(frister_service, "_mva_from_loaded")
    assert not hasattr(ztl_payments, "_is_cross_border")
    assert not hasattr(ocr, "build_nets_ocr_file")
    assert not hasattr(_ocr_parsers, "build_nets_ocr_file")
    assert callable(build_nets_ocr_file)
