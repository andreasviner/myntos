"""Pass-4 audit regression tests for be-faktura-portal-recurring.

Covers:
- Refusing customer payment reversals (reverse_payment, reverse_all_payments,
  reverse_cashflow_voucher, and endre-dato reallocation chains) when standing
  credit-note refunds would exceed remaining net cash paid
- Preventing FX 1-øre carrying-value exhaustion in register_payment,
  register_credit_note_refund, and transfer_payments_between_invoices
- Committing manual auto-purring reminders before releasing _try_company_sweep_lock
  even when send_emails=False, and cleaning up unused pre-uploaded PDF blobs
- Ignoring reversed reminder vouchers in _recommended_next_kind (auto-purring)
  and build_inkasso_export_bundle (inkassovarsel readiness)
- Lock-free logo prefetch retry in recurring execute_template when automation_mode
  flips concurrently to auto_send on a NOK/non-Peppol template
- Foreign bank account IBAN normalization in recurring build_preview_document and
  accurate SMP-outage warning in preview_recurring for AUTO B2B templates
- Bounding interest_rate_override to 6 decimals (_RATE_EXPONENT) in reminders and
  stripping illegal control characters from public quote decline comments
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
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
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import InvalidReminderError, NotPayableError
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring
from myntos.domain.faktura.models import (
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunTrigger,
    ReminderKind,
)
from myntos.domain.faktura.portal_models import ShareDocumentKind
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger.company_submodels import BankAccountKind, CompanyBankAccount
from myntos.domain.ledger.errors import CannotReverseHereError, InvalidAmountError
from myntos.domain.ledger.models import Company
from myntos.domain.peppol.models import PeppolRegistration
from myntos.domain.tilbud import service as tilbud_service
from myntos.integrations import ademico, peppol_smp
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


# --- 1. Payment reversal credit-note refund guard ---------------------------------------


def test_payment_reversal_blocked_while_credit_note_refund_stands(
    client: TestClient,
) -> None:
    """Reversing a payment on an invoice with a standing credit-note refund fails everywhere."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)

    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert pay.status_code == 201, pay.text
    pay_voucher_id = pay.json()["payments"][0]["voucher_id"]

    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={},
    )
    assert cn.status_code == 201, cn.text
    cn_id = cn.json()["id"]

    refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_id}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert refund.status_code == 201, refund.text
    refund_voucher_id = refund.json()["refunds"][0]["voucher_id"]

    # 1) Single payment reversal endpoint -> 409 not_payable
    rev_single = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/{pay_voucher_id}/reverser",
    )
    assert rev_single.status_code == 409, rev_single.text
    assert rev_single.json()["code"] == "not_payable"

    # 2) Reverse-all payments endpoint -> 409 not_payable
    rev_all = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/reverser",
    )
    assert rev_all.status_code == 409, rev_all.text
    assert rev_all.json()["code"] == "not_payable"

    # 3) Cashflow register reversal endpoint -> 409 cannot_reverse_here
    rev_cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{pay_voucher_id}/reversal",
    )
    assert rev_cf.status_code == 409, rev_cf.text
    assert rev_cf.json()["code"] == "cannot_reverse_here"

    # Once the refund itself is reversed, reversing the original payment succeeds cleanly.
    undo_refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{refund_voucher_id}/reversal",
    )
    assert undo_refund.status_code == 201, undo_refund.text

    rev_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/{pay_voucher_id}/reverser",
    )
    assert rev_after.status_code == 201, rev_after.text


