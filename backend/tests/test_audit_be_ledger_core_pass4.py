"""Regression tests for be-ledger-core deep audit (pass 4).

Covers:
1. Canonical ascending ``FinancialYear`` lock order across ``recording.py`` and
   ``settlements.py``: on-demand seeded account creation runs strictly BEFORE
   ``ensure_financial_year(..., on=occurred_on)`` so ``create_account`` never
   acquires earlier years' ``FOR SHARE`` locks after holding a later year's lock.
2. Period-lock and closed-financial-year enforcement on ``original.transaction_date``
   during reversals in ``recording.reverse_cash_flow`` and ``manuelt_bilag``
   (``_why_not_reversible``, ``reverse_voucher``, ``post_voucher`` with
   ``corrects_pk``), plus honoring explicit ``reversal_date_override`` on
   ``reversal.transaction_date`` even when it equals ``original.gl_posting_date``.
3. Cumulative unallocated sub-ledger (1500/2400) balance enforcement across
   multiple lines inside a single ``record_composite`` voucher.
4. ``bilag.service.remove_attachment`` row locking (``for_update=True``) to
   serialize concurrent § 13 removal requests.
5. ``dokumentarkiv`` upload/update/delete hardening: releasing DB before reading
   multipart upload bytes, stripping whitespace-only ``filename`` form fields,
   post-I/O link re-verification (404 + orphan blob cleanup instead of raw FK
   500), cancellation-safe commit guarding, ``FOR UPDATE`` row locking on
   update/delete, and uninterruptible post-commit blob discard.
6. Retry loop for concurrent auto-generated synthetic orgnr collisions during
   ``companies.create_company(..., is_test=True, orgnr=None)``.
7. Outbound ``bilag.bokfort`` webhook parity on ``PUT /manuelt-bilag/{voucher_id}``
   and explicit ``Permission.MEMBER_READ`` gating on ``/hendelseslogg``.
8. Closed-company (``Company.closed_at.is_(None)``) enforcement inside direct
   service mutators: ``bank_accounts._lock_company_bank_accounts``,
   ``first_year_change.change_first_financial_year``,
   ``company_register.refresh_company_from_register``, and
   ``company_register.store_register_snapshot``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import AttachmentAlreadyRemovedError
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import kontoplan, period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    CASH_JOURNAL_ID,
    CREDIT_CARD_ACCOUNT,
    MANUAL_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    ClosedFinancialYearError,
    CompanyNotFoundError,
    DuplicateCompanyError,
    InvalidAccountNumberError,
    PartyNotFoundError,
    PeriodLockedError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import (
    CompositePart,
    PaymentMethod,
    companies,
    recording,
    settlements,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.manuelt_bilag import service as manual_service
from myntos.domain.manuelt_bilag.views import LineInput, VoucherInput
from myntos.domain.webhooks import service as webhook_service
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write

ORGNR = "910000004"
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<< /Title (Pass4) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture
async def session_factory(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_org_user(db: AsyncSession, slug: str) -> tuple[Organization, User]:
    org = Organization(slug=slug, name=f"Org {slug}")
    db.add(org)
    await db.flush()
    user = User(email=f"{slug}@example.no", full_name=f"User {slug}", password_hash="x")
    db.add(user)
    await db.flush()
    return org, user


async def _seed_company(
    db: AsyncSession,
    *,
    slug: str,
    orgnr: str = ORGNR,
    first_year: int = 2025,
    vat_registered: bool = False,
) -> tuple[Organization, User, Company]:
    org, user = await _seed_org_user(db, slug)
    company = await ledger_service.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=orgnr,
        name=f"Selskap {slug} AS",
        first_financial_year=first_year,
        vat_registered=vat_registered,
    )
    return org, user, company


def _setup_company_http(
    client: TestClient,
    *,
    email: str = "pass4@example.no",
    orgnr: str = ORGNR,
    first_financial_year: int = 2026,
) -> int:
    session = register(client, email)
    org_id = session["memberships"][0]["organization_id"]
    made = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Pass4 Test AS",
            "first_financial_year": first_financial_year,
        },
    )
    assert made.status_code == 201, made.text
    return int(made.json()["id"])


# --- 1. Canonical ascending FinancialYear lock order -------------------------


async def test_recording_and_settlements_seed_accounts_before_locking_financial_year(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On-demand account seeding must run before ensure_financial_year locks a later year."""
    from myntos.domain.ledger.service.financial_years import ensure_financial_year as real_ensure_fy

    events: list[str] = []
    real_seed = kontoplan.ensure_seeded_account

    async def tracked_seed(db: AsyncSession, *, company: Company, number: str) -> Account:
        events.append(f"seed:{number}")
        return await real_seed(db, company=company, number=number)

    async def tracked_fy(
        db: AsyncSession, company: Company, year: int, *, on: date | None = None
    ) -> FinancialYear:
        events.append(f"fy:{year}")
        return await real_ensure_fy(db, company, year, on=on)

    monkeypatch.setattr(kontoplan, "ensure_seeded_account", tracked_seed)
    monkeypatch.setattr(recording, "ensure_financial_year", tracked_fy)
    monkeypatch.setattr(settlements, "ensure_financial_year", tracked_fy)

    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="lock-order", first_year=2025)
        # Drop 2385 so kredittkort payment must seed it on demand while opening 2027.
        acc_2385 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == CREDIT_CARD_ACCOUNT,
            )
        )
        if acc_2385 is not None:
            await db.delete(acc_2385)
            await db.flush()

        # 1a) record_cash_flow with KREDITTKORT in brand-new year 2027
        events.clear()
        await recording.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2027, 2, 10),
            gross_amount=Decimal("200.00"),
            description="Kortkjøp",
            payment_method=PaymentMethod.KREDITTKORT,
            created_by_user_id=user.id,
        )
        assert events.index(f"seed:{CREDIT_CARD_ACCOUNT}") < events.index("fy:2027")
        # Newly seeded account must also receive a 2027 grouping when 2027 opens!
        seeded_2385 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == CREDIT_CARD_ACCOUNT,
            )
        )
        assert seeded_2385 is not None
        grp_2027 = await db.scalar(
            select(AccountGrouping).where(
                AccountGrouping.account_id == seeded_2385.id,
                AccountGrouping.financial_year == 2027,
            )
        )
        assert grp_2027 is not None

        # 1b) record_composite with on-demand account (7350)
        events.clear()
        await recording.record_composite(
            db,
            company=company,
            occurred_on=date(2026, 3, 1),
            description="Sammensatt",
            parts=[
                CompositePart(
                    type_code="varekjop",
                    account_number="7350",
                    gross_amount=Decimal("300.00"),
                ),
                CompositePart(type_code="varekjop", gross_amount=Decimal("100.00")),
            ],
            created_by_user_id=user.id,
        )
        assert any(e.startswith("seed:") for e in events)
        assert max(i for i, e in enumerate(events) if e.startswith("seed:")) < events.index(
            "fy:2026"
        )

        # 1c) record_invoice_payment with overpayment (seeds 2900 before fy:2026)
        acc_1500 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == RECEIVABLES_ACCOUNT
            )
        )
        acc_2400 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == PAYABLES_ACCOUNT
            )
        )
        assert acc_1500 is not None and acc_2400 is not None
        customer = Party(
            company_id=company.id,
            party_type=PartyType.KUNDE,
            party_id="K1",
            name="Kunde AS",
            balance_account_id=acc_1500.id,
        )
        supplier = Party(
            company_id=company.id,
            party_type=PartyType.LEVERANDOR,
            party_id="L1",
            name="Lev AS",
            balance_account_id=acc_2400.id,
        )
        db.add_all([customer, supplier])
        await db.flush()
        sales_doc = SalesDocument(
            company_id=company.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2026-0001",
            issued_at=utc_now(),
            party_id=customer.id,
            seller_name=company.name,
            seller_orgnr=company.orgnr,
            buyer_name=customer.name,
            issue_date=date(2026, 3, 1),
            due_date=date(2026, 3, 15),
        )
        credit_note = SalesDocument(
            company_id=company.id,
            document_type=DocumentType.KREDITNOTA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2026-0002",
            issued_at=utc_now(),
            party_id=customer.id,
            seller_name=company.name,
            seller_orgnr=company.orgnr,
            buyer_name=customer.name,
            issue_date=date(2026, 3, 2),
            due_date=date(2026, 3, 16),
        )
        purchase_tx = await recording.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 3, 1),
            gross_amount=Decimal("500.00"),
            description="Leverandørfaktura bilag",
            created_by_user_id=user.id,
        )
        sup_inv = SupplierInvoice(
            company_id=company.id,
            party_id=supplier.id,
            invoice_number="LF-1",
            invoice_date=date(2026, 3, 1),
            due_date=date(2026, 3, 15),
            gross_amount=Decimal("500.00"),
            nok_net_total=Decimal("500.00"),
            nok_vat_total=Decimal("0.00"),
            nok_gross_total=Decimal("500.00"),
            description="Innkjøp",
            transaction_pk=purchase_tx.id,
        )
        db.add_all([sales_doc, credit_note, sup_inv])
        await db.flush()

        events.clear()
        await settlements.record_invoice_payment(
            db,
            company=company,
            document_pk=sales_doc.id,
            party_pk=customer.id,
            occurred_on=date(2026, 3, 5),
            amount=Decimal("120.00"),
            settled_receivable_nok=Decimal("100.00"),
            overpayment_nok=Decimal("20.00"),
            description="Overbetaling",
            created_by_user_id=user.id,
        )
        assert events.index("seed:2900") < events.index("fy:2026")

        # 1d) record_credit_note_refund with FX gain (seeds 8060 before fy:2026)
        events.clear()
        await settlements.record_credit_note_refund(
            db,
            company=company,
            credit_note_pk=credit_note.id,
            party_pk=customer.id,
            occurred_on=date(2026, 3, 6),
            paid_nok=Decimal("95.00"),
            settled_credit_nok=Decimal("100.00"),
            fx_gain_loss_nok=Decimal("5.00"),
            description="Refusjon",
            created_by_user_id=user.id,
        )
        assert events.index("seed:8060") < events.index("fy:2026")

        # 1e) record_supplier_invoice_payment with FX loss (seeds 8160 before fy:2026)
        events.clear()
        await settlements.record_supplier_invoice_payment(
            db,
            company=company,
            supplier_invoice_pk=sup_inv.id,
            party_pk=supplier.id,
            occurred_on=date(2026, 3, 7),
            amount=Decimal("510.00"),
            settled_payable_nok=Decimal("500.00"),
            fx_gain_loss_nok=Decimal("-10.00"),
            description="Levbetaling",
            created_by_user_id=user.id,
        )
        assert events.index("seed:8160") < events.index("fy:2026")

        # 1f) record_liability_payout (seeds 2930 before fy:2026)
        events.clear()
        await settlements.record_liability_payout(
            db,
            company=company,
            debit_account_number="2930",
            occurred_on=date(2026, 3, 8),
            amount=Decimal("1000.00"),
            description="Lønn",
            created_by_user_id=user.id,
        )
        assert events.index("seed:2930") < events.index("fy:2026")


