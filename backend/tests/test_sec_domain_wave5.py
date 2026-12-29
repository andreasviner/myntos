"""Wave 5 concurrency, canonical lock-ordering, and auto-purring lock-release tests."""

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
from myntos.core import doc_mail
from myntos.domain.anlegg import avskrivning as anlegg_avskrivning
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.arsoppgjor import _years as arsoppgjor_years
from myntos.domain.arsoppgjor import buskap, opening, uttak
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import BankPaymentInstruction
from myntos.domain.bank.service import balances as bank_balances
from myntos.domain.bank.service import reconciliation as bank_reconciliation
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.faktura.payments import refunds as faktura_refunds
from myntos.domain.faktura.payments import reversals as faktura_reversals
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.manuelt_bilag import service as manuelt_bilag_service
from myntos.integrations.ztl_service import booking as ztl_booking
from tests.conftest import register, verify_latest_email, write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


def _setup_company(client: TestClient, *, email: str, orgnr: str) -> tuple[int, int]:
    reg = register(client, email, full_name="Wave Fem")
    user_id = int(reg["user"]["id"] if isinstance(reg.get("user"), dict) else reg["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Wave Fem Test AS",
            "orgnr": orgnr,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": 2026,
        },
    )
    assert co.status_code == 201, co.text
    return user_id, int(co.json()["id"])


# --- Structural lock-order invariants across all 9 Wave 5 fixes ----------------------


def test_wave5_canonical_lock_orders_present() -> None:
    """Verify canonical lock ordering and FOR UPDATE guards across all Wave 5 targets."""
    # Item 3: PSD2 booking locks BankStatementLine (ASC) BEFORE BankPaymentInstruction.
    ztl_src = inspect.getsource(ztl_booking.book_completed_payment_instruction)
    line_lock_pos = ztl_src.index("order_by(BankStatementLine.id.asc())")
    inst_lock_pos = ztl_src.index("select(BankPaymentInstruction)\n")
    assert line_lock_pos < inst_lock_pos
    assert "locked_lines=" in ztl_src

    # Item 4: Shared reverse_standing_voucher + FinancialYear FOR UPDATE at entry.
    rev_helper_src = inspect.getsource(arsoppgjor_years.reverse_standing_voucher)
    assert "ensure_financial_year" in rev_helper_src
    assert "select(Journal.id)" in rev_helper_src
    assert AlreadyReversedError.__name__ in rev_helper_src
    for mod in (anlegg_avskrivning, buskap, uttak, opening):
        assert "reverse_standing_voucher" in inspect.getsource(mod._reverse)
    assert "with_for_update()" in inspect.getsource(anlegg_avskrivning.reverse)
    assert "populate_existing=True" in inspect.getsource(anlegg_avskrivning.reverse)
    assert "for_update=True" in inspect.getsource(buskap.withdraw_count)
    assert "for_update=True" in inspect.getsource(uttak.withdraw_uttak)

    # Item 5: set_openings locks Company FOR UPDATE and locks touched FinancialYears.
    openings_src = inspect.getsource(anlegg_register.set_openings)
    assert "_lock_open_company(db, company)" in openings_src
    assert "lock_years=touched_years" in openings_src
    assert ".with_for_update(" in inspect.getsource(anlegg_register._lock_open_company)

    # Item 6: BankStatementLine (ASC) -> Transaction (ASC) across split / confirm / multi.
    split_src = inspect.getsource(bank_balances.split_voucher_across_lines)
    assert split_src.index("sorted(unique_line_pks)") < split_src.index("select(Transaction.id)")
    confirm_src = inspect.getsource(bank_reconciliation.confirm_match)
    assert confirm_src.index("get_line(") < confirm_src.index("select(Transaction.id)")
    multi_src = inspect.getsource(bank_reconciliation.match_multiple_vouchers)
    assert multi_src.index("get_line(") < multi_src.index("order_by(Transaction.id.asc())")

    # Item 7: remove_match pre-resolves siblings and locks all involved lines ASC.
    rm_src = inspect.getsource(bank_reconciliation.remove_match)
    assert "order_by(BankStatementLine.id.asc())" in rm_src
    assert "populate_existing=True" in rm_src

    # Item 8: reverse_payment / reverse_all_payments lock connected reallocation chain ASC.
    assert "_lock_reallocation_chain_documents" in inspect.getsource(
        faktura_reversals.reverse_payment
    )
    assert "_lock_reallocation_chain_documents" in inspect.getsource(
        faktura_reversals.reverse_all_payments
    )
    chain_lock_src = inspect.getsource(faktura_reversals._lock_reallocation_chain_documents)
    assert "order_by(SalesDocument.id.asc())" in chain_lock_src

    # Item 10: register_credit_note_refund locks sorted({credit_note_pk, credits_document_pk}) ASC.
    refund_src = inspect.getsource(faktura_refunds.register_credit_note_refund)
    assert "order_by(SalesDocument.id.asc())" in refund_src
    assert "populate_existing=True" in refund_src

    # Item 11 (upgraded in Wave 6): auto_purring releases DB before SMTP I/O and
    # sends staged purring email BEFORE creating any reminder/GL voucher/R2 blob.
    purring_src = inspect.getsource(auto_purring.run_due_auto_purring)
    release_pos = purring_src.index("release_db_before_io(db)")
    send_pos = purring_src.index("send_staged_purring_email")
    create_pos = purring_src.index("reminder_service.create_reminder(", send_pos)
    assert release_pos < send_pos < create_pos

    # Item 12: manuelt_bilag._reverse locks Journal FOR UPDATE and checks AlreadyReversedError.
    man_src = inspect.getsource(manuelt_bilag_service._reverse)
    j_pos = man_src.index("select(Journal.id)")
    chk_pos = man_src.index("reverses_transaction_pk == original.id", j_pos)
    assert j_pos < chk_pos
    assert AlreadyReversedError.__name__ in man_src[chk_pos:]


