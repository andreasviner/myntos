"""Pass-10 audit regression tests for be-faktura-portal-recurring.

Covers:
- Refusing reversal of reminder fee/interest vouchers (REMINDER_VOUCHER_TYPE)
  on written-off (TAPSFORT) invoices via reverse_cashflow_voucher until the
  bad-debt write-off voucher is reversed first (preserving AlreadyReversedError
  when the reminder voucher was already reversed)
- Refusing reversal of customer payments on written-off invoices across
  reverse_payment, reverse_all_payments, reverse_cashflow_voucher, and
  endre-dato payment reallocation chains until the write-off is reversed first
- Defense-in-depth written_off > 0 guard in write_off_invoice and reminder
  eligibility / evaluation
- Pre-seeding optional reminder accounts (3900 / 8050) BEFORE the Phase 1
  per-invoice loop acquires Journal(SALG) FOR UPDATE inside multi-invoice
  manual auto-purring runs (preventing Journal(SALG) -> FinancialYear lock
  inversion against close_year / issue / credit_note)
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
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

from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura.errors import (
    InvoiceNotWritableOffError,
    ReminderNotAllowedError,
)
from myntos.domain.faktura.models import ReminderKind, SalesDocument
from myntos.domain.faktura.payments import PaymentState, Settlement
from myntos.domain.faktura.reminders.eligibility import _compute_eligibility, _evaluate_reminder
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import INTEREST_INCOME_ACCOUNT
from myntos.domain.ledger.models import Account, Company
from myntos.domain.ledger.posting import ZERO
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company

TODAY = payment_service.today_in_norway()


def _run_in_db(database_url: str, fn: Any) -> Any:
    async def _runner() -> Any:
        engine: AsyncEngine = create_async_engine(database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as db:
                return await fn(db)
        finally:
            await engine.dispose()

    return asyncio.run(_runner())


def _issue_overdue_invoice(
    client: TestClient,
    cid: int,
    *,
    days_overdue: int = 20,
    unit_price: str = "1000.00",
    buyer_name: str = "Tapsført Kunde AS",
) -> dict[str, Any]:
    due = TODAY - timedelta(days=days_overdue)
    issue_day = due - timedelta(days=14)
    draft = create_draft(
        client,
        cid,
        buyer_name=buyer_name,
        issue_date=issue_day.isoformat(),
        delivery_date=issue_day.isoformat(),
        due_date=due.isoformat(),
        lines=[
            {
                "description": "Konsulenttjenester",
                "quantity": "1",
                "unit_price": unit_price,
                "tax_code": "3",
            }
        ],
    )
    resp = issue(client, cid, draft["id"])
    assert resp.status_code in (200, 201), resp.text
    payload: dict[str, Any] = resp.json()
    return payload


# --- 1. Reminder voucher reversal blocked while invoice is written off ------------------


def test_reverse_reminder_voucher_blocked_while_invoice_written_off(
    client: TestClient,
) -> None:
    """Reversing a REMINDER_VOUCHER_TYPE on a TAPSFORT invoice must fail 409 until
    the write-off voucher itself is reversed first; an already-reversed reminder
    still returns 409 already_reversed.
    """
    cid = signed_in_company(client)["id"]
    inv = _issue_overdue_invoice(client, cid, days_overdue=25)

    # First reminder reversed BEFORE write-off -> must later still answer already_reversed.
    rem_early = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": (TODAY - timedelta(days=5)).isoformat(),
            "include_interest": False,
        },
    )
    assert rem_early.status_code == 201, rem_early.text
    early_voucher_id = rem_early.json()["voucher_id"]
    assert early_voucher_id is not None

    rev_early = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{early_voucher_id}/reversal",
    )
    assert rev_early.status_code == 201, rev_early.text

    # Second (standing) reminder with statutory fee + interest.
    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": TODAY.isoformat(),
            "include_interest": True,
        },
    )
    assert rem.status_code == 201, rem.text
    rem_voucher_id = rem.json()["voucher_id"]
    assert rem_voucher_id is not None

    # Write off the full open receivable (invoice principal + reminder fee & interest).
    wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo.status_code == 201, wo.text
    wo_voucher_id = wo.json()["voucher_id"]

    # Trying to reverse the standing reminder while written off must be refused (409).
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{rem_voucher_id}/reversal",
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "cannot_reverse_here"
    assert "tapsført" in blocked.json()["detail"].lower()

    # The already-reversed earlier reminder still answers already_reversed.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{early_voucher_id}/reversal",
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "already_reversed"

    # Invoice stays cleanly TAPSFORT with 0.00 outstanding (no phantom negative 1500 credit).
    inv_after = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert inv_after["payment_state"] == "tapsfort"
    assert Decimal(inv_after["outstanding"]) == Decimal("0.00")

    # Once the write-off voucher is reversed first, reversing the reminder succeeds cleanly.
    rev_wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{wo_voucher_id}/reversal",
    )
    assert rev_wo.status_code == 201, rev_wo.text

    rev_rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{rem_voucher_id}/reversal",
    )
    assert rev_rem.status_code == 201, rev_rem.text

    inv_final = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert inv_final["payment_state"] == "ubetalt"
    assert Decimal(inv_final["outstanding"]) == Decimal("1250.00")


# --- 2. Customer payment reversal blocked while invoice is written off ------------------


def test_reverse_payment_blocked_while_invoice_written_off_across_all_entry_points(
    client: TestClient,
) -> None:
    """Reversing a partial payment on a written-off invoice must be refused across
    reverse_payment, reverse_all_payments, and reverse_cashflow_voucher until the
    bad-debt write-off is reversed first.
    """
    cid = signed_in_company(client)["id"]
    inv = _issue_overdue_invoice(client, cid, days_overdue=25, unit_price="1000.00")

    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "500.00", "payment_method": "bank"},
    )
    assert pay.status_code == 201, pay.text
    pay_voucher_id = pay.json()["payments"][0]["voucher_id"]

    wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo.status_code == 201, wo.text
    wo_voucher_id = wo.json()["voucher_id"]

    # 1) Single-payment reversal route -> 409 not_payable
    r_one = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/{pay_voucher_id}/reverser",
    )
    assert r_one.status_code == 409, r_one.text
    assert r_one.json()["code"] == "not_payable"
    assert "tapsført" in r_one.json()["detail"].lower()

    # 2) Reverse-all-payments route -> 409 not_payable
    r_all = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/reverser",
    )
    assert r_all.status_code == 409, r_all.text
    assert r_all.json()["code"] == "not_payable"
    assert "tapsført" in r_all.json()["detail"].lower()

    # 3) Cashflow register reversal route -> 409 cannot_reverse_here
    r_cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{pay_voucher_id}/reversal",
    )
    assert r_cf.status_code == 409, r_cf.text
    assert r_cf.json()["code"] == "cannot_reverse_here"
    assert "tapsført" in r_cf.json()["detail"].lower()

    # After reversing the write-off first, reversing the payment succeeds cleanly.
    rev_wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{wo_voucher_id}/reversal",
    )
    assert rev_wo.status_code == 201, rev_wo.text

    r_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/{pay_voucher_id}/reverser",
    )
    assert r_ok.status_code == 201, r_ok.text
    assert r_ok.json()["payment_state"] == "ubetalt"
    assert Decimal(r_ok.json()["outstanding"]) == Decimal("1250.00")


# --- 3. Reallocation-chain reversal blocked when replacement invoice is written off -----


def test_reverse_moved_payment_chain_blocked_when_replacement_invoice_written_off(
    client: TestClient,
) -> None:
    """If invoice A was partially paid, redated to B (moving the payment via
    betalingsomforing), and B's remaining balance was written off, unwinding the
    payment from A, B, or cashflow must be refused until B's write-off is reversed.
    """
    cid = signed_in_company(client)["id"]
    inv_a = _issue_overdue_invoice(client, cid, days_overdue=25, unit_price="1000.00")

    pay_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "400.00", "payment_method": "bank"},
    )
    assert pay_a.status_code == 201, pay_a.text
    orig_pay_voucher_id = pay_a.json()["payments"][0]["voucher_id"]

    # Redate A to a slightly different issue date, producing replacement invoice B.
    new_issue = TODAY - timedelta(days=30)
    new_due = TODAY - timedelta(days=16)
    redated = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/endre-dato",
        json={
            "issue_date": new_issue.isoformat(),
            "due_date": new_due.isoformat(),
        },
    )
    assert redated.status_code == 201, redated.text
    inv_b_id = redated.json()["replacement"]["id"]

    inv_b = client.get(f"/api/v1/companies/{cid}/faktura/{inv_b_id}").json()
    assert inv_b["payment_state"] == "delvis_betalt"
    realloc_voucher_id = inv_b["payments"][0]["voucher_id"]

    # Write off B's remaining 850.00 kr.
    wo_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b_id}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo_b.status_code == 201, wo_b.text
    wo_b_voucher_id = wo_b.json()["voucher_id"]

    # Reversing original payment P via cashflow must fail (would unwind R on written-off B).
    cf_block = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{orig_pay_voucher_id}/reversal",
    )
    assert cf_block.status_code == 409, cf_block.text
    assert cf_block.json()["code"] == "cannot_reverse_here"

    # Reversing R directly on B (single or reverse-all) must fail 409 not_payable.
    b_one = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b_id}/innbetalinger/{realloc_voucher_id}/reverser",
    )
    assert b_one.status_code == 409, b_one.text
    assert b_one.json()["code"] == "not_payable"

    b_all = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b_id}/innbetalinger/reverser",
    )
    assert b_all.status_code == 409, b_all.text
    assert b_all.json()["code"] == "not_payable"

    # Reversing P on credited source invoice A must also fail 409 not_payable.
    a_one = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/innbetalinger/{orig_pay_voucher_id}/reverser",
    )
    assert a_one.status_code == 409, a_one.text
    assert a_one.json()["code"] == "not_payable"

    # Once B's write-off is reversed, unwinding the chain via cashflow succeeds cleanly.
    rev_wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{wo_b_voucher_id}/reversal",
    )
    assert rev_wo.status_code == 201, rev_wo.text

    cf_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{orig_pay_voucher_id}/reversal",
    )
    assert cf_ok.status_code == 201, cf_ok.text

    inv_b_final = client.get(f"/api/v1/companies/{cid}/faktura/{inv_b_id}").json()
    assert inv_b_final["payment_state"] == "ubetalt"
    assert Decimal(inv_b_final["outstanding"]) == Decimal("1250.00")


# --- 4. Defense-in-depth written_off > 0 guard in eligibility & write_off_invoice -------


def test_written_off_nonzero_blocks_second_write_off_and_reminders(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if an invoice has written_off > 0 with non-TAPSFORT state (e.g. legacy
    data), eligibility, reminder evaluation, and write_off_invoice must refuse it.
    """
    cid = signed_in_company(client)["id"]
    inv = _issue_overdue_invoice(client, cid, days_overdue=20)

    async def _check(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        doc = await db.scalar(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(SalesDocument.id == inv["id"], SalesDocument.company_id == cid)
        )
        assert doc is not None
        partial_wo_settlement = Settlement(
            paid=ZERO,
            outstanding=Decimal("500.00"),
            state=PaymentState.DELVIS_BETALT,
            payments=(),
            written_off=Decimal("750.00"),
        )
        elig = _compute_eligibility(
            document=doc, settlement=partial_wo_settlement, records=[], as_of=TODAY
        )
        assert elig.can_write_off is False

        with pytest.raises(ReminderNotAllowedError, match="tapsført"):
            _evaluate_reminder(
                document=doc,
                settlement=partial_wo_settlement,
                records=[],
                kind=ReminderKind.PURRING,
                sent_date=TODAY,
                new_due_date=None,
                fee_amount=None,
                include_interest=False,
                interest_rate_override=None,
                today=TODAY,
                strict=True,
            )

        async def _fake_settlement_of(
            _db: AsyncSession, *, company: Company, document: SalesDocument
        ) -> Settlement:
            return partial_wo_settlement

        monkeypatch.setattr(payment_service, "settlement_of", _fake_settlement_of)
        with pytest.raises(InvoiceNotWritableOffError, match="allerede tapsført"):
            await reminder_service.write_off_invoice(
                db, company=co, document_pk=doc.id, written_off_on=TODAY, today=TODAY
            )

    _run_in_db(database_url, _check)


# --- 5. Multi-invoice manual auto-purring pre-seeds 3900/8050 before Journal lock -------


def test_manual_auto_purring_batch_preseeds_reminder_accounts_before_journal_lock(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a multi-invoice manual purring batch where invoice 1 posts only a fee (3900)
    and invoice 2 posts fee + interest (3900 + 8050), both 3900 and 8050 must be
    pre-seeded BEFORE the Phase 1 loop acquires Journal(SALG) FOR UPDATE so
    kontoplan.create_account never locks FinancialYear FOR SHARE while holding Journal.
    """
    cid = signed_in_company(client)["id"]
    inv1 = _issue_overdue_invoice(client, cid, days_overdue=35, buyer_name="Batch Kunde 1 AS")
    inv2 = _issue_overdue_invoice(client, cid, days_overdue=22, buyer_name="Batch Kunde 2 AS")

    # Give inv1 a prior 38 kr reminder fee (sent 20 days after due_date) and pay exact
    # principal (1250 kr) so only the 38 kr fee remains unpaid -> remaining_principal == 0
    # (interest_amount == 0), while inv2 has full unpaid principal and requires 8050 (interest).
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv1['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": (TODAY - timedelta(days=15)).isoformat(),
            "include_interest": False,
        },
    )
    assert r1.status_code == 201, r1.text
    assert Decimal(r1.json()["fee_amount"]) > ZERO
    pay1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv1['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "1250.00", "payment_method": "bank"},
    )
    assert pay1.status_code == 201, pay1.text

    plan_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 29,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert plan_resp.status_code == 200, plan_resp.text

    # inv1 (35d overdue, prior purring 15d ago, principal 0) escalates to inkassovarsel
    # (fee only, 0 interest) and inv2 (22d overdue) escalates to purring (fee + interest).
    async def _prepare_and_run(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        # Remove optional 8050 account so batch must seed it.
        await db.execute(
            delete(Account).where(
                Account.company_id == cid,
                Account.account_number == INTEREST_INCOME_ACCOUNT,
            )
        )
        await db.commit()

        events: list[str] = []
        orig_create_account = kontoplan.create_account
        from myntos.domain.faktura.reminders import service as rem_svc
        from myntos.domain.faktura.service import _sales_journal as orig_sales_journal

        async def _spy_create_account(*args: Any, **kwargs: Any) -> Any:
            number = kwargs.get("number") or (args[2] if len(args) > 2 else "?")
            events.append(f"create_account:{number}")
            return await orig_create_account(*args, **kwargs)

        async def _spy_sales_journal(*args: Any, **kwargs: Any) -> Any:
            events.append("lock_sales_journal")
            return await orig_sales_journal(*args, **kwargs)

        monkeypatch.setattr(kontoplan, "create_account", _spy_create_account)
        monkeypatch.setattr(rem_svc, "_sales_journal", _spy_sales_journal)

        storage = LocalDocumentStorage(tmp_path / "storage")
        result = await mass_service.run_due_auto_purring(
            db,
            storage,
            company=co,
            document_ids=[inv1["id"], inv2["id"]],
            send_emails=False,
            today=TODAY,
            manual=True,
        )
        assert len(result.created) == 2
        by_doc = {r.document_id: r for r in result.created}
        assert by_doc[inv1["id"]].interest_amount == ZERO
        assert by_doc[inv1["id"]].fee_amount > ZERO
        assert by_doc[inv2["id"]].interest_amount > ZERO
        assert by_doc[inv2["id"]].fee_amount > ZERO

        # 8050 MUST have been seeded strictly BEFORE the first Journal(SALG) lock!
        assert f"create_account:{INTEREST_INCOME_ACCOUNT}" in events
        assert "lock_sales_journal" in events
        first_journal_idx = events.index("lock_sales_journal")
        for idx, ev in enumerate(events):
            if ev.startswith("create_account:"):
                assert idx < first_journal_idx, (
                    f"{ev} ran AFTER lock_sales_journal in batch: {events}"
                )

    _run_in_db(database_url, _prepare_and_run)