# --- 2. Period-lock & closed-year guard on original.transaction_date ---------


async def test_reverse_cash_flow_guards_split_transaction_date_and_honors_override(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Reversing a voucher whose transaction_date lies in a locked/closed period must fail."""
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="split-tx-cf", first_year=2025)
        await ledger_service.ensure_financial_year(db, company, 2026)
        accounts = {
            a.account_number: a
            for a in await db.scalars(select(Account).where(Account.company_id == company.id))
        }
        journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert journal is not None

        # Voucher 1: transaction_date in Jan 2026 (will be locked), gl_posting_date in Feb 2026.
        tx_locked_month = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=2,
            transaction_date=date(2026, 1, 31),
            gl_posting_date=date(2026, 2, 5),
            description="Split-måned bilag",
            voucher_type="varekjop",
            created_by_user_id=user.id,
        )
        tx_locked_month.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["4000"],
                description="Varekjøp",
                debit=Decimal("100.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["1920"],
                description="Bank",
                debit=Decimal("0.00"),
                credit=Decimal("100.00"),
            ),
        ]
        posting.post(tx_locked_month)
        db.add(tx_locked_month)

        # Voucher 2: transaction_date in 2025 (will be closed), gl_posting_date in 2026 (open).
        tx_closed_year = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0002",
            financial_year=2026,
            period=1,
            transaction_date=date(2025, 12, 31),
            gl_posting_date=date(2026, 2, 6),
            description="Split-år bilag",
            voucher_type="varekjop",
            created_by_user_id=user.id,
        )
        tx_closed_year.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["4000"],
                description="Varekjøp",
                debit=Decimal("200.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["1920"],
                description="Bank",
                debit=Decimal("0.00"),
                credit=Decimal("200.00"),
            ),
        ]
        posting.post(tx_closed_year)
        db.add(tx_closed_year)
        await db.flush()

        # Lock January 2026 and close 2025.
        await period_locks.lock_month(db, company=company, year=2026, month=1, user_id=user.id)
        fy_2025 = await db.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company.id, FinancialYear.year == 2025
            )
        )
        assert fy_2025 is not None
        fy_2025.closed_at = utc_now()
        await db.flush()

        # Standard reversal inherits transaction_date=2026-01-31 -> PeriodLockedError.
        with pytest.raises(PeriodLockedError):
            await recording.reverse_cash_flow(
                db, company=company, voucher_pk=tx_locked_month.id, created_by_user_id=user.id
            )

        # Standard reversal inherits transaction_date=2025-12-31 -> ClosedFinancialYearError.
        with pytest.raises(ClosedFinancialYearError):
            await recording.reverse_cash_flow(
                db, company=company, voucher_pk=tx_closed_year.id, created_by_user_id=user.id
            )

        # Explicit reversal_date_override equal to original.gl_posting_date (2026-02-05) MUST
        # also set reversal.transaction_date = 2026-02-05 and succeed cleanly.
        rev = await recording.reverse_cash_flow(
            db,
            company=company,
            voucher_pk=tx_locked_month.id,
            created_by_user_id=user.id,
            reversal_date_override=date(2026, 2, 5),
        )
        assert rev.gl_posting_date == date(2026, 2, 5)
        assert rev.transaction_date == date(2026, 2, 5)


async def test_manual_voucher_reversal_and_correction_guard_split_transaction_date(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Manual voucher review, reversal, and correction must check original.transaction_date too."""
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="split-tx-man", first_year=2025)
        await ledger_service.ensure_financial_year(db, company, 2026)
        accounts = {
            a.account_number: a
            for a in await db.scalars(select(Account).where(Account.company_id == company.id))
        }
        manual_journal = Journal(
            company_id=company.id,
            journal_id=MANUAL_JOURNAL_ID,
            description="Manuelt bilag",
            journal_type="diverse",
        )
        db.add(manual_journal)
        await db.flush()

        tx_locked = Transaction(
            journal_id=manual_journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=2,
            transaction_date=date(2026, 1, 31),
            gl_posting_date=date(2026, 2, 10),
            description="Split-måned manuelt",
            voucher_type="manuelt",
            created_by_user_id=user.id,
        )
        tx_locked.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["6800"],
                description="Kontor",
                debit=Decimal("500.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["1920"],
                description="Bank",
                debit=Decimal("0.00"),
                credit=Decimal("500.00"),
            ),
        ]
        posting.post(tx_locked)

        tx_closed = Transaction(
            journal_id=manual_journal.id,
            transaction_id="2026-0002",
            financial_year=2026,
            period=2,
            transaction_date=date(2025, 12, 31),
            gl_posting_date=date(2026, 2, 11),
            description="Split-år manuelt",
            voucher_type="manuelt",
            created_by_user_id=user.id,
        )
        tx_closed.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["6800"],
                description="Kontor",
                debit=Decimal("600.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["1920"],
                description="Bank",
                debit=Decimal("0.00"),
                credit=Decimal("600.00"),
            ),
        ]
        posting.post(tx_closed)
        db.add_all([tx_locked, tx_closed])
        await db.flush()

        await period_locks.lock_month(db, company=company, year=2026, month=1, user_id=user.id)
        fy_2025 = await db.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company.id, FinancialYear.year == 2025
            )
        )
        assert fy_2025 is not None
        fy_2025.closed_at = utc_now()
        await db.flush()

        replacement = VoucherInput(
            occurred_on=date(2026, 2, 15),
            description="Rettet bilag",
            explanation="Rettelse av split-dato manuelt bilag for testing av periodelås.",
            lines=[
                LineInput(account_number="6800", debit=Decimal("500.00")),
                LineInput(account_number="1920", credit=Decimal("500.00")),
            ],
        )

        reviewed = await manual_service.review(
            db,
            company=company,
            entry=replacement,
            today=date(2026, 2, 20),
            corrects_pk=tx_locked.id,
        )
        assert any(f.code == "periode_laast" for f in reviewed.findings)

        with pytest.raises(PeriodLockedError):
            await manual_service.post_voucher(
                db,
                company=company,
                entry=replacement,
                today=date(2026, 2, 20),
                created_by_user_id=user.id,
                corrects_pk=tx_locked.id,
            )

        with pytest.raises(PeriodLockedError):
            await manual_service.reverse_voucher(
                db,
                company=company,
                voucher_pk=tx_locked.id,
                explanation="Reversering skal nektes fordi transaksjonsdato er låst.",
                created_by_user_id=user.id,
            )

        with pytest.raises(ClosedFinancialYearError):
            await manual_service.reverse_voucher(
                db,
                company=company,
                voucher_pk=tx_closed.id,
                explanation="Reversering skal nektes fordi transaksjonsåret er avsluttet.",
                created_by_user_id=user.id,
            )