# --- Item 4 & Item 12 runtime: double-reversal returns 409 AlreadyReversedError -------


def test_reverse_standing_voucher_and_manuelt_bilag_block_double_reversal(
    client: TestClient,
) -> None:
    """Both reverse_standing_voucher and manuelt_bilag._reverse raise AlreadyReversedError."""
    _uid, cid = _setup_company(client, email="w5-rev@example.no", orgnr="910000055")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        fy = await arsoppgjor_years.find_financial_year(db, company, 2026, for_update=True)
        assert fy is not None and fy.year == 2026

        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 2, 10),
            gross_amount=Decimal("250.00"),
            description="Testbilag for dobbeltreversering",
        )
        rev1 = await arsoppgjor_years.reverse_standing_voucher(
            db,
            company=company,
            voucher_pk=tx.id,
            description_prefix="Reversering av test",
            created_by_user_id=None,
        )
        assert rev1.reverses_transaction_pk == tx.id

        with pytest.raises(AlreadyReversedError):
            await arsoppgjor_years.reverse_standing_voucher(
                db,
                company=company,
                voucher_pk=tx.id,
                description_prefix="Reversering av test",
                created_by_user_id=None,
            )

        tx2 = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 2, 11),
            gross_amount=Decimal("125.00"),
            description="Testbilag 2",
        )
        tx2_loaded = await ledger_service.get_voucher(db, company=company, voucher_pk=tx2.id)
        rev2 = await manuelt_bilag_service._reverse(
            db, company=company, original=tx2_loaded, created_by_user_id=None
        )
        assert rev2.reverses_transaction_pk == tx2.id
        with pytest.raises(AlreadyReversedError):
            await manuelt_bilag_service._reverse(
                db, company=company, original=tx2_loaded, created_by_user_id=None
            )

    in_app(client, _run)


# --- Item 3 & Item 7 runtime: pre-locked PSD2 linking & split/remove_match ordering ---


def test_psd2_auto_link_uses_prelocked_lines_without_late_line_query(
    client: TestClient,
) -> None:
    """When locked_lines is passed, _try_auto_link_psd2_bank_line never re-locks bank lines."""
    _uid, cid = _setup_company(client, email="w5-psd2-link@example.no", orgnr="910000063")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        bank_acct = CompanyBankAccount(
            company_id=company.id,
            account="12345678903",
            label="Driftskonto",
        )
        db.add(bank_acct)
        await db.flush()
        sfile = BankStatementFile(
            company_id=company.id,
            filename="ztl.xml",
            content_type="application/xml",
            byte_size=64,
            sha256="b" * 64,
            storage_key=f"bank/{cid}/ztl.xml",
            camt_version="ztl-v2",
        )
        db.add(sfile)
        await db.flush()
        stmt = BankStatement(
            company_id=company.id,
            file_id=sfile.id,
            bank_account_id=bank_acct.id,
            statement_ref="STMT-W5-1",
            from_date=date(2026, 3, 1),
            to_date=date(2026, 3, 31),
            opening_balance=Decimal("10000.00"),
            closing_balance=Decimal("9500.00"),
        )
        db.add(stmt)
        await db.flush()
        line = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w5-psd2-line-1",
            booking_date=date(2026, 3, 10),
            amount=Decimal("500.00"),
            direction=CashFlowDirection.UT,
            end_to_end_id="E2E-WAVE5-001",
            voucher_matches=[],
        )
        db.add(line)
        await db.flush()

        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 3, 10),
            gross_amount=Decimal("500.00"),
            description="PSD2 test",
        )
        inst = BankPaymentInstruction(
            company_id=company.id,
            provider="ztl",
            kind="supplier",
            status="Completed",
            end_to_end_id="E2E-WAVE5-001",
            source_account="12345678903",
            creditor_name="Lev AS",
            creditor_account="98765432100",
            amount=Decimal("500.00"),
            currency="NOK",
            due_date=date(2026, 3, 10),
        )

        sql_log: list[str] = []

        def _capture(_conn: Any, _cursor: Any, stmt_sql: str, *_args: Any) -> None:
            sql_log.append(stmt_sql)

        sync_engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
        event.listen(sync_engine, "before_cursor_execute", _capture)
        try:
            linked_id = await ztl_booking._try_auto_link_psd2_bank_line(
                db,
                company=company,
                instruction=inst,
                tx=tx,
                booked_bank_nok=Decimal("500.00"),
                user_id=None,
                locked_lines=[line],
            )
        finally:
            event.remove(sync_engine, "before_cursor_execute", _capture)

        assert linked_id == line.id
        assert line.transaction_pk == tx.id
        assert not any("FROM bank_statement_line" in q for q in sql_log)

    in_app(client, _run)