def test_partial_payment_reversal_respects_remaining_refund_headroom(
    client: TestClient,
) -> None:
    """With two partial payments and a partial refund, only safe reversals are allowed."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)

    p1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "600.00"},
    )
    assert p1.status_code == 201, p1.text
    p1_id = p1.json()["payments"][0]["voucher_id"]

    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "400.00"},
    )
    assert p2.status_code == 201, p2.text
    p2_id = next(p["voucher_id"] for p in p2.json()["payments"] if p["voucher_id"] != p1_id)

    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={},
    )
    assert cn.status_code == 201, cn.text
    cn_id = cn.json()["id"]

    refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_id}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "500.00"},
    )
    assert refund.status_code == 201, refund.text

    # Reversing 400 leaves 600 paid >= 500 refunded -> allowed.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/{p2_id}/reverser",
    )
    assert ok.status_code == 201, ok.text

    # Reversing the remaining 600 would leave 0 paid < 500 refunded -> blocked.
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger/{p1_id}/reverser",
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "not_payable"


def test_reallocated_payment_reversal_blocked_when_replacement_refunded(
    client: TestClient,
    database_url: str,
) -> None:
    """Unwinding an endre-dato reallocation chain is blocked if the replacement was refunded."""
    company = signed_in_company(client)
    cid = company["id"]
    inv_a = _create_issued_invoice(client, cid)

    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert pay.status_code == 201, pay.text
    p1_id = pay.json()["payments"][0]["voucher_id"]

    new_date = TODAY - timedelta(days=2)
    redate = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/endre-dato",
        json={"issue_date": new_date.isoformat()},
    )
    assert redate.status_code == 201, redate.text
    repl_id = redate.json()["replacement"]["id"]

    # Fetch reallocation voucher id on replacement invoice.
    repl_get = client.get(f"/api/v1/companies/{cid}/faktura/{repl_id}")
    assert repl_get.status_code == 200, repl_get.text
    realloc_id = repl_get.json()["payments"][0]["voucher_id"]

    # Credit and refund the replacement invoice.
    cn_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{repl_id}/kreditnota",
        json={},
    )
    assert cn_b.status_code == 201, cn_b.text
    cn_b_id = cn_b.json()["id"]

    ref_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_b_id}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert ref_b.status_code == 201, ref_b.text

    # Reversing via reallocation voucher on B, via P1 on A, or via cashflow all refuse cleanly.
    async def _check_domain_blocks(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        with pytest.raises(NotPayableError):
            await payment_service.reverse_payment(
                db, company=co, document_pk=repl_id, voucher_pk=realloc_id
            )
        with pytest.raises(NotPayableError):
            await payment_service.reverse_all_payments(db, company=co, document_pk=repl_id)
        with pytest.raises(CannotReverseHereError):
            await payment_service.reverse_cashflow_voucher(db, company=co, voucher_pk=p1_id)

    _run_in_db(database_url, _check_domain_blocks)


# --- 2. FX 1-øre carrying-value exhaustion guards ---------------------------------------


def test_fx_1_ore_carrying_value_blocks_partial_settlement_and_allows_full(
    client: TestClient,
    database_url: str,
) -> None:
    """When FX remaining NOK carrying value is 0.01 kr, partial settlement/refund is refused."""
    company = signed_in_company(client)
    cid = company["id"]

    # Create 100.00 EUR invoice at rate 0.0002 -> 0.02 NOK carrying value,
    # then settle 50.00 EUR (0.01 NOK) leaving 50.00 EUR carried at 0.01 NOK!
    fx_inv = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="0.0002",
        exchange_rate_date=TODAY.isoformat(),
        lines=[
            {
                "description": "Tiny FX line",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )
    fx_id = fx_inv["id"]

    # First partial payment of 50.00 EUR consumes 0.01 NOK, leaving 50.00 EUR & 0.01 NOK.
    first_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_id}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "10.00",
            "settled_foreign_amount": "50.00",
        },
    )
    assert first_pay.status_code == 201, first_pay.text

    # Another partial payment (25.00 EUR < 50.00 EUR) would exhaust 1500 to 0.00 NOK -> refused!
    bad_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_id}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "5.00",
            "settled_foreign_amount": "25.00",
        },
    )
    assert bad_partial.status_code == 422, bad_partial.text
    assert "0,01 kr" in bad_partial.text

    # Settling the full remaining 50.00 EUR succeeds cleanly and closes the invoice!
    full_rest = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_id}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "10.00",
            "settled_foreign_amount": "50.00",
        },
    )
    assert full_rest.status_code == 201, full_rest.text
    assert full_rest.json()["payment_state"] == "betalt"

    # Now issue a full credit note (100 EUR / 0.02 NOK), refund 50 EUR (0.01 NOK),
    # verify partial 25 EUR refund is refused, and full remaining 50 EUR refund succeeds.
    cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_id}/kreditnota",
        json={},
    )
    assert cn_resp.status_code == 201, cn_resp.text
    cn_id = cn_resp.json()["id"]

    ref1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_id}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "paid_nok": "10.00",
            "settled_foreign_amount": "50.00",
        },
    )
    assert ref1.status_code == 201, ref1.text

    bad_ref_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_id}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "paid_nok": "5.00",
            "settled_foreign_amount": "25.00",
        },
    )
    assert bad_ref_partial.status_code == 422, bad_ref_partial.text
    assert "0,01 kr" in bad_ref_partial.text

    ref2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn_id}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "paid_nok": "10.00",
            "settled_foreign_amount": "50.00",
        },
    )
    assert ref2.status_code == 201, ref2.text

    # Also verify transfer_payments_between_invoices refuses partial transfer onto 0.01 NOK repl.
    orig_2 = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="0.0002",
        exchange_rate_date=TODAY.isoformat(),
        lines=[
            {
                "description": "Orig partial",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )
    p_orig = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{orig_2['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "10.00",
            "settled_foreign_amount": "50.00",
        },
    )
    assert p_orig.status_code == 201, p_orig.text
    repl_1ore = _create_issued_invoice(
        client,
        cid,
        currency_code="EUR",
        exchange_rate="0.0001",
        exchange_rate_date=TODAY.isoformat(),
        lines=[
            {
                "description": "1-ore repl",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )

    async def _check_transfer(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        orig_doc = await faktura_service.get_document(db, company=co, document_pk=orig_2["id"])
        repl_doc = await faktura_service.get_document(db, company=co, document_pk=repl_1ore["id"])
        orig_settlement = await payment_service.settlement_of(db, company=co, document=orig_doc)
        assert orig_settlement is not None
        with pytest.raises(InvalidAmountError, match="0,01 kr"):
            await payment_service.transfer_payments_between_invoices(
                db,
                company=co,
                original=orig_doc,
                replacement=repl_doc,
                settlement=orig_settlement,
                transfer_date=TODAY,
            )

    _run_in_db(database_url, _check_transfer)


# --- 3. Manual auto-purring commits before releasing sweep lock -------------------------


def test_manual_auto_purring_commits_before_lock_release_even_without_emails(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Manual purring with send_emails=False commits reminders before releasing the sweep lock."""
    company = signed_in_company(client)
    cid = company["id"]
    due = TODAY - timedelta(days=20)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )

    visible_at_lock_exit: list[int] = []
    engine, sessions = _session_factory(database_url)
    orig_lock = _auto_purring_sweeper._try_company_sweep_lock

    @asynccontextmanager
    async def _inspecting_lock(db: AsyncSession, company_id: int) -> Any:
        async with orig_lock(db, company_id) as acquired:
            try:
                yield acquired
            finally:
                # Before releasing the lock, verify a fresh DB connection sees the reminder!
                async with sessions() as probe_db:
                    probe_co = await probe_db.get(Company, company_id)
                    assert probe_co is not None
                    _, recs, _ = await reminder_service.list_reminders_and_eligibility(
                        probe_db, company=probe_co, document_pk=inv["id"], today=TODAY
                    )
                    visible_at_lock_exit.append(len(recs))

    monkeypatch.setattr(auto_purring, "_try_company_sweep_lock", _inspecting_lock)

    async def _run() -> None:
        storage = LocalDocumentStorage(tmp_path / "purring-commit-check")
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None
                res = await mass_service.run_due_auto_purring(
                    db,
                    storage,
                    company=co,
                    document_ids=[inv["id"]],
                    send_emails=False,
                    today=TODAY,
                    manual=True,
                )
                assert len(res.created) == 1
        finally:
            await engine.dispose()

    asyncio.run(_run())
    assert visible_at_lock_exit == [1]