# --- 3. Composite voucher cumulative unallocated 1500/2400 guard -------------


async def test_composite_tracks_cumulative_unallocated_subledger_consumption(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Multiple unallocated 1500/2400 lines in one composite voucher cannot exceed open IB."""
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="comp-unalloc", first_year=2026)
        accounts = {
            a.account_number: a
            for a in await db.scalars(select(Account).where(Account.company_id == company.id))
        }
        ib_journal = Journal(
            company_id=company.id,
            journal_id="IB",
            description="Inngående balanse",
            journal_type="ib",
        )
        db.add(ib_journal)
        await db.flush()

        # Seed unallocated 1000 kr on 1500 (Dr) and 1000 kr on 2400 (Cr).
        ib_tx = Transaction(
            journal_id=ib_journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=1,
            transaction_date=date(2026, 1, 1),
            gl_posting_date=date(2026, 1, 1),
            description="IB",
            voucher_type="inngaende_balanse",
            created_by_user_id=user.id,
        )
        ib_tx.lines = [
            TransactionLine(
                record_id="1",
                account=accounts[RECEIVABLES_ACCOUNT],
                party_id=None,
                description="Ufordelt 1500",
                debit=Decimal("1000.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts[PAYABLES_ACCOUNT],
                party_id=None,
                description="Ufordelt 2400",
                debit=Decimal("0.00"),
                credit=Decimal("1000.00"),
            ),
        ]
        posting.post(ib_tx)
        db.add(ib_tx)
        await db.flush()

        # Two 600 kr lines on unallocated 1500 total 1200 kr > 1000 kr -> refused.
        with pytest.raises(InvalidAccountNumberError, match="1500"):
            await recording.record_composite(
                db,
                company=company,
                occurred_on=date(2026, 2, 1),
                description="Dobbel ufordelt 1500",
                parts=[
                    CompositePart(
                        type_code="kundefordring_oppgjor", gross_amount=Decimal("600.00")
                    ),
                    CompositePart(
                        type_code="kundefordring_oppgjor", gross_amount=Decimal("600.00")
                    ),
                ],
                created_by_user_id=user.id,
            )

        # Two 600 kr lines on unallocated 2400 total 1200 kr > 1000 kr -> refused.
        with pytest.raises(InvalidAccountNumberError, match="2400"):
            await recording.record_composite(
                db,
                company=company,
                occurred_on=date(2026, 2, 1),
                description="Dobbel ufordelt 2400",
                parts=[
                    CompositePart(
                        type_code="leverandorgjeld_oppgjor", gross_amount=Decimal("600.00")
                    ),
                    CompositePart(
                        type_code="leverandorgjeld_oppgjor", gross_amount=Decimal("600.00")
                    ),
                ],
                created_by_user_id=user.id,
            )

        # Two 400 kr lines on unallocated 1500 total 800 kr <= 1000 kr -> allowed!
        ok_tx = await recording.record_composite(
            db,
            company=company,
            occurred_on=date(2026, 2, 2),
            description="Gyldig ufordelt 1500",
            parts=[
                CompositePart(type_code="kundefordring_oppgjor", gross_amount=Decimal("400.00")),
                CompositePart(type_code="kundefordring_oppgjor", gross_amount=Decimal("400.00")),
            ],
            created_by_user_id=user.id,
        )
        assert ok_tx.is_posted


# --- 4. bilag.service.remove_attachment FOR UPDATE lock ----------------------


async def test_remove_attachment_locks_row_for_update(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """remove_attachment must request for_update=True and never overwrite an existing removal."""
    storage = LocalDocumentStorage(tmp_path / "bilag")
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="att-lock", first_year=2026)
        tx = await recording.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 2, 1),
            gross_amount=Decimal("100.00"),
            description="Kjøp",
            created_by_user_id=user.id,
        )
        att = await bilag_service.attach_document(
            db,
            storage,
            company=company,
            transaction=tx,
            content=PDF_BYTES,
            filename="kvittering.pdf",
            uploaded_by_user_id=user.id,
        )

        seen_for_update: list[bool] = []
        real_get = bilag_service.get_attachment

        async def spy_get(
            session: AsyncSession,
            *,
            company: Company,
            attachment_id: int,
            for_update: bool = False,
        ) -> Any:
            seen_for_update.append(for_update)
            return await real_get(
                session, company=company, attachment_id=attachment_id, for_update=for_update
            )

        monkeypatch.setattr(bilag_service, "get_attachment", spy_get)
        removed = await bilag_service.remove_attachment(
            db,
            company=company,
            attachment_id=att.id,
            removed_by_user_id=user.id,
            reason="Feil fil",
        )
        assert seen_for_update == [True]
        assert removed.removed_reason == "Feil fil"

        with pytest.raises(AttachmentAlreadyRemovedError):
            await bilag_service.remove_attachment(
                db,
                company=company,
                attachment_id=att.id,
                removed_by_user_id=user.id,
                reason="Forsøk på overskriving",
            )
        assert removed.removed_reason == "Feil fil"


# --- 5. dokumentarkiv hardening ----------------------------------------------


async def test_dokumentarkiv_upload_rechecks_links_after_io_and_cleans_orphan(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    """Deleting a linked party during storage.save returns 404 and deletes the orphan blob."""
    storage = LocalDocumentStorage(tmp_path / "dok")
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="dok-toctou", first_year=2026)
        acc_1500 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == RECEIVABLES_ACCOUNT
            )
        )
        assert acc_1500 is not None
        party = Party(
            company_id=company.id,
            party_type=PartyType.KUNDE,
            party_id="K-DEL",
            name="Slettet Kunde AS",
            balance_account_id=acc_1500.id,
        )
        db.add(party)
        await db.commit()
        party_id = party.id

        real_save = storage.save

        async def delete_party_during_save(
            *, content: bytes, filename: str, content_type: str
        ) -> str:
            key = await real_save(content=content, filename=filename, content_type=content_type)
            async with session_factory() as other_db:
                victim = await other_db.scalar(select(Party).where(Party.id == party_id))
                if victim is not None:
                    await other_db.delete(victim)
                    await other_db.commit()
            return key

        storage.save = delete_party_during_save  # type: ignore[method-assign]
        with pytest.raises(PartyNotFoundError):
            await dokumentarkiv_service.upload_document(
                db,
                storage,
                company=company,
                content=PDF_BYTES,
                filename="avtale.pdf",
                title="Avtale",
                party_id=party_id,
                loan_id=None,
                contract_id=None,
                uploaded_by_user_id=user.id,
            )

    stored_files = [p for p in (tmp_path / "dok").rglob("*") if p.is_file()]
    assert stored_files == []


async def test_dokumentarkiv_update_and_delete_lock_for_update(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalDocumentStorage(tmp_path / "dok-lock")
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="dok-lock", first_year=2026)
        doc = await dokumentarkiv_service.upload_document(
            db,
            storage,
            company=company,
            content=PDF_BYTES,
            filename="avtale.pdf",
            title="Opprinnelig",
            party_id=None,
            loan_id=None,
            contract_id=None,
            uploaded_by_user_id=user.id,
        )
        await db.flush()

        seen_locks: list[bool] = []
        real_get = dokumentarkiv_service.get_document

        async def spy_get(
            session: AsyncSession, *, company: Company, document_id: int, for_update: bool = False
        ) -> Any:
            seen_locks.append(for_update)
            return await real_get(
                session, company=company, document_id=document_id, for_update=for_update
            )

        monkeypatch.setattr(dokumentarkiv_service, "get_document", spy_get)
        await dokumentarkiv_service.update_document(
            db, company=company, document_id=doc.id, title="Oppdatert"
        )
        await dokumentarkiv_service.delete_document(db, company=company, document_id=doc.id)
        assert seen_locks == [True, True]


def test_dokumentarkiv_upload_handles_whitespace_filename_and_releases_db_before_read(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whitespace form filename falls back to UploadFile.filename and DB releases before read."""
    from myntos.api.files import read_upload_capped as real_read
    from myntos.api.v1 import dokumentarkiv as dok_api
    from myntos.db.session import release_db_before_io as real_release

    cid = _setup_company_http(client, email="dok-ws@example.no")
    order: list[str] = []

    async def tracked_release(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
        order.append("release")
        return await real_release(db, commit_dirty=commit_dirty)

    async def tracked_read(upload: Any, *, max_bytes: int) -> bytes:
        order.append("read")
        return await real_read(upload, max_bytes=max_bytes)

    monkeypatch.setattr(dok_api, "release_db_before_io", tracked_release)
    monkeypatch.setattr(dok_api, "read_upload_capped", tracked_read)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokumentarkiv",
        files={"file": ("signert-avtale.pdf", PDF_BYTES, "application/pdf")},
        data={"filename": "   "},
    )
    assert res.status_code == 201, res.text
    assert res.json()["filename"] == "signert-avtale.pdf"
    assert order == ["release", "read"]


async def test_dokumentarkiv_cancellation_after_commit_preserves_committed_blob(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If client cancels after commit completes, cleanup_orphan_blobs must NOT delete the blob."""
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    from myntos.api.deps import CompanyContext
    from myntos.api.v1 import dokumentarkiv as dok_api
    from myntos.domain.identity.models import CompanyMembership

    storage = LocalDocumentStorage(tmp_path / "dok-cancel")
    async with session_factory() as db:
        _, user, company = await _seed_company(db, slug="dok-cancel", first_year=2026)
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == company.id, CompanyMembership.user_id == user.id
            )
        )
        assert membership is not None
        await db.commit()

        context = CompanyContext(company=company, membership=membership)
        import io

        upload = UploadFile(
            file=io.BytesIO(PDF_BYTES),
            filename="beholdes.pdf",
            headers=Headers({"content-type": "application/pdf"}),
        )

        # Wrap db.commit to succeed AND raise CancelledError right after the
        # real commit? Wait: run_uninterruptible finishes _commit_view(), which
        # sets committed = True before re-raising CancelledError; verify the
        # blob stays intact when the outer task is cancelled mid-commit!
        real_commit = db.commit
        in_commit = asyncio.Event()
        allow_commit = asyncio.Event()

        async def slow_commit() -> None:
            in_commit.set()
            await allow_commit.wait()
            await real_commit()

        monkeypatch.setattr(db, "commit", slow_commit)

        task = asyncio.create_task(
            dok_api.upload_archive_document(
                context=context,
                user=user,
                db=db,
                storage=storage,
                file=upload,
            )
        )
        await in_commit.wait()
        task.cancel()
        await asyncio.sleep(0)
        allow_commit.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    # Because commit completed, the blob MUST still exist on disk!
    stored_files = [p for p in (tmp_path / "dok-cancel").rglob("*") if p.is_file()]
    assert len(stored_files) == 1


# --- 6. Concurrent auto-generated synthetic orgnr retry ----------------------


async def test_create_test_company_retries_on_auto_generated_synthetic_orgnr_collision(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auto-generated synthetic orgnr collisions retry instead of failing 409."""
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "synth-retry")

        real_flush = db.flush
        collided = False

        async def fail_first_company_insert(*args: Any, **kwargs: Any) -> None:
            nonlocal collided
            if not collided and any(isinstance(obj, Company) for obj in db.new):
                collided = True
                raise IntegrityError(
                    "INSERT INTO company ...", {}, Exception("UNIQUE constraint failed")
                )
            await real_flush(*args, **kwargs)

        monkeypatch.setattr(db, "flush", fail_first_company_insert)
        created = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            first_financial_year=2026,
            is_test=True,
        )
        assert collided is True
        assert created.orgnr is not None and created.orgnr.startswith("999")

        # An explicit user-supplied colliding orgnr still raises DuplicateCompanyError.
        with pytest.raises(DuplicateCompanyError):
            await companies.create_company(
                db,
                organization=org,
                created_by_user_id=user.id,
                orgnr=created.orgnr,
                first_financial_year=2026,
                is_test=True,
            )


