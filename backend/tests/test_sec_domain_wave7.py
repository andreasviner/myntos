"""Wave 7 domain security, concurrency, lock-ordering, and cleanup regression tests.

Covers all 20 Wave 7 domain-core items from Audit #6 (#6-#16, #23-#28, #36-#38):
- #6: closure.py purge_expired / close_company / reopen_company FOR UPDATE + re-checks
- #7 & #8: auto_purring sweep lock, create_reminder drift guard, negative staged email ref,
  post-send share-link & SENDT log survival
- #9: full connected-component reallocation chain unwinding (multi-invoice + multi-hop A->B->C)
- #10: supplier auto_settle catches FakturaError without aborting bank sync
- #11: dedup.plan_bank_lines batch ascending FOR UPDATE pre-lock
- #12: cross-border FX expected_psd2_nok_band + split-voucher detection in _find_matched_e2e_voucher
- #13: first_year_change FinancialYear ASC FOR UPDATE + opening.py Company -> FinancialYear
- #14: fravaer get_absence(for_update=True) in NAV refund + absence mutators
- #15 & #28: mva/elsewhere.withdraw & mva/settlement.post_settlement_for_filing locked re-checks
- #16: timer submit_timesheet_period (Employee lock) & contractor path (Company lock)
- #23: portal_delivery staged share link + Quote UTKAST-only post-SMTP transition
- #24: zero DB locks across external HTTP in _nav_inntektsmelding & ztl_service/payments
- #25-#27: oppgjor Company -> BILAG, lager/warehouses Company lock, anlegg/register locks
- #36-#38: dead symbol removals & shared helper consolidation
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aksjonaer import pdf as aksjonaer_pdf
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.arsoppgjor import opening as arsoppgjor_opening
from myntos.domain.bank.errors import InvalidOpenBankingRequestError, OpenBankingRemoteError
from myntos.domain.bank.models import (
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentFeeAgreement,
    BankPaymentInstruction,
    BankVoucherSplitLine,
)
from myntos.domain.bank.service import (
    _booking_guards,
    auto_settle,
    dedup,
)
from myntos.domain.bank.service import booking as bank_booking
from myntos.domain.faktura import (
    mass,
    portal_delivery,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import reminders as faktura_reminders
from myntos.domain.faktura.errors import PaymentExceedsOutstandingError, ReminderNotAllowedError
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.faktura.models import (
    ReminderKind,
)
from myntos.domain.faktura.payments import reversals as faktura_reversals
from myntos.domain.faktura.pdf import PdfFlowWriter
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
)
from myntos.domain.faktura.reminders import service as reminder_service
from myntos.domain.fravaer import _nav_inntektsmelding
from myntos.domain.fravaer.service import absences as fravaer_absences
from myntos.domain.fravaer.service import inntektsmelding_drafts
from myntos.domain.identity import closure
from myntos.domain.lager.service import warehouses as lager_warehouses
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT, RECEIVABLES_ACCOUNT
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import first_year_change
from myntos.domain.manuelt_bilag import service as manuelt_bilag_service
from myntos.domain.mva import altinn_import
from myntos.domain.mva import elsewhere as mva_elsewhere
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import settlement as mva_settlement
from myntos.domain.oppgjor import common as oppgjor_common
from myntos.domain.oppgjor import settlement as oppgjor_settlement
from myntos.domain.oppgjor import zreport as oppgjor_zreport
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteStatus
from myntos.domain.timer.self_service import views as timer_self_views
from myntos.domain.timer.timelister import periods as timer_periods
from myntos.integrations import altinn as altinn_pkg
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlAccountBalance,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
)
from myntos.integrations.ztl_service import _payment_reservation
from myntos.integrations.ztl_service import booking as ztl_booking
from myntos.integrations.ztl_service import payments as ztl_payments
from myntos.integrations.ztl_service._common import PaymentLineInput
from tests.conftest import verify_latest_email, write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


def _configure_eea_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "pass")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")


# --- #6: Expired-company purge re-check under Company FOR UPDATE ----------------------


def test_purge_expired_skips_company_reopened_before_lock(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """purge_expired re-checks closed_at & retain_until under Company FOR UPDATE."""
    company = signed_in_company(client)
    cid = int(company["id"])

    deleted_keys: list[str] = []

    class _RecordingStorage:
        async def delete(self, key: str) -> None:
            deleted_keys.append(key)

    async def _fake_due_for_purge(db: AsyncSession, *, today: date) -> list[int]:
        del db, today
        # Simulate a company that was closed when queried by due_for_purge,
        # but is now open (closed_at is None) by the time purge_expired locks it.
        return [cid]

    monkeypatch.setattr(closure, "due_for_purge", _fake_due_for_purge)

    async def _run(db: AsyncSession) -> list[int]:
        return await closure.purge_expired(
            db,
            storage=_RecordingStorage(),  # type: ignore[arg-type]
            today=date(2035, 1, 1),
        )

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="myntos.domain.identity.closure"):
        purged = in_app(client, _run)
    assert purged == []
    assert deleted_keys == []
    # Must exit via the post-lock ``locked.closed_at is None`` guard, never ``except Exception``.
    assert not [r for r in caplog.records if r.name == "myntos.domain.identity.closure"]

    # Company must still exist intact in DB.
    still_there = in_app(client, lambda db: db.get(Company, cid))
    assert still_there is not None


# --- #7 & #8: Auto-purring sweep lock, drift guard, negative ref, post-send survival --


def test_auto_purring_drift_guard_and_post_send_share_link_survival(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wave 7 #7/#8:
    - create_reminder rejects sequence_no and fee_amount drift.
    - Failed SMTP uses negative document_ref_id (-doc.id) avoiding InvoiceReminder.id collisions.
    - Post-send error inside create_reminder preserves live committed DocumentShareLink &
      DocumentEmailLog(SENDT, -doc.id) and prevents the next sweep from re-emailing the customer.
    - Concurrent _try_company_sweep_lock denies a second overlapping sweep for the same company.
    """
    company = signed_in_company(client)
    cid = int(company["id"])
    verify_latest_email(client)
    _configure_eea_smtp(monkeypatch)

    inv_resp = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Purre Wave7 AS",
            buyer_is_business=False,
            issue_date="2026-01-01",
            delivery_date="2026-01-01",
            due_date="2026-01-02",
        )["id"],
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv_id = int(inv_resp.json()["id"])

    # Send initial invoice email so buyer email is on record for auto-purring.
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _cfg: None)
    sent_init = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv_id,
            "recipient_email": "wave7-kunde@purretest.no",
        },
    )
    assert sent_init.status_code == 201, sent_init.text

    put_resp = write(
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
    )
    assert put_resp.status_code == 200, put_resp.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]
    sweep_today = date(2026, 1, 22)

    # 1. Concurrent sweep lock rejects overlapping same-company sweep.
    async def _test_lock() -> None:
        async with (
            sessions() as db1,
            sessions() as db2,
            auto_purring._try_company_sweep_lock(db1, cid) as acquired1,
        ):
            assert acquired1 is True
            async with auto_purring._try_company_sweep_lock(db2, cid) as acquired2:
                assert acquired2 is False

    asyncio.run(_test_lock())

    # 2. Failed SMTP persists FEILET log with negative ref (-inv_id), no positive ID clash.
    def _fail_smtp(_msg: Any, _cfg: Any) -> None:
        raise OSError("temporary relay failure")

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _fail_smtp)
    res_fail = asyncio.run(
        mass.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res_fail.emails_sent == 0
    assert res_fail.reminders_created == 0

    async def _get_logs(db: AsyncSession) -> list[DocumentEmailLog]:
        return list(
            await db.scalars(
                select(DocumentEmailLog)
                .where(
                    DocumentEmailLog.company_id == cid,
                    DocumentEmailLog.document_kind == DocumentEmailKind.PURRING,
                )
                .order_by(DocumentEmailLog.id.asc())
            )
        )

    logs_after_fail = in_app(client, _get_logs)
    assert len(logs_after_fail) == 1
    assert logs_after_fail[0].status == DocumentEmailStatus.FEILET
    assert logs_after_fail[0].document_ref_id == portal_delivery.staged_purring_ref_id(inv_id, 1)

    # 3. Post-send error inside create_reminder preserves committed live share link & SENDT log
    #    AND prevents a follow-up sweep from emailing the customer a second time!
    smtp_sent: list[int] = []
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _m, _c: smtp_sent.append(1))

    real_create_reminder = faktura_reminders.create_reminder

    async def _boom_create_reminder(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated R2 outage after SMTP delivery")

    monkeypatch.setattr(faktura_reminders, "create_reminder", _boom_create_reminder)
    res_post_err = asyncio.run(
        mass.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert len(smtp_sent) == 1
    assert res_post_err.reminders_created == 0

    # Share link and SENDT log (-inv_id) MUST survive the post-send failure!
    async def _check_surviving_link_and_log(db: AsyncSession) -> tuple[int, int]:
        links = list(
            await db.scalars(
                select(DocumentShareLink).where(
                    DocumentShareLink.company_id == cid,
                    DocumentShareLink.sales_document_id == inv_id,
                )
            )
        )
        sendt_logs = list(
            await db.scalars(
                select(DocumentEmailLog).where(
                    DocumentEmailLog.company_id == cid,
                    DocumentEmailLog.document_kind == DocumentEmailKind.PURRING,
                    DocumentEmailLog.document_ref_id
                    == portal_delivery.staged_purring_ref_id(inv_id, 1),
                    DocumentEmailLog.status == DocumentEmailStatus.SENDT,
                )
            )
        )
        return len(links), len(sendt_logs)

    # Initial faktura share link + staged purring share link (= 2 total) and SENDT log (-inv_id)
    # MUST survive the post-send failure!
    link_cnt, sendt_cnt = in_app(client, _check_surviving_link_and_log)
    assert link_cnt == 2
    assert sendt_cnt == 1

    # Re-running sweep MUST skip this invoice (zero duplicate emails!).
    monkeypatch.setattr(faktura_reminders, "create_reminder", real_create_reminder)
    res_retry = asyncio.run(
        mass.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert len(smtp_sent) == 1
    assert res_retry.emails_sent == 0

    # 4. Direct create_reminder drift guard rejects mismatched expected_sequence_no / fee.
    async def _test_drift_guard(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        storage = storage_factory()
        with pytest.raises(ReminderNotAllowedError):
            await real_create_reminder(
                db,
                storage,
                company=comp,
                document_pk=inv_id,
                kind=ReminderKind.PURRING,
                sent_date=sweep_today,
                fee_amount=None,
                include_interest=False,
                expected_sequence_no=2,
            )
        with pytest.raises(ReminderNotAllowedError):
            await real_create_reminder(
                db,
                storage,
                company=comp,
                document_pk=inv_id,
                kind=ReminderKind.PURRING,
                sent_date=sweep_today,
                fee_amount=None,
                include_interest=False,
                expected_fee_amount=Decimal("999.00"),
            )

    in_app(client, _test_drift_guard)


# --- #9: Multi-invoice + multi-hop A->B->C reallocation chain unwinding ---------------


def test_reallocation_chain_unwinds_multi_invoice_and_multi_hop(client: TestClient) -> None:
    """Wave 7 #9:
    (a) Multi-invoice payment (A & B) + redate A -> C: reverse_payment(B, tx_pay)
        unwinds A -> C and tx_pay cleanly, leaving A, B, C unpaid.
    (b) Multi-hop A -> B -> C: reverse_payment(B, tx_realloc_1), reverse_payment(A, tx_realloc_1),
        and reverse_all_payments(A) all unwind the entire downstream chain cleanly.
    """
    company = signed_in_company(client)
    cid = int(company["id"])

    def _issue_inv(buyer_name: str, amount: str) -> int:
        draft = create_draft(
            client,
            cid,
            buyer_name=buyer_name,
            buyer_is_business=False,
            issue_date="2026-02-01",
            delivery_date="2026-02-01",
            due_date="2026-02-15",
            lines=[
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": amount,
                    "tax_code": "0",
                }
            ],
        )
        r = issue(client, cid, draft["id"])
        assert r.status_code == 201, r.text
        return int(r.json()["id"])

    # --- Scenario A: multi-invoice payment (A & B) + redate A -> C ---
    inv_a = _issue_inv("Kunde Multi A", "500.00")
    inv_b = _issue_inv("Kunde Multi B", "300.00")
    inv_c = _issue_inv("Kunde Multi C", "500.00")

    async def _run_multi_invoice(db: AsyncSession) -> None:
        from myntos.domain.faktura import service as faktura_service

        comp = await db.get(Company, cid)
        assert comp is not None
        doc_a = await faktura_service.get_document(db, company=comp, document_pk=inv_a)
        doc_b = await faktura_service.get_document(db, company=comp, document_pk=inv_b)
        doc_c = await faktura_service.get_document(db, company=comp, document_pk=inv_c)

        bank_acc = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == BANK_ACCOUNT)
        )
        ar_acc = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == RECEIVABLES_ACCOUNT
            )
        )
        from myntos.domain.ledger.chart import CASH_JOURNAL_ID

        bank_j = await db.scalar(
            select(Journal).where(Journal.company_id == cid, Journal.journal_id == CASH_JOURNAL_ID)
        )
        assert bank_acc is not None and ar_acc is not None and bank_j is not None

        # Post one combined payment voucher settling BOTH A (500) and B (300) in BANK journal.
        pay_date = date(2026, 2, 10)
        fy = await ledger_service.ensure_financial_year(db, comp, 2026, on=pay_date)
        vno = await ledger_service._next_voucher_number(db, bank_j.id, fy.year)
        tx_pay = Transaction(
            journal_id=bank_j.id,
            transaction_id=vno,
            financial_year=fy.year,
            period=pay_date.month,
            transaction_date=pay_date,
            gl_posting_date=pay_date,
            description="Samleinnbetaling A og B",
            voucher_type="innbetaling",
        )
        tx_pay.lines = [
            TransactionLine(
                record_id="1",
                account=bank_acc,
                description="Bank inn",
                debit=Decimal("800.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=ar_acc,
                party_id=doc_a.party_id,
                settles_document_pk=inv_a,
                description="Betaling A",
                debit=Decimal("0.00"),
                credit=Decimal("500.00"),
            ),
            TransactionLine(
                record_id="3",
                account=ar_acc,
                party_id=doc_b.party_id,
                settles_document_pk=inv_b,
                description="Betaling B",
                debit=Decimal("0.00"),
                credit=Decimal("300.00"),
            ),
        ]
        posting.post(tx_pay)
        db.add(tx_pay)
        await db.flush()

        # Reallocate A -> C.
        stl_a = await faktura_payments.settlement_of(db, company=comp, document=doc_a)
        assert stl_a is not None
        await faktura_payments.transfer_payments_between_invoices(
            db,
            company=comp,
            original=doc_a,
            replacement=doc_c,
            settlement=stl_a,
            transfer_date=date(2026, 2, 12),
        )

        # Now reverse tx_pay via invoice B! Must unwind A -> C AND tx_pay.
        await faktura_payments.reverse_payment(
            db,
            company=comp,
            document_pk=inv_b,
            voucher_pk=tx_pay.id,
        )
        states = await faktura_payments.settlements(
            db, company=comp, documents=[doc_a, doc_b, doc_c]
        )
        assert states[inv_a].paid == Decimal("0.00")
        assert states[inv_b].paid == Decimal("0.00")
        assert states[inv_c].paid == Decimal("0.00")

    in_app(client, _run_multi_invoice)

    # --- Scenario B: Multi-hop A -> B -> C (all 3 entry points) ---
    for mode in ("from_middle", "from_source", "reverse_all_source"):
        h_a = _issue_inv(f"Hop A {mode}", "400.00")
        h_b = _issue_inv(f"Hop B {mode}", "400.00")
        h_c = _issue_inv(f"Hop C {mode}", "400.00")

        async def _run_hop(
            db: AsyncSession, a: int = h_a, b: int = h_b, c: int = h_c, m: str = mode
        ) -> None:
            from myntos.domain.faktura import service as faktura_service

            comp = await db.get(Company, cid)
            assert comp is not None
            doc_a = await faktura_service.get_document(db, company=comp, document_pk=a)
            doc_b = await faktura_service.get_document(db, company=comp, document_pk=b)
            doc_c = await faktura_service.get_document(db, company=comp, document_pk=c)
            await faktura_payments.register_payment(
                db,
                company=comp,
                document_pk=a,
                amount=Decimal("400.00"),
                paid_on=date(2026, 2, 10),
                today=date(2026, 2, 20),
            )
            stl_a = await faktura_payments.settlement_of(db, company=comp, document=doc_a)
            assert stl_a is not None
            realloc_1, _, _ = await faktura_payments.transfer_payments_between_invoices(
                db,
                company=comp,
                original=doc_a,
                replacement=doc_b,
                settlement=stl_a,
                transfer_date=date(2026, 2, 11),
            )
            stl_b = await faktura_payments.settlement_of(db, company=comp, document=doc_b)
            assert stl_b is not None
            await faktura_payments.transfer_payments_between_invoices(
                db,
                company=comp,
                original=doc_b,
                replacement=doc_c,
                settlement=stl_b,
                transfer_date=date(2026, 2, 12),
            )
            if m == "from_middle":
                await faktura_payments.reverse_payment(
                    db,
                    company=comp,
                    document_pk=b,
                    voucher_pk=realloc_1.id,
                )
            elif m == "from_source":
                await faktura_payments.reverse_payment(
                    db,
                    company=comp,
                    document_pk=a,
                    voucher_pk=realloc_1.id,
                )
            else:
                await faktura_payments.reverse_all_payments(
                    db,
                    company=comp,
                    document_pk=a,
                )
            states = await faktura_payments.settlements(
                db, company=comp, documents=[doc_a, doc_b, doc_c]
            )
            assert states[a].paid == Decimal("0.00"), f"{m}: A stayed paid"
            assert states[b].paid == Decimal("0.00"), f"{m}: B stayed paid"
            assert states[c].paid == Decimal("0.00"), f"{m}: C stayed paid"

        in_app(client, _run_hop)


# --- #10: auto_settle catches FakturaError on supplier settlement ---------------------


def test_auto_settle_catches_faktura_error_on_supplier_settlement(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PaymentExceedsOutstandingError (FakturaError) on supplier auto-settle is caught."""
    company = signed_in_company(client)
    cid = int(company["id"])

    async def _run(db: AsyncSession) -> None:
        from myntos.domain.ledger.chart import PAYABLES_ACCOUNT
        from myntos.domain.leverandor import service as leverandor_service

        comp = await db.get(Company, cid)
        assert comp is not None
        ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        if ba is None:
            ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
            db.add(ba)
            await db.flush()
        ap_acc = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == PAYABLES_ACCOUNT
            )
        )
        assert ap_acc is not None
        sup = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="SUP-W7",
            name="Leverandør W7 AS",
            balance_account_id=ap_acc.id,
        )
        db.add(sup)
        await db.flush()

        await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=sup.id,
            invoice_number="INV-W7-1",
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 2, 20),
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("1000.00"),
                    tax_code="0",
                )
            ],
            payment_reference="12345678903",
        )
        sf = BankStatementFile(
            company_id=cid,
            filename="w7.xml",
            content_type="application/xml",
            byte_size=100,
            sha256="a" * 64,
            storage_key=f"bank/{cid}/w7.xml",
            camt_version="ztl-v2",
        )
        db.add(sf)
        await db.flush()
        st = BankStatement(
            company_id=cid,
            file_id=sf.id,
            bank_account_id=ba.id,
            statement_ref="STMT-W7",
            from_date=date(2026, 2, 1),
            to_date=date(2026, 2, 28),
            opening_balance=Decimal("5000.00"),
            closing_balance=Decimal("4000.00"),
        )
        db.add(st)
        await db.flush()
        line = BankStatementLine(
            company_id=cid,
            statement_id=st.id,
            bank_account_id=ba.id,
            booking_date=date(2026, 2, 10),
            amount=Decimal("1000.00"),
            direction=CashFlowDirection.UT,
            currency="NOK",
            kid="12345678903",
            dedup_key="w7-sup-1",
        )
        db.add(line)
        await db.flush()

        called: list[int] = []

        async def _raise_exceeds(*_a: Any, **_kw: Any) -> Any:
            called.append(1)
            raise PaymentExceedsOutstandingError("allerede betalt av annen prosess")

        monkeypatch.setattr(auto_settle, "settle_supplier_invoice_from_line", _raise_exceeds)
        res = await auto_settle.auto_settle_exact_kid_matches(
            db, company=comp, bank_account_id=ba.id, created_by_user_id=None
        )
        assert called == [1]
        assert res.supplier_invoices_settled == 0

    in_app(client, _run)


# --- #12: Cross-border FX band + split-voucher detection ------------------------------


def test_psd2_fx_fee_rejection_and_split_voucher_e2e_detection(client: TestClient) -> None:
    """Wave 7 #12:
    - Cross-border FX with exchange_rate & cost_amount=None rejects 50 kr fee line and matches
      principal converted amount; missing both cost_amount & exchange_rate refuses blind matching.
    - _find_matched_e2e_voucher finds vouchers reconciled via BankVoucherSplitLine.
    """
    fx_with_rate = BankPaymentInstruction(
        company_id=1,
        end_to_end_id="E2E-FX-1",
        source_account="12345678903",
        creditor_name="Berlin GmbH",
        creditor_account="DE89370400440532013000",
        amount=Decimal("1000.00"),
        currency="EUR",
        due_date=date(2026, 2, 15),
        cost_amount=None,
        cost_currency=None,
        exchange_rate="11.50",
        status="Completed",
    )
    band = _booking_guards.expected_psd2_nok_band(fx_with_rate)
    assert band is not None
    lo, hi = band
    assert lo < Decimal("11500.00") < hi
    # 50 kr bank fee line MUST NOT hijack principal instruction!
    assert (
        _booking_guards._psd2_instruction_matches_nok_amount(fx_with_rate, Decimal("50.00"))
        is False
    )
    # Principal converted debit MUST match!
    assert (
        _booking_guards._psd2_instruction_matches_nok_amount(fx_with_rate, Decimal("11520.00"))
        is True
    )

    fx_without_rate = BankPaymentInstruction(
        company_id=1,
        end_to_end_id="E2E-FX-2",
        source_account="12345678903",
        creditor_name="Berlin GmbH",
        creditor_account="DE89370400440532013000",
        amount=Decimal("1000.00"),
        currency="EUR",
        due_date=date(2026, 2, 15),
        cost_amount=None,
        cost_currency=None,
        exchange_rate=None,
        status="Completed",
    )
    assert _booking_guards.expected_psd2_nok_band(fx_without_rate) is None
    assert (
        _booking_guards._psd2_instruction_matches_nok_amount(fx_without_rate, Decimal("50.00"))
        is False
    )

    # Split-voucher detection in _find_matched_e2e_voucher:
    company = signed_in_company(client)
    cid = int(company["id"])

    async def _run_split(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        if ba is None:
            ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
            db.add(ba)
            await db.flush()
        tx = await ledger_service.record_cash_flow(
            db,
            company=comp,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 2, 10),
            description="Samlet utbetaling",
            gross_amount=Decimal("2000.00"),
            tax_code="0",
            payment_account_number=BANK_ACCOUNT,
        )
        sf = BankStatementFile(
            company_id=cid,
            filename="split.xml",
            content_type="application/xml",
            byte_size=100,
            sha256="b" * 64,
            storage_key=f"bank/{cid}/split.xml",
            camt_version="ztl-v2",
        )
        db.add(sf)
        await db.flush()
        st = BankStatement(
            company_id=cid,
            file_id=sf.id,
            bank_account_id=ba.id,
            statement_ref="STMT-W7-SPLIT",
            from_date=date(2026, 2, 1),
            to_date=date(2026, 2, 28),
            opening_balance=Decimal("5000.00"),
            closing_balance=Decimal("4000.00"),
        )
        db.add(st)
        await db.flush()
        line = BankStatementLine(
            company_id=cid,
            statement_id=st.id,
            bank_account_id=ba.id,
            booking_date=date(2026, 2, 10),
            amount=Decimal("1000.00"),
            direction=CashFlowDirection.UT,
            currency="NOK",
            end_to_end_id="MYN-SPLIT-E2E-1",
            dedup_key="w7-split-1",
        )
        db.add(line)
        await db.flush()
        db.add(
            BankVoucherSplitLine(
                company_id=cid,
                transaction_pk=tx.id,
                bank_line_id=line.id,
                allocated_amount=Decimal("1000.00"),
            )
        )
        await db.flush()

        found = await ztl_booking._find_matched_e2e_voucher(
            db,
            company=comp,
            norm_e2e="MYN-SPLIT-E2E-1",
            expected_nok=Decimal("1000.00"),
        )
        assert found is not None
        assert found.id == tx.id

    in_app(client, _run_split)


# --- #23: Portal email does not revert concurrent Quote status transitions ------------


def test_quote_email_does_not_revert_concurrent_quote_acceptance(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a Quote transitions UTKAST -> AKSEPTERT while SMTP is in flight, portal_delivery
    keeps status AKSEPTERT instead of silently reverting it to SENDT."""
    company = signed_in_company(client)
    cid = int(company["id"])
    verify_latest_email(client)
    _configure_eea_smtp(monkeypatch)

    q_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Tilbud W7 AS",
            "buyer_is_business": False,
            "buyer_email": "tilbud-w7@example.no",
            "issue_date": "2026-02-01",
            "valid_until": "2026-03-01",
            "lines": [
                {
                    "description": "Prosjekt",
                    "quantity": "1",
                    "unit_price": "2500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert q_resp.status_code == 201, q_resp.text
    quote_id = int(q_resp.json()["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    def _accept_during_smtp(_msg: Any, _cfg: Any) -> None:
        # Simulate another request transitioning UTKAST -> AKSEPTERT while SMTP is in flight.
        async def _flip() -> None:
            async with sessions() as other_db:
                q = await other_db.get(Quote, quote_id)
                assert q is not None
                q.status = QuoteStatus.AKSEPTERT
                await other_db.commit()

        # Run via dedicated event loop? We're inside asyncio.to_thread from doc_mail,
        # so asyncio.run works cleanly in the worker thread!
        asyncio.run(_flip())

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _accept_during_smtp)

    send_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": quote_id,
            "recipient_email": "tilbud-w7@example.no",
        },
    )
    assert send_resp.status_code == 201, send_resp.text

    # Quote status MUST remain AKSEPTERT (NOT reverted to SENDT)!
    q_after = in_app(client, lambda db: db.get(Quote, quote_id))
    assert q_after is not None
    assert q_after.status is QuoteStatus.AKSEPTERT


# --- #24: ZTL initiate_payments commits Initiating BEFORE HTTP (zero DB locks held) ---


def test_ztl_initiate_payments_commits_initiating_before_http_and_reconciles(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """initiate_payments commits an Initiating reservation before calling ZTL HTTP,
    updates on success, removes on single-item 4xx, and marks Unknown on timeout."""
    company = signed_in_company(client)
    cid = int(company["id"])
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _allow_plan(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(ztl_payments, "require_plan_access", _allow_plan)

    async def _seed(db: AsyncSession) -> tuple[int, int]:
        ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        if ba is None:
            ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
            db.add(ba)
            await db.flush()
        db.add(
            BankPaymentFeeAgreement(
                company_id=cid,
                accepted=True,
                accepted_at=datetime.now(UTC),
                terms_version="v1",
            )
        )
        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            status="aktiv",
            valid_days=180,
            external_consent_id="cons-w7",
            bic="DNBANOKKXXX",
        )
        db.add(consent)
        await db.flush()
        acct = BankConnectedAccount(
            company_id=cid,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            provider="ztl",
            external_account_id="acct-w7",
            bban="12345678903",
            currency="NOK",
        )
        db.add(acct)
        await db.flush()
        return consent.id, acct.id

    consent_id, acct_id = in_app(client, _seed)

    observed_statuses_during_http: list[str] = []

    class _ObservingZtlClient:
        def __init__(self, mode: str) -> None:
            self.mode = mode

        async def list_supported_banks(self, _country: str) -> list[Any]:
            return []

        async def get_account_balance(self, **_kw: Any) -> ZtlAccountBalance:
            return ZtlAccountBalance(
                account_id="acct-w7",
                booked_amount=Decimal("50000.00"),
                booked_currency="NOK",
                available_amount=Decimal("50000.00"),
                available_currency="NOK",
            )

        async def create_domestic_payment(
            self, *, consent_id: str, psu: PsuContext, payload: dict[str, Any]
        ) -> ZtlPaymentCreation:
            e2e = payload["metadata"]["endToEndId"]
            # Read via a separate session: MUST already see committed status="Initiating".
            async with sessions() as obs_db:
                row = await obs_db.scalar(
                    select(BankPaymentInstruction).where(
                        BankPaymentInstruction.company_id == cid,
                        BankPaymentInstruction.end_to_end_id == e2e,
                    )
                )
                assert row is not None, "Initiating reservation must be committed before ZTL HTTP!"
                observed_statuses_during_http.append(row.status)

            if self.mode == "4xx":
                raise InvalidOpenBankingRequestError("Ugyldig kontonummer")
            if self.mode == "timeout":
                raise httpx.ReadTimeout("ZTL timed out")
            return ZtlPaymentCreation(
                payment_id=f"ztl-pay-{e2e}",
                payment_status=ZtlPaymentStatus(
                    status="Unsigned",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=datetime.now(UTC),
                ),
                ztl_request_id="req-w7",
            )

    psu = PsuContext(ip_address="198.51.100.1", user_agent="pytest")
    due = date.today() + timedelta(days=3)
    while due.weekday() >= 5:
        due += timedelta(days=1)

    async def _run_cases(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        # 1. Success path
        res = await ztl_payments.initiate_payments(
            db,
            company=comp,
            items=[
                PaymentLineInput(
                    creditor_name="Mottaker 1",
                    creditor_account="12345678903",
                    amount=Decimal("250.00"),
                    due_date=due,
                    message="Test 1",
                    end_to_end_id="W7-OK-1",
                )
            ],
            psu=psu,
            connected_account_id=acct_id,
            consent_id=consent_id,
            client=_ObservingZtlClient("ok"),  # type: ignore[arg-type]
        )
        assert res.succeeded_count == 1
        assert res.instructions[0].status == "Unsigned"
        assert res.instructions[0].external_payment_id == "ztl-pay-W7-OK-1"

        # 2. Single-item 4xx cancels the Initiating reservation cleanly.
        with pytest.raises(InvalidOpenBankingRequestError):
            await ztl_payments.initiate_payments(
                db,
                company=comp,
                items=[
                    PaymentLineInput(
                        creditor_name="Mottaker 2",
                        creditor_account="12345678903",
                        amount=Decimal("250.00"),
                        due_date=due,
                        message="Test 2",
                        end_to_end_id="W7-4XX-2",
                    )
                ],
                psu=psu,
                connected_account_id=acct_id,
                consent_id=consent_id,
                client=_ObservingZtlClient("4xx"),  # type: ignore[arg-type]
            )
        cancelled_row = await db.scalar(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == cid,
                BankPaymentInstruction.end_to_end_id == "W7-4XX-2",
            )
        )
        assert cancelled_row is None

        # 3. Network timeout transitions Initiating -> Unknown.
        with pytest.raises(OpenBankingRemoteError):
            await ztl_payments.initiate_payments(
                db,
                company=comp,
                items=[
                    PaymentLineInput(
                        creditor_name="Mottaker 3",
                        creditor_account="12345678903",
                        amount=Decimal("250.00"),
                        due_date=due,
                        message="Test 3",
                        end_to_end_id="W7-TMO-3",
                    )
                ],
                psu=psu,
                connected_account_id=acct_id,
                consent_id=consent_id,
                client=_ObservingZtlClient("timeout"),  # type: ignore[arg-type]
            )
        unk_row = await db.scalar(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == cid,
                BankPaymentInstruction.end_to_end_id == "W7-TMO-3",
            )
        )
        assert unk_row is not None
        assert unk_row.status == "Unknown"
        assert unk_row.status_reason == "NetworkTimeout"

    in_app(client, _run_cases)
    assert observed_statuses_during_http == ["Initiating", "Initiating", "Initiating"]


# --- Structural locks, dead-code removal, and deduplication checks (#6-#38) -----------


def test_wave7_lock_order_cleanup_and_dedup_invariants() -> None:
    """Verify all Wave 7 lock orders, post-lock re-checks, dead-symbol removals, and dedups."""
    # #6: closure.py post-lock checks & Organization -> Company lock
    close_src = inspect.getsource(closure.close_company)
    assert "locked.closed_at is not None" in close_src
    reopen_src = inspect.getsource(closure.reopen_company)
    assert reopen_src.index("select(Organization.id)") < reopen_src.index("select(Company)")
    assert "IntegrityError" in reopen_src
    purge_src = inspect.getsource(closure.purge_expired)
    assert "with_for_update()" in purge_src
    assert purge_src.index("with_for_update()") < purge_src.index("_delete_books")

    # #7 & #8: auto_purring Company -> AutoPurringPlan lock & sweep advisory lock
    upsert_src = inspect.getsource(auto_purring.upsert_auto_purring_plan)
    assert upsert_src.index("select(Company.id)") < upsert_src.index("select(AutoPurringPlan)")
    run_src = inspect.getsource(auto_purring.run_due_auto_purring)
    assert "_try_company_sweep_lock" in run_src
    assert "expected_sequence_no=" in run_src
    assert "expected_fee_amount=" in run_src

    # #11: dedup.py pre-locks all lines in one ascending FOR UPDATE call
    dedup_src = inspect.getsource(dedup.plan_bank_lines)
    assert "_lock_lines_for_heal(" in dedup_src
    assert dedup_src.index("_lock_lines_for_heal(") < dedup_src.index(
        "_heal_excess_ztl_duplicates("
    )

    # #13: first_year_change locks FinancialYear ASC FOR UPDATE; opening locks Company -> FY
    fyc_src = inspect.getsource(first_year_change.change_first_financial_year)
    assert fyc_src.index("select(Company.id)") < fyc_src.index("FinancialYear.year.asc()")
    assert ".with_for_update()" in fyc_src
    for open_fn in (arsoppgjor_opening.post_opening, arsoppgjor_opening.reverse_opening):
        src = inspect.getsource(open_fn)
        assert src.index("select(Company.id)") < src.index("select(FinancialYear)")

    # #14: fravaer get_absence(for_update=True) in all mutators & NAV refund creation
    assert "for_update" in inspect.signature(fravaer_absences.get_absence).parameters
    for abs_fn in (
        fravaer_absences.update_absence,
        fravaer_absences.delete_absence,
        fravaer_absences.approve_absence,
        fravaer_absences.reject_absence,
        inntektsmelding_drafts.create_nav_refund_from_absence,
    ):
        assert "for_update=True" in inspect.getsource(abs_fn)

    # #15 & #28: mva/elsewhere.withdraw & mva/settlement.post_settlement_for_filing
    lock_company_src = inspect.getsource(mva_naering.lock_company)
    assert "select(Company)" in lock_company_src
    assert ".with_for_update()" in lock_company_src
    assert "populate_existing=True" in lock_company_src
    withdraw_src = inspect.getsource(mva_elsewhere.withdraw)
    assert withdraw_src.index("naering_module.lock_company(") < withdraw_src.index(
        "select(MvaFiling)"
    )
    assert "populate_existing=True" in withdraw_src
    post_settle_src = inspect.getsource(mva_settlement.post_settlement_for_filing)
    assert post_settle_src.index("naering_module.lock_company(") < post_settle_src.index(
        "select(MvaFiling)"
    )
    assert "populate_existing=True" in post_settle_src

    # #16: timer periods Employee lock + contractor Company lock
    sub_src = inspect.getsource(timer_periods.submit_timesheet_period)
    assert sub_src.index("select(Employee.id)") < sub_src.index("select(TimesheetPeriod)")
    self_sub_src = inspect.getsource(timer_self_views.submit_self_timesheet_period)
    company_lock_pos = self_sub_src.index("_lock_open_company(db, company)")
    assert company_lock_pos < self_sub_src.index("select(TimesheetPeriod)", company_lock_pos)

    # #23: portal_delivery stages share link & re-locks Quote FOR UPDATE
    pd_src = inspect.getsource(portal_delivery._dispatch_portal_email)
    assert pd_src.index("release_db_before_io") < pd_src.index("send_document_email")
    assert pd_src.index("send_document_email") < pd_src.index("Quote.id ==")
    assert "QuoteStatus.UTKAST" in pd_src

    # #24: _nav_inntektsmelding acquires token BEFORE locking; ztl_payments commits pre-HTTP
    nav_src = inspect.getsource(_nav_inntektsmelding.submit_inntektsmelding_to_nav)
    assert nav_src.index("_call_acquire_nav_token") < nav_src.index("with_for_update()")
    assert nav_src.index("await db.commit()") < nav_src.index("submit_inntektsmelding(")
    ztl_src = inspect.getsource(ztl_payments.initiate_payments)
    assert ztl_src.index("release_db_before_io") < ztl_src.index("get_account_balance")
    assert ztl_src.index("reserve_payment_line") < ztl_src.index("create_domestic_payment")
    assert "await db.commit()" in inspect.getsource(_payment_reservation.reserve_payment_line)

    # #25: oppgjor settlement & zreport lock Company -> FinancialYear -> Journal(BILAG)
    opp_lock_src = inspect.getsource(oppgjor_common.lock_company_for_oppgjor)
    assert (
        opp_lock_src.index("select(Company)")
        < opp_lock_src.index("ensure_financial_year")
        < opp_lock_src.index("select(Journal.id)")
    )
    assert opp_lock_src.count("with_for_update(") >= 2
    assert "lock_company_for_oppgjor(" in inspect.getsource(oppgjor_settlement.book_settlement)
    assert "lock_company_for_oppgjor(" in inspect.getsource(oppgjor_zreport.book_z_report)
    opp_s_src = inspect.getsource(oppgjor_settlement._find_standing_duplicate_settlement)
    assert "lock_company_for_oppgjor(" in opp_s_src or (
        opp_s_src.index("select(Company.id)") < opp_s_src.index("select(Journal.id)")
    )
    opp_z_src = inspect.getsource(oppgjor_zreport._find_standing_duplicate_z_report)
    assert "lock_company_for_oppgjor(" in opp_z_src or (
        opp_z_src.index("select(Company.id)") < opp_z_src.index("select(Journal.id)")
    )

    # #26: lager/warehouses all 4 mutators lock Company FOR [NO KEY] UPDATE
    assert "with_for_update(key_share=True)" in inspect.getsource(
        lager_warehouses._lock_open_company
    )
    for wh_fn in (
        lager_warehouses.create_warehouse,
        lager_warehouses.update_warehouse,
        lager_warehouses.delete_warehouse,
        lager_warehouses.upsert_item_settings,
    ):
        wh_src = inspect.getsource(wh_fn)
        assert "_lock_open_company(db, company)" in wh_src

    # #27: anlegg/register canonical Company -> FixedAsset (ASC) -> FinancialYear
    assert "with_for_update()" in inspect.getsource(anlegg_register._building)
    assert "with_for_update()" in inspect.getsource(anlegg_register._lock_open_company)
    for asset_fn in (
        anlegg_register.create_asset,
        anlegg_register.update_asset,
        anlegg_register.delete_asset,
        anlegg_register.dispose,
        anlegg_register.undo_disposal,
        anlegg_register.set_openings,
    ):
        assert "_lock_open_company(db, company)" in inspect.getsource(asset_fn)
    assert "FixedAsset.id.asc()" in inspect.getsource(anlegg_register.update_asset)

    # #36 & #37: removed dead symbols
    assert not hasattr(reminder_service, "undo_undelivered_reminder")
    assert not hasattr(faktura_reminders, "undo_undelivered_reminder")
    assert not hasattr(altinn_pkg, "AUTHORIZED_PARTIES_SCOPE")
    assert not hasattr(bank_booking, "_OBLIGATION_TYPE_ACCOUNTS")
    assert not hasattr(bank_booking, "_psd2_instruction_matches_nok_amount")
    assert not hasattr(auto_purring, "_FIRST_SWEEP_DELAY_SECONDS")
    assert not hasattr(auto_purring, "_MIN_SWEEP_INTERVAL_SECONDS")
    assert not hasattr(auto_purring, "_OSLO")

    # #38: shared deduplicated helpers
    assert callable(ztl_booking.normalize_source_account_key)
    assert not hasattr(ztl_booking, "_normalize_source_account_key")
    assert ztl_booking.normalize_source_account_key("1234.56.78903") == "12345678903"
    assert callable(altinn_import.default_token_fetcher)
    assert not hasattr(altinn_import, "_default_token_fetcher")
    assert not hasattr(arsoppgjor_opening, "_amount_problem")
    assert not hasattr(manuelt_bilag_service, "_amount_problem")
    assert posting.validate_debit_credit_line(Decimal("100.00"), Decimal("0.00")) is None
    assert posting.validate_debit_credit_line(Decimal("-1.00"), Decimal("0.00")) is not None
    assert posting.validate_debit_credit_line(Decimal("1.001"), Decimal("0.00")) is not None
    assert posting.validate_debit_credit_line(Decimal("1.00"), Decimal("1.00")) is not None
    assert posting.validate_debit_credit_line(Decimal("0.00"), Decimal("0.00")) is not None
    assert issubclass(aarsregnskap_pdf._DocWriter, PdfFlowWriter)
    assert issubclass(aksjonaer_pdf._PdfBuilder, PdfFlowWriter)
    # Also ensure reversals connected component helper exists and covers multi-invoice payments
    rev_src = inspect.getsource(faktura_reversals._connected_reallocation_document_ids)
    assert "settles_document_pk" in rev_src
    # Unused import guard check
    assert tilbud_service is not None