def test_split_voucher_and_remove_match_lock_lines_ascending(client: TestClient) -> None:
    """split_voucher_across_lines and remove_match lock lines in ascending ID order."""
    uid, cid = _setup_company(client, email="w5-bank-split@example.no", orgnr="910000071")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        bank_acct = CompanyBankAccount(
            company_id=company.id,
            account="12345678903",
            label="Driftskonto",
        )
        db.add(bank_acct)
        await db.flush()
        sfile = BankStatementFile(
            company_id=company.id,
            filename="bank.csv",
            content_type="text/csv",
            byte_size=64,
            sha256="c" * 64,
            storage_key=f"bank/{cid}/bank.csv",
            camt_version="csv",
        )
        db.add(sfile)
        await db.flush()
        stmt = BankStatement(
            company_id=company.id,
            file_id=sfile.id,
            bank_account_id=bank_acct.id,
            statement_ref="STMT-W5-2",
            from_date=date(2026, 3, 1),
            to_date=date(2026, 3, 31),
            opening_balance=Decimal("10000.00"),
            closing_balance=Decimal("9500.00"),
        )
        db.add(stmt)
        await db.flush()
        line_low = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w5-split-line-1",
            booking_date=date(2026, 3, 12),
            amount=Decimal("200.00"),
            direction=CashFlowDirection.UT,
        )
        line_high = BankStatementLine(
            company_id=company.id,
            statement_id=stmt.id,
            bank_account_id=bank_acct.id,
            dedup_key="w5-split-line-2",
            booking_date=date(2026, 3, 12),
            amount=Decimal("300.00"),
            direction=CashFlowDirection.UT,
        )
        db.add_all([line_low, line_high])
        await db.flush()
        assert line_low.id < line_high.id

        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 3, 12),
            gross_amount=Decimal("500.00"),
            description="Delt bilag",
        )
        # Pass lines in reverse order: must still lock ascending and succeed.
        await bank_balances.split_voucher_across_lines(
            db,
            company=company,
            voucher_pk=tx.id,
            line_pks=[line_high.id, line_low.id],
            user_id=uid,
        )
        assert line_low.match_kind is not None and line_high.match_kind is not None

        # Calling remove_match on the HIGHER-ID leg locks both legs in ascending ID order.
        sql_log: list[str] = []

        def _capture(_conn: Any, _cursor: Any, stmt_sql: str, *_args: Any) -> None:
            sql_log.append(stmt_sql)

        sync_engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
        event.listen(sync_engine, "before_cursor_execute", _capture)
        try:
            await bank_reconciliation.remove_match(db, company=company, line_pk=line_high.id)
        finally:
            event.remove(sync_engine, "before_cursor_execute", _capture)

        assert line_low.match_kind is None
        assert line_high.match_kind is None
        assert any(
            "FROM bank_statement_line" in q and "ORDER BY bank_statement_line.id ASC" in q
            for q in sql_log
        )

    in_app(client, _run)


# --- Item 8 runtime: connected reallocation chain discovery --------------------------


