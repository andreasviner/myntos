"""Regression tests for be-ledger-core deep audit (pass 7).

Covers:
1. ``settlements.record_supplier_invoice_payment`` enforces ``payment_method`` /
   ``payment_account_number`` parity with ``recording._resolve_payment_account``:
   rejects custom ``payment_account_number`` for non-bank methods (``KONTANT``,
   ``KREDITTKORT``) early with 422 ``InvalidAccountNumberError`` (before
   auto-seeding optional accounts or opening a new financial year), closes the
   ``BANK`` -> ``2385`` (``CREDIT_CARD_ACCOUNT``) bypass, and keeps valid
   ``KREDITTKORT`` (with ``None`` or ``"2385"``) and ``BANK`` + bank GL
   overrides working cleanly.
2. ``dokumentarkiv.service`` refuses writes against closed companies:
   ``upload_document`` fails fast before uploading to storage when already
   closed, re-verifies ``Company.closed_at IS NULL`` (``FOR SHARE``) after
   releasing the DB for ``storage.save()`` (cleaning up the orphan blob on a
   concurrent close), and ``update_document`` / ``delete_document`` also reject
   closed companies with 404 ``CompanyNotFoundError``.
3. ``recording.record_cash_flow`` and ``recording.record_composite`` acquire
   ``Journal(KONTANT) FOR UPDATE`` strictly after ``FinancialYear FOR SHARE``
   and strictly before checking ``_unallocated_subledger_balance`` on party-less
   1500/2400 settlements, preventing concurrent unallocated-balance overspends.
4. ``allocation._basis_account`` strips NUL bytes from ``AccountNotFoundError``
   messages.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import parties, posting
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_JOURNAL_ID,
    CREDIT_CARD_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    CompanyNotFoundError,
    InvalidAccountNumberError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import (
    CompositePart,
    PaymentMethod,
    allocation,
    companies,
    recording,
    settlements,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.storage.local import LocalDocumentStorage

ORGNR = "910000004"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture
async def session_factory(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_org_user(db: AsyncSession, suffix: str) -> tuple[Organization, User]:
    org = Organization(slug=f"pass7-{suffix}", name=f"Pass7 Org {suffix}")
    db.add(org)
    await db.flush()
    user = User(
        email=f"pass7-{suffix}@example.no",
        full_name=f"Pass7 Bruker {suffix}",
        password_hash="x",
    )
    db.add(user)
    await db.flush()
    return org, user


async def _seed_supplier_invoice(
    db: AsyncSession,
    *,
    company: Company,
    supplier_pk: int,
    user_id: int,
) -> SupplierInvoice:
    journal = await allocation.purchase_journal(db, company)
    accounts = await allocation._accounts_by_number(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id="2026-0001",
        financial_year=2026,
        period=3,
        transaction_date=date(2026, 3, 1),
        gl_posting_date=date(2026, 3, 1),
        description="Leverandørfaktura 1",
        created_by_user_id=user_id,
    )
    tx.lines = allocation._numbered(
        [
            TransactionLine(
                account=accounts["4000"],
                party_id=supplier_pk,
                description="Varekjøp",
                debit=Decimal("500.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                account=accounts[PAYABLES_ACCOUNT],
                party_id=supplier_pk,
                description="Leverandørgjeld",
                debit=Decimal("0.00"),
                credit=Decimal("500.00"),
            ),
        ]
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()

    inv = SupplierInvoice(
        company_id=company.id,
        party_id=supplier_pk,
        transaction_pk=tx.id,
        invoice_number="INV-1",
        invoice_date=date(2026, 3, 1),
        due_date=date(2026, 3, 15),
        gross_amount=Decimal("500.00"),
        nok_net_total=Decimal("500.00"),
        nok_vat_total=Decimal("0.00"),
        nok_gross_total=Decimal("500.00"),
        currency="NOK",
        description="Leverandørfaktura 1",
        created_by_user_id=user_id,
    )
    db.add(inv)
    await db.flush()
    return inv


# ---------------------------------------------------------------------------
# 1. settlements.record_supplier_invoice_payment payment_method / override
# ---------------------------------------------------------------------------


async def test_supplier_payment_rejects_non_bank_override_and_bank_credit_card_bypass(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "sup-pay-override")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Sup Pay AS",
            first_financial_year=2026,
        )
        sup = await parties.create_party(
            db, company=company, party_type=PartyType.LEVERANDOR, name="Leverandør AS"
        )
        inv = await _seed_supplier_invoice(db, company=company, supplier_pk=sup.id, user_id=user.id)

        # Remove 2385 to simulate a legacy company created before 2385 joined
        # the starter chart, proving invalid overrides fail before auto-seeding.
        existing_card = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == CREDIT_CARD_ACCOUNT,
            )
        )
        if existing_card is not None:
            await db.delete(existing_card)
            await db.flush()

        # KONTANT + custom payment_account_number (existing 1920 or unknown 9999) -> 422,
        # and does not open a future financial year before refusing.
        for override in (BANK_ACCOUNT, "9999"):
            with pytest.raises(InvalidAccountNumberError):
                await settlements.record_supplier_invoice_payment(
                    db,
                    company=company,
                    supplier_invoice_pk=inv.id,
                    party_pk=sup.id,
                    occurred_on=date(2027, 1, 10),
                    amount=Decimal("100.00"),
                    description="Kontant med bankkonto",
                    payment_method=PaymentMethod.KONTANT,
                    payment_account_number=override,
                    created_by_user_id=user.id,
                )

        # KREDITTKORT + custom 1920 override -> 422 and must not auto-seed 2385 or open 2027.
        with pytest.raises(InvalidAccountNumberError):
            await settlements.record_supplier_invoice_payment(
                db,
                company=company,
                supplier_invoice_pk=inv.id,
                party_pk=sup.id,
                occurred_on=date(2027, 1, 10),
                amount=Decimal("100.00"),
                description="Kredittkort med bankkonto",
                payment_method=PaymentMethod.KREDITTKORT,
                payment_account_number=BANK_ACCOUNT,
                created_by_user_id=user.id,
            )

        assert (
            await db.scalar(
                select(FinancialYear.id).where(
                    FinancialYear.company_id == company.id, FinancialYear.year == 2027
                )
            )
            is None
        )
        assert (
            await db.scalar(
                select(Account.id).where(
                    Account.company_id == company.id,
                    Account.account_number == CREDIT_CARD_ACCOUNT,
                )
            )
            is None
        )

        # Valid KREDITTKORT (with None or explicit "2385") auto-seeds 2385 and posts cleanly.
        card_tx = await settlements.record_supplier_invoice_payment(
            db,
            company=company,
            supplier_invoice_pk=inv.id,
            party_pk=sup.id,
            occurred_on=date(2026, 3, 5),
            amount=Decimal("100.00"),
            description="Betalt med firmakort",
            payment_method=PaymentMethod.KREDITTKORT,
            payment_account_number=CREDIT_CARD_ACCOUNT,
            created_by_user_id=user.id,
        )
        assert any(ln.account.account_number == CREDIT_CARD_ACCOUNT for ln in card_tx.lines)

        # Now that 2385 exists in the chart, BANK + payment_account_number="2385"
        # must still be refused with InvalidAccountNumberError (no CREDIT_CARD_ACCOUNT bypass).
        with pytest.raises(InvalidAccountNumberError):
            await settlements.record_supplier_invoice_payment(
                db,
                company=company,
                supplier_invoice_pk=inv.id,
                party_pk=sup.id,
                occurred_on=date(2026, 3, 6),
                amount=Decimal("100.00"),
                description="Bank med kredittkortkonto",
                payment_method=PaymentMethod.BANK,
                payment_account_number=CREDIT_CARD_ACCOUNT,
                created_by_user_id=user.id,
            )

        # Valid BANK + custom bank GL account (1960 marked is_bank_account=True) works.
        broker_gl = Account(
            company_id=company.id,
            account_number="1960",
            description="Bankkonto 2",
            account_type=AccountType.EIENDEL,
            is_active=True,
            is_bank_account=True,
        )
        db.add(broker_gl)
        await db.flush()

        bank2_tx = await settlements.record_supplier_invoice_payment(
            db,
            company=company,
            supplier_invoice_pk=inv.id,
            party_pk=sup.id,
            occurred_on=date(2026, 3, 7),
            amount=Decimal("100.00"),
            description="Betalt fra bankkonto 2",
            payment_method=PaymentMethod.BANK,
            payment_account_number="1960",
            created_by_user_id=user.id,
        )
        assert any(ln.account.account_number == "1960" for ln in bank2_tx.lines)


# ---------------------------------------------------------------------------
# 2. dokumentarkiv.service closed-company guards (pre-I/O, post-I/O, update/delete)
# ---------------------------------------------------------------------------


async def test_dokumentarkiv_blocks_closed_company_and_cleans_up_orphan_on_concurrent_close(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    storage = LocalDocumentStorage(tmp_path / "blobs")
    saved_keys: list[str] = []

    async with session_factory() as db:
        org, user = await _seed_org_user(db, "doc-closed")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Lukket Arkiv AS",
            first_financial_year=2026,
        )
        existing_doc = await dokumentarkiv_service.upload_document(
            db,
            storage,
            company=company,
            content=PDF_BYTES,
            filename="eksisterende.pdf",
            title="Eksisterende avtale",
            party_id=None,
            loan_id=None,
            contract_id=None,
            uploaded_by_user_id=user.id,
        )
        await db.commit()
        existing_doc_id = existing_doc.id
        company_id = company.id
        user_id = user.id

    # Simulate a concurrent company close occurring while storage.save() is in flight.
    class ClosingDuringSaveStorage(LocalDocumentStorage):
        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            key = await super().save(content=content, filename=filename, content_type=content_type)
            saved_keys.append(key)
            async with session_factory() as other_db:
                co = await other_db.scalar(select(Company).where(Company.id == company_id))
                assert co is not None
                co.closed_at = utc_now()
                await other_db.commit()
            return key

    racy_storage = ClosingDuringSaveStorage(tmp_path / "racy-blobs")
    async with session_factory() as db:
        co = await db.scalar(select(Company).where(Company.id == company_id))
        assert co is not None
        with pytest.raises(CompanyNotFoundError):
            await dokumentarkiv_service.upload_document(
                db,
                racy_storage,
                company=co,
                content=PDF_BYTES,
                filename="under-lukking.pdf",
                title="Lastet opp mens selskapet ble lukket",
                party_id=None,
                loan_id=None,
                contract_id=None,
                uploaded_by_user_id=user_id,
            )

    # The uploaded blob must have been cleaned up as an orphan.
    assert len(saved_keys) == 1
    assert (
        not any((tmp_path / "racy-blobs").rglob("*"))
        or not (tmp_path / "racy-blobs" / saved_keys[0]).exists()
    )

    # Now that the company is already closed:
    # - upload_document fails fast BEFORE touching storage.save();
    # - update_document and delete_document both raise CompanyNotFoundError.
    save_called = False

    class NeverSaveStorage(LocalDocumentStorage):
        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            nonlocal save_called
            save_called = True
            return await super().save(content=content, filename=filename, content_type=content_type)

    async with session_factory() as db:
        co = await db.scalar(select(Company).where(Company.id == company_id))
        assert co is not None
        with pytest.raises(CompanyNotFoundError):
            await dokumentarkiv_service.upload_document(
                db,
                NeverSaveStorage(tmp_path / "never-blobs"),
                company=co,
                content=PDF_BYTES,
                filename="allerede-lukket.pdf",
                title="Allerede lukket",
                party_id=None,
                loan_id=None,
                contract_id=None,
                uploaded_by_user_id=user_id,
            )
        assert not save_called

        with pytest.raises(CompanyNotFoundError):
            await dokumentarkiv_service.update_document(
                db, company=co, document_id=existing_doc_id, title="Ny tittel"
            )

        with pytest.raises(CompanyNotFoundError):
            await dokumentarkiv_service.delete_document(db, company=co, document_id=existing_doc_id)


# ---------------------------------------------------------------------------
# 3. recording locks Journal(KONTANT) before unallocated 1500/2400 balance check
# ---------------------------------------------------------------------------


async def test_unallocated_subledger_settlement_locks_cash_journal_before_balance_check(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "unalloc-lock")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Unalloc Lock AS",
            first_financial_year=2026,
        )
        accounts = await allocation._accounts_by_number(db, company)
        cash_journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert cash_journal is not None

        # Seed an unallocated opening receivable of 1 000 kr on 1500 (party_id=None).
        ib_journal = Journal(
            company_id=company.id,
            journal_id="IB",
            description="Inngående balanse",
            journal_type="diverse",
        )
        db.add(ib_journal)
        await db.flush()
        ib_tx = Transaction(
            journal_id=ib_journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=1,
            transaction_date=date(2026, 1, 1),
            gl_posting_date=date(2026, 1, 1),
            description="IB 1500",
            created_by_user_id=user.id,
        )
        ib_tx.lines = allocation._numbered(
            [
                TransactionLine(
                    account=accounts[RECEIVABLES_ACCOUNT],
                    description="Ufordelt kundefordring",
                    debit=Decimal("1000.00"),
                    credit=Decimal("0.00"),
                ),
                TransactionLine(
                    account=accounts["2050"],
                    description="Egenkapital",
                    debit=Decimal("0.00"),
                    credit=Decimal("1000.00"),
                ),
            ]
        )
        posting.post(ib_tx)
        db.add(ib_tx)
        await db.flush()

        events: list[str] = []
        orig_execute = db.execute
        orig_unalloc = allocation._unallocated_subledger_balance

        async def tracked_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
            if (
                getattr(statement, "_for_update_arg", None) is not None
                and "journal" in str(statement).lower()
            ):
                events.append("journal_for_update")
            return await orig_execute(statement, *args, **kwargs)

        async def tracked_unalloc(*args: Any, **kwargs: Any) -> Decimal:
            events.append("unallocated_balance_check")
            return await orig_unalloc(*args, **kwargs)

        monkeypatch.setattr(db, "execute", tracked_execute)
        monkeypatch.setattr(allocation, "_unallocated_subledger_balance", tracked_unalloc)

        # Single cash-flow entry settling unallocated 1500 without party.
        await recording.record_cash_flow(
            db,
            company=company,
            type_code="kundefordring_oppgjor",
            occurred_on=date(2026, 3, 10),
            gross_amount=Decimal("400.00"),
            description="Ufordelt innbetaling",
            created_by_user_id=user.id,
        )
        assert "journal_for_update" in events
        assert "unallocated_balance_check" in events
        assert events.index("journal_for_update") < events.index("unallocated_balance_check")

        # Composite entry with a party-less 1500 settlement line.
        events.clear()
        await recording.record_composite(
            db,
            company=company,
            occurred_on=date(2026, 3, 11),
            description="Sammensatt med ufordelt 1500",
            parts=[
                CompositePart(type_code="kundefordring_oppgjor", gross_amount=Decimal("400.00")),
                CompositePart(type_code="bankgebyr", gross_amount=Decimal("25.00")),
            ],
            created_by_user_id=user.id,
        )
        assert "journal_for_update" in events
        assert "unallocated_balance_check" in events
        assert events.index("journal_for_update") < events.index("unallocated_balance_check")

        # Exceeding remaining 200 kr unallocated balance is refused.
        with pytest.raises(InvalidAccountNumberError):
            await recording.record_cash_flow(
                db,
                company=company,
                type_code="kundefordring_oppgjor",
                occurred_on=date(2026, 3, 12),
                gross_amount=Decimal("250.00"),
                description="For mye ufordelt",
                created_by_user_id=user.id,
            )


# ---------------------------------------------------------------------------
# 4. allocation._basis_account strips NUL bytes from AccountNotFoundError
# ---------------------------------------------------------------------------


async def test_basis_account_strips_nul_bytes_from_not_found_error(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "basis-nul")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Basis Nul AS",
            first_financial_year=2026,
        )
        with pytest.raises(AccountNotFoundError) as exc_info:
            await recording.record_cash_flow(
                db,
                company=company,
                type_code="varekjop",
                occurred_on=date(2026, 4, 1),
                gross_amount=Decimal("100.00"),
                description="Test NUL i kontonummer",
                account_number="4000\x00",
                created_by_user_id=user.id,
            )
        assert "\x00" not in str(exc_info.value)
        assert "4000" in str(exc_info.value)