# --- 4. Reversed reminder vouchers in auto-purring and inkasso --------------------------


def test_reversed_purring_and_inkassovarsel_unblock_auto_purring_and_clear_inkasso_ready(
    client: TestClient,
    database_url: str,
) -> None:
    """Reversing an erroneous purring or inkassovarsel voucher must not freeze escalation."""
    company = signed_in_company(client)
    cid = company["id"]
    due = TODAY - timedelta(days=40)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )

    # Create a formal purring yesterday with fee, then reverse its voucher.
    sent_day = TODAY - timedelta(days=2)
    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": sent_day.isoformat(),
            "fee_amount": "38.00",
        },
    )
    assert rem.status_code == 201, rem.text
    voucher_id = rem.json()["voucher_id"]
    assert voucher_id is not None

    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
    )
    assert rev.status_code == 201, rev.text

    # Auto-purring preview today MUST recommend a replacement PURRING (not stall forever).
    prev = client.get(f"/api/v1/companies/{cid}/utsendelse/purreplan/forfalte")
    assert prev.status_code == 200, prev.text
    matching = [item for item in prev.json()["items"] if item["document_id"] == inv["id"]]
    assert len(matching) == 1
    assert matching[0]["recommended_kind"] == "purring"
    assert matching[0]["allowed"] is True

    # Now issue an inkassovarsel with fee dated 15 days ago (deadline passed), then reverse it.
    ink_sent = TODAY - timedelta(days=16)
    inv2 = _create_issued_invoice(
        client,
        cid,
        issue_date=(TODAY - timedelta(days=50)).isoformat(),
        delivery_date=(TODAY - timedelta(days=50)).isoformat(),
        due_date=(TODAY - timedelta(days=36)).isoformat(),
    )
    rem_ink = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv2['id']}/purringer",
        json={
            "kind": "inkassovarsel",
            "sent_date": ink_sent.isoformat(),
            "fee_amount": "38.00",
        },
    )
    assert rem_ink.status_code == 201, rem_ink.text
    ink_voucher_id = rem_ink.json()["voucher_id"]
    assert ink_voucher_id is not None
    rev_ink = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{ink_voucher_id}/reversal",
    )
    assert rev_ink.status_code == 201, rev_ink.text

    # Inkasso export must NOT treat a reversed inkassovarsel as valid/ready for inkasso.
    async def _check_inkasso(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        bundle = await mass_service.build_inkasso_export_bundle(
            db, company=co, document_ids=[inv2["id"]], today=TODAY
        )
        assert len(bundle.cases) == 1
        assert bundle.cases[0].has_inkassovarsel is False
        assert bundle.cases[0].ready_for_inkasso is False

    _run_in_db(database_url, _check_inkasso)


# --- 5. Recurring runner lock-free logo retry on concurrent flip to auto_send -----------


def test_recurring_execute_template_retries_lock_free_logo_on_concurrent_flip_to_auto_send(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent flip to auto_send on NOK/non-Peppol template still loads logo lock-free."""
    company = signed_in_company(client)
    cid = company["id"]
    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@firma.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert setup.status_code == 200, setup.text

    party_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Privat Kunde",
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "email": "privat@example.no",
        },
    )
    assert party_resp.status_code == 201, party_resp.text
    party_id = party_resp.json()["id"]

    storage = LocalDocumentStorage(tmp_path / "logo-retry")
    logo_loads_while_locked: list[bool] = []
    engine, sessions = _session_factory(database_url)

    async def _run() -> None:
        try:
            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None
                co.logo_storage_key = "fake/logo.jpg"
                tpl = await recurring_service.create_recurring(
                    db,
                    company=co,
                    party_id=party_id,
                    title="Månedsabo",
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
                    automation_mode=RecurringAutomationMode.MANUELL,
                    delivery_channel=RecurringDeliveryChannel.INGEN,
                )
                tpl_id = tpl.id
                await db.commit()

            # Intercept execute_template between pre_row (reads MANUELL) and FOR UPDATE:
            # flip the row to AUTO_SEND on the first FOR UPDATE select!
            async with sessions() as db:
                co = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert co is not None
                orig_scalar = db.scalar
                flipped = False

                async def _flip_before_lock(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal flipped
                    if not flipped and getattr(stmt, "_for_update_arg", None) is not None:
                        flipped = True
                        async with sessions() as other_db:
                            other_tpl = await other_db.get(RecurringInvoice, tpl_id)
                            assert other_tpl is not None
                            other_tpl.automation_mode = RecurringAutomationMode.AUTO_SEND.value
                            await other_db.commit()
                    return await orig_scalar(stmt, *args, **kwargs)

                async def _spy_load_logo(
                    _storage: Any, *, company: Company
                ) -> logo_service.LogoImage | None:
                    logo_loads_while_locked.append(has_active_tx_locks(db))
                    return None

                monkeypatch.setattr(db, "scalar", _flip_before_lock)
                monkeypatch.setattr(logo_service, "load_logo", _spy_load_logo)

                res = await recurring_service.execute_template(
                    db,
                    storage,
                    company=co,
                    recurring_id=tpl_id,
                    trigger=RecurringRunTrigger.MANUELL,
                    commit_before_delivery=True,
                )
                assert res.document.is_issued
        finally:
            await engine.dispose()

    asyncio.run(_run())
    assert logo_loads_while_locked == [False]


# --- 6. Recurring preview foreign bank IBAN & AUTO SMP-outage warning -------------------


def test_recurring_preview_uses_foreign_bank_iban_and_warns_on_auto_smp_outage(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preview uses IBAN for foreign bank accounts and warns on AUTO SMP outage."""
    company = signed_in_company(client)
    cid = company["id"]

    party_b2b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "B2B Kunde AS",
            "orgnr": "987654325",
            "email": "kunde@b2b.no",
        },
    )
    assert party_b2b.status_code == 201, party_b2b.text
    party_id = party_b2b.json()["id"]

    async def _run(db: AsyncSession) -> None:
        co = await db.scalar(
            select(Company).options(selectinload(Company.bank_accounts)).where(Company.id == cid)
        )
        assert co is not None
        co.email = "faktura@selskap.no"
        foreign_bank = CompanyBankAccount(
            company_id=co.id,
            label="EUR tysk konto",
            account="INTERNAL-EUR-ACCOUNT-LABEL-LONG",
            iban="DE89370400440532013000",
            bic="COBADEFFXXX",
            account_kind=BankAccountKind.UTENLANDSK_BANK.value,
            is_primary=False,
        )
        db.add(foreign_bank)
        db.add(
            PeppolRegistration(
                company_id=co.id,
                remote_company_id="le-pass4-1",
                orgnr=co.orgnr or "912345674",
                verified_at=utc_now(),
            )
        )
        await db.flush()
        await db.refresh(co, attribute_names=["bank_accounts"])

        spec = recurring_preview.RecurringPreviewSpec(
            party_id=party_id,
            title="EUR-abonnement",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            lines=(
                LineInput(
                    description="Tjeneste {periode}",
                    quantity=Decimal("1"),
                    unit_price=Decimal("100.00"),
                    tax_code="0",
                ),
            ),
            currency_code="EUR",
            bank_account_id=foreign_bank.id,
            buyer_is_business=True,
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.AUTO.value,
            recipient_email="kunde@b2b.no",
        )

        # Simulate Peppol configured + EEA mail configured + SMP lookup failure.
        monkeypatch.setattr(ademico, "is_configured", lambda: True)
        monkeypatch.setattr(doc_mail, "eea_doc_mail_provider", lambda _s=None: "smtp")

        async def _fail_smp(*_args: Any, **_kwargs: Any) -> bool:
            raise peppol_smp.SmpLookupError("simulated SMP timeout")

        monkeypatch.setattr(peppol_smp, "can_receive", _fail_smp)

        preview = await recurring_service.preview_recurring(
            db, company=co, spec=spec, check_peppol_smp=True
        )
        # Foreign bank account must show routable IBAN, never the internal label.
        assert preview.document.seller_bank_account == "DE89370400440532013000"
        assert "INTERNAL-EUR-ACCOUNT-LABEL-LONG" not in (preview.delivery.email_text_body or "")
        # AUTO B2B with SMP failure must NOT falsely predict silent email fallback.
        assert preview.delivery.will_send_ehf is True
        assert preview.delivery.will_send_email is False
        assert any("Peppol" in w for w in preview.delivery.warnings)

    _run_in_db(database_url, _run)