def test_connected_reallocation_document_ids_discovers_upstream_and_downstream(
    client: TestClient,
) -> None:
    """Starting from replacement invoice B discovers credited source invoice A as well."""
    _uid, cid = _setup_company(client, email="w5-realloc@example.no", orgnr="910000098")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        party = await party_service.create_party(
            db, company=company, party_type=PartyType.KUNDE, name="Kjede AS"
        )
        now = datetime(2026, 4, 1, 10, 0, tzinfo=UTC)
        doc_a = SalesDocument(
            company_id=company.id,
            party_id=party.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2026-0010",
            issue_date=date(2026, 4, 1),
            due_date=date(2026, 4, 15),
            currency_code="NOK",
            buyer_name="Kjede AS",
            seller_name=company.name,
            issued_at=now,
        )
        doc_b = SalesDocument(
            company_id=company.id,
            party_id=party.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2026-0011",
            issue_date=date(2026, 4, 2),
            due_date=date(2026, 4, 16),
            currency_code="NOK",
            buyer_name="Kjede AS",
            seller_name=company.name,
            issued_at=now,
        )
        db.add_all([doc_a, doc_b])
        await db.flush()

        acct_1500 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == RECEIVABLES_ACCOUNT,
            )
        )
        assert acct_1500 is not None
        journal = Journal(
            company_id=company.id,
            journal_id="SALG",
            description="Salg",
            journal_type="S",
        )
        db.add(journal)
        await db.flush()
        realloc = Transaction(
            journal_id=journal.id,
            transaction_id="S-2026-0001",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 2),
            gl_posting_date=date(2026, 4, 2),
            description="Omfordeling ved datoretting",
            voucher_type=PAYMENT_REALLOCATION_VOUCHER_TYPE,
            lines=[
                TransactionLine(
                    record_id="1",
                    account=acct_1500,
                    party=party,
                    settles_document_pk=doc_a.id,
                    description="Dr 1500",
                    debit=Decimal("1000.00"),
                    credit=Decimal("0.00"),
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_1500,
                    party=party,
                    settles_document_pk=doc_b.id,
                    description="Cr 1500",
                    debit=Decimal("0.00"),
                    credit=Decimal("1000.00"),
                ),
            ],
        )
        posting.post(realloc)
        db.add(realloc)
        await db.flush()

        connected_from_b = await faktura_reversals._connected_reallocation_document_ids(
            db, company=company, seed_doc_ids=[doc_b.id]
        )
        assert connected_from_b == {doc_a.id, doc_b.id}

    in_app(client, _run)


# --- Item 11 runtime: auto_purring releases locks before SMTP & keeps failure audit ---


def test_auto_purring_sweep_commits_before_smtp_and_preserves_failed_email_log(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Automated sweep releases DB locks before SMTP, sends staged email BEFORE booking
    any reminder/voucher/R2 blob, preserves DocumentEmailLog(feilet), and leaves zero
    polluting GL/reminder rows on failure."""
    company = signed_in_company(client)
    cid = company["id"]
    verify_latest_email(client)

    issue_date = date(2026, 1, 1)
    due_date = date(2026, 1, 2)
    sweep_today = date(2026, 1, 22)

    inv_resp = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Purrekunde AS",
            buyer_is_business=False,
            issue_date=issue_date.isoformat(),
            delivery_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
        )["id"],
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv = inv_resp.json()

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "pass")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")

    # Deliver initial invoice email so auto_purring has a recipient address.
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _cfg: None)
    sent_init = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "kunde@purrekunde.no",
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

    # Intercept send_staged_purring_email to verify NO InvoiceReminder exists yet during SMTP I/O.
    observed_reminder_count_during_smtp: list[int] = []
    real_send = portal_delivery.send_staged_purring_email

    async def _spy_send(*args: Any, **kwargs: Any) -> Any:
        async with sessions() as probe_db:
            rows = list(
                await probe_db.scalars(
                    select(InvoiceReminder.id).where(InvoiceReminder.sales_document_id == inv["id"])
                )
            )
            observed_reminder_count_during_smtp.append(len(rows))
        return await real_send(*args, **kwargs)

    def _fail_smtp(_msg: Any, _cfg: Any) -> None:
        raise RuntimeError("SMTP temporarily down")

    monkeypatch.setattr(portal_delivery, "send_staged_purring_email", _spy_send)
    monkeypatch.setattr(doc_mail, "_deliver_smtp", _fail_smtp)

    res = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res.reminders_created == 0
    assert res.emails_sent == 0
    assert observed_reminder_count_during_smtp == [0]

    # Zero reminders created so GET /purringer stays clean for retry.
    rem_list = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer").json()[
        "reminders"
    ]
    assert rem_list == []

    # Failed DocumentEmailLog audit row was persisted cleanly!
    logs_resp = client.get(f"/api/v1/companies/{cid}/utsendelse/epost/logg?document_kind=purring")
    assert logs_resp.status_code == 200, logs_resp.text
    failed_logs = [entry for entry in logs_resp.json() if entry["status"] == "feilet"]
    assert len(failed_logs) == 1
    assert failed_logs[0]["recipient_email"] == "kunde@purrekunde.no"
    assert not hasattr(reminder_service, "undo_undelivered_reminder")