# --- 7. Manual voucher correction webhook parity & hendelseslogg MEMBER_READ -


def test_correct_manual_voucher_emits_bilag_bokfort_webhook(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PUT /manuelt-bilag/{id} must schedule bilag.bokfort for the replacement voucher."""
    cid = _setup_company_http(client, email="man-wh@example.no")
    scheduled: list[tuple[str, str, int | str]] = []
    real_schedule = webhook_service.schedule_event

    async def spy_schedule(
        db: AsyncSession,
        request: Any,
        background: Any,
        *,
        company_id: int,
        event_type: str,
        resource_type: str,
        resource_id: int | str,
        **kwargs: Any,
    ) -> None:
        scheduled.append((event_type, resource_type, resource_id))
        await real_schedule(
            db,
            request,
            background,
            company_id=company_id,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            **kwargs,
        )

    monkeypatch.setattr(webhook_service, "schedule_event", spy_schedule)

    post_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": "2026-03-10",
            "description": "Opprinnelig manuelt bilag",
            "explanation": "Dokumentasjon etter bokføringsforskriften paragraf 5-12.",
            "lines": [
                {"account_number": "6800", "debit": "100.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "100.00"},
            ],
        },
    )
    assert post_res.status_code == 201, post_res.text
    orig_id = post_res.json()["id"]
    scheduled.clear()

    put_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/manuelt-bilag/{orig_id}",
        json={
            "occurred_on": "2026-03-10",
            "description": "Rettet manuelt bilag",
            "explanation": "Rettelse av beløp etter kontroll av bilagsdokumentasjon.",
            "lines": [
                {"account_number": "6800", "debit": "150.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "150.00"},
            ],
        },
    )
    assert put_res.status_code == 201, put_res.text
    replacement_id = put_res.json()["id"]
    assert scheduled == [("bilag.bokfort", "voucher", replacement_id)]


def test_hendelseslogg_respects_member_read_permission(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /hendelseslogg and /csv pass include_members=False when role lacks MEMBER_READ."""
    from myntos.api.v1 import perioder as perioder_api
    from myntos.domain.identity.access import Permission
    from myntos.domain.identity.access import has_permission as real_has_perm

    cid = _setup_company_http(client, email="audit-perm@example.no")

    def deny_member_read(role: Any, perm: Permission) -> bool:
        if perm is Permission.MEMBER_READ:
            return False
        return real_has_perm(role, perm)

    monkeypatch.setattr(perioder_api, "has_permission", deny_member_read)

    res = client.get(f"/api/v1/companies/{cid}/hendelseslogg", params={"type": "tilgang"})
    assert res.status_code == 200, res.text
    assert res.json()["entries"] == []

    csv_res = client.get(f"/api/v1/companies/{cid}/hendelseslogg/csv", params={"type": "tilgang"})
    assert csv_res.status_code == 200, csv_res.text
    assert "Eier" not in csv_res.text


# ---------------------------------------------------------------------------
# 8. Closed-company enforcement in direct service mutators
# ---------------------------------------------------------------------------


async def test_closed_company_rejected_by_bank_first_year_and_register_services(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Direct bank-account, first-year, and register mutators reject closed companies."""
    from myntos.integrations.brreg import RegisteredUnit

    async with session_factory() as db:
        _, _, company = await _seed_company(db, slug="closed-guard", first_year=2025)
        bank = await ledger_service.add_bank_account(
            db,
            company=company,
            account="12345678903",
            label="Driftskonto",
        )
        company.closed_at = utc_now()
        await db.flush()

        with pytest.raises(CompanyNotFoundError):
            await ledger_service.add_bank_account(
                db,
                company=company,
                account="12345678911",
                label="Skal avvises",
            )
        with pytest.raises(CompanyNotFoundError):
            await ledger_service.update_bank_account(
                db,
                company=company,
                bank_account_pk=bank.id,
                label="Endret navn",
            )
        with pytest.raises(CompanyNotFoundError):
            await ledger_service.delete_bank_account(
                db,
                company=company,
                bank_account_pk=bank.id,
            )
        with pytest.raises(CompanyNotFoundError):
            await ledger_service.change_first_financial_year(
                db,
                company=company,
                new_year=2024,
            )
        with pytest.raises(CompanyNotFoundError):
            await ledger_service.refresh_company_from_register(
                db,
                company=company,
                unit=RegisteredUnit(
                    orgnr=company.orgnr or "987654325",
                    name=company.name,
                    organisation_form="AS",
                    organisation_form_description="Aksjeselskap",
                    address_line="Storgata 1",
                    postal_code="0155",
                    city="Oslo",
                    registered_in_vat_register=True,
                    registered_in_foretaksregisteret=True,
                    bankrupt=False,
                    under_liquidation=False,
                ),
            )
        with pytest.raises(CompanyNotFoundError):
            await ledger_service.store_register_snapshot(
                db,
                company=company,
                unit={"orgnr": company.orgnr, "name": company.name},
                roles=[],
            )