# --- 7. Reminder interest_rate_override precision & portal comment control chars --------


def test_reminder_interest_rate_override_rejects_excess_decimals_and_portal_strips_controls(
    client: TestClient,
    database_url: str,
) -> None:
    """interest_rate_override enforces <= 6 decimals; portal decline strips control chars."""
    company = signed_in_company(client)
    cid = company["id"]
    due = TODAY - timedelta(days=20)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )

    for bad_rate in ("0.1234567", "1e-1000"):
        prev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer/forhandsvis",
            json={
                "kind": "purring",
                "include_interest": True,
                "interest_rate_override": bad_rate,
            },
        )
        assert prev.status_code == 422, prev.text
        assert prev.json()["code"] == "invalid_reminder"

    # Valid 6-decimal rate still works.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer/forhandsvis",
        json={
            "kind": "purring",
            "include_interest": True,
            "interest_rate_override": "0.123456",
        },
    )
    assert ok.status_code == 200, ok.text

    # Public quote decline comment strips C0 control chars while keeping newlines.
    quote_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Tilbud Kunde AS"},
    )
    assert quote_party.status_code == 201, quote_party.text
    quote_party_id = quote_party.json()["id"]

    async def _check_portal_comment(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        quote = await tilbud_service.create_quote(
            db,
            company=co,
            party_id=quote_party_id,
            lines=[
                tilbud_service.QuoteLineInput(
                    description="Rådgivning",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                )
            ],
        )
        _, raw_token, _ = await portal_service.create_share_link(
            db,
            company=co,
            document_kind=ShareDocumentKind.TILBUD,
            quote_id=quote.id,
        )
        view = await portal_service.respond_to_public_quote(
            db,
            raw_token,
            action="avsla",
            signer_name="Kari Nordmann",
            comment="For\x07 dyrt\x0b\nNeste\x1f år",
        )
        assert view.declined_reason == "For dyrt\nNeste år"
        with pytest.raises(InvalidReminderError, match="6 desimaler"):
            await reminder_service.preview_reminder(
                db,
                company=co,
                document_pk=inv["id"],
                kind=ReminderKind.PURRING,
                include_interest=True,
                interest_rate_override=Decimal("0.1234567"),
                today=TODAY,
            )

    _run_in_db(database_url, _check_portal_comment)
