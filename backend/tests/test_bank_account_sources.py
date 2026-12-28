"""What Myntos says it holds from the bank per account, and which day a balance belongs to."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.avstemming.service import build_reconciliation
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.bank.service import BankAccountSource, BankDataLevel, bank_account_sources
from myntos.domain.identity.models import Organization
from myntos.domain.koblinger import adapters as registry
from myntos.domain.koblinger.models import CommerceConnection
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.integrations import ztl, ztl_service
from myntos.storage.local import LocalDocumentStorage
from tests._fake_bank import FAKE_BANK, register_fake_bank

ACCOUNT_A = "15062033158"
ACCOUNT_B = "86011117947"
NONE_KNOWN = (None, None)


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _company(db: AsyncSession, *accounts: str, orgnr: str = "910000004") -> Company:
    organization = Organization(slug=f"test-{orgnr}", name="Testkontoen")
    db.add(organization)
    await db.flush()
    company = Company(organization_id=organization.id, orgnr=orgnr, name="Testselskapet AS")
    db.add(company)
    await db.flush()
    for index, number in enumerate(accounts):
        db.add(
            CompanyBankAccount(
                company_id=company.id,
                account=number,
                ledger_account_number=str(1920 + index),
                is_primary=index == 0,
            )
        )
        await db.flush()
    return company


async def _account(db: AsyncSession, company: Company, number: str = ACCOUNT_A) -> int:
    account_id = await db.scalar(
        select(CompanyBankAccount.id).where(
            CompanyBankAccount.company_id == company.id, CompanyBankAccount.account == number
        )
    )
    assert account_id is not None
    return account_id


async def _statement(
    db: AsyncSession,
    company: Company,
    *,
    to_date: date,
    balance: str | None,
    label: str = "001.08",
    number: str = ACCOUNT_A,
    reference: str | None = None,
    imported_at: datetime | None = None,
    line_on: date | None = None,
) -> None:
    account_id = await _account(db, company, number)
    sequence = len((await db.scalars(select(BankStatementFile.id))).all())
    file = BankStatementFile(
        company_id=company.id,
        filename="utskrift",
        content_type="application/json",
        byte_size=1,
        sha256=f"{sequence:064d}",
        storage_key=f"{company.id}/{sequence}",
        camt_version=label,
        message_id=reference,
    )
    db.add(file)
    await db.flush()
    statement = BankStatement(
        company_id=company.id,
        file_id=file.id,
        bank_account_id=account_id,
        statement_ref="UTSKRIFT",
        from_date=to_date - timedelta(days=20),
        to_date=to_date,
        opening_balance=Decimal(0),
        closing_balance=Decimal(balance or 0),
        has_verified_balance=balance is not None,
        imported_at=imported_at or utc_now(),
    )
    db.add(statement)
    await db.flush()
    if line_on is not None:
        db.add(
            BankStatementLine(
                company_id=company.id,
                statement_id=statement.id,
                bank_account_id=account_id,
                dedup_key=f"ref:{sequence}",
                booking_date=line_on,
                amount=Decimal("10.00"),
                direction=CashFlowDirection.INN,
                currency="NOK",
            )
        )
    await db.commit()


async def _consent(
    db: AsyncSession,
    company: Company,
    *,
    balance: str | None = "5000.00",
    fetched_at: datetime | None = None,
    currency: str = "NOK",
    number: str = ACCOUNT_A,
    **changes: Any,
) -> BankConnectedAccount:
    consent = BankConsent(
        **{
            "company_id": company.id,
            "provider": "ztl",
            "external_consent_id": f"consent-{company.id}-{number}",
            "bank_name": "Eksempelbanken",
            "status": BankConsentStatus.AKTIV.value,
            "provider_status": "VALID",
            "granted_at": utc_now() - timedelta(days=10),
            "expires_at": utc_now() + timedelta(days=100),
            **changes,
        }
    )
    db.add(consent)
    await db.flush()
    connected = BankConnectedAccount(
        company_id=company.id,
        consent_id=consent.id,
        company_bank_account_id=await _account(db, company, number),
        external_account_id=f"ext-{number}",
        bban=number,
        currency=currency,
        booked_balance=Decimal(balance) if balance is not None else None,
        balance_currency=currency,
        balance_fetched_at=(fetched_at or utc_now()) if balance is not None else None,
    )
    db.add(connected)
    await db.commit()
    return connected


async def _connection(
    db: AsyncSession, company: Company, *, status: str = "active", **config: Any
) -> CommerceConnection:
    connection = CommerceConnection(
        company_id=company.id,
        public_id=f"fake-{company.id}-{status}",
        provider=FAKE_BANK.manifest.slug,
        display_name="Banken vår",
        status=status,
        config_json=config,
        created_at=utc_now() - timedelta(days=30),
    )
    db.add(connection)
    await db.commit()
    return connection


async def _only(db: AsyncSession, company: Company, **options: Any) -> BankAccountSource:
    [source] = await bank_account_sources(db, company=company, **options)
    return source


def _balance(source: BankAccountSource) -> tuple[Decimal | None, date | None]:
    return source.balance, source.balance_date


# --- Levels -----------------------------------------------------------------------------


async def test_an_account_without_bank_data_is_at_level_ingen(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    source = await _only(db, company)
    assert source.level is BankDataLevel.INGEN
    assert source.ledger_account_number == "1920"
    assert (_balance(source), source.source_name, source.lines_through) == (NONE_KNOWN, None, None)
    assert await bank_account_sources(db, company=await _company(db, orgnr="910000012")) == ()


async def test_an_uploaded_statement_counts_on_its_own_date(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    await _statement(
        db, company, to_date=date(2026, 3, 31), balance="900.50", line_on=date(2026, 3, 30)
    )
    await _statement(db, company, to_date=date(2026, 2, 28), balance="100.00")
    source = await _only(db, company)
    assert source.level is BankDataLevel.FIL
    assert _balance(source) == (Decimal("900.50"), date(2026, 3, 31))
    assert source.lines_through == date(2026, 3, 30)


async def test_a_csv_without_a_balance_gives_lines_only(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    await _statement(
        db,
        company,
        to_date=date(2026, 3, 31),
        balance=None,
        label="csv-v1",
        line_on=date(2026, 3, 30),
    )
    source = await _only(db, company)
    assert source.level is BankDataLevel.FIL
    assert _balance(source) == NONE_KNOWN
    assert source.lines_through == date(2026, 3, 30)


async def test_a_running_consent_is_connected_with_the_balance_on_the_day_it_was_fetched(
    db: AsyncSession,
) -> None:
    company = await _company(db, ACCOUNT_A)
    # 23:30 UTC is already the next day in Norway.
    await _consent(db, company, fetched_at=datetime(2026, 3, 9, 23, 30, tzinfo=UTC))
    source = await _only(db, company)
    assert source.level is BankDataLevel.TILKOBLET
    assert _balance(source) == (Decimal("5000.00"), date(2026, 3, 10))
    assert source.source_name == "Eksempelbanken"

    hidden = await _only(db, company, include_psd2=False)
    assert (hidden.level, _balance(hidden)) == (BankDataLevel.INGEN, NONE_KNOWN)


async def test_a_balance_in_another_currency_is_not_given_as_kroner(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    await _consent(db, company, currency="EUR")
    source = await _only(db, company)
    assert (source.level, _balance(source)) == (BankDataLevel.TILKOBLET, NONE_KNOWN)


@pytest.mark.parametrize(
    "ended",
    [
        {"expires_at": datetime(2026, 1, 1, tzinfo=UTC)},
        {"status": BankConsentStatus.TILBAKEKALT.value},
        {"status": BankConsentStatus.UTLOPT.value},
        {"status": BankConsentStatus.VENTER.value},
    ],
)
async def test_the_stored_balance_of_an_ended_consent_is_never_used(
    db: AsyncSession, ended: dict[str, Any]
) -> None:
    company = await _company(db, ACCOUNT_A)
    await _consent(db, company, **ended)
    assert (await _only(db, company)).level is BankDataLevel.INGEN

    # What was imported while it ran is still a statement.
    fetched = datetime(2026, 3, 31, 10, tzinfo=UTC)
    await _statement(
        db, company, to_date=date(2026, 3, 31), balance="80.00", label="ztl-v2", imported_at=fetched
    )
    source = await _only(db, company)
    assert (source.level, _balance(source)) == (
        BankDataLevel.FIL,
        (Decimal("80.00"), date(2026, 3, 31)),
    )


async def test_the_level_is_decided_for_each_account(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_fake_bank(monkeypatch)
    company = await _company(db, ACCOUNT_A, ACCOUNT_B, "12345678903")
    await _connection(db, company)
    await _statement(
        db,
        company,
        to_date=date(2026, 3, 31),
        balance="700.00",
        label=FAKE_BANK.statement_format,
        reference=FAKE_BANK.statement_reference(ACCOUNT_A),
    )
    await _statement(db, company, to_date=date(2026, 3, 31), balance="1.00", number=ACCOUNT_B)
    sources = await bank_account_sources(db, company=company)
    assert [s.level for s in sources] == ["tilkoblet", "fil", "ingen"]
    assert [s.source_name for s in sources] == [FAKE_BANK.manifest.name, None, None]
    assert _balance(sources[0]) == (Decimal("700.00"), date(2026, 3, 31))


@pytest.mark.parametrize("status", ["paused", "error", "pending_oauth", None])
async def test_a_direct_connection_that_does_not_run_leaves_a_statement(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, status: str | None
) -> None:
    register_fake_bank(monkeypatch)
    company = await _company(db, ACCOUNT_A)
    if status is not None:
        await _connection(db, company, status=status)
    await _statement(
        db,
        company,
        to_date=date(2026, 3, 31),
        balance="700.00",
        label=FAKE_BANK.statement_format,
        reference=FAKE_BANK.statement_reference(ACCOUNT_A),
    )
    source = await _only(db, company)
    assert (source.level, source.source_name) == (BankDataLevel.FIL, FAKE_BANK.manifest.name)
    assert _balance(source) == (Decimal("700.00"), date(2026, 3, 31))


async def test_a_direct_connection_covers_only_what_it_has_delivered_itself(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_fake_bank(monkeypatch)
    company = await _company(db, ACCOUNT_A, ACCOUNT_B)
    # Limited to one account, and there are statements for both from earlier.
    connection = await _connection(db, company, account_number=ACCOUNT_B)
    for number in (ACCOUNT_A, ACCOUNT_B):
        await _statement(
            db,
            company,
            to_date=date(2026, 3, 31),
            balance="700.00",
            label=FAKE_BANK.statement_format,
            number=number,
            reference=FAKE_BANK.statement_reference(number),
        )
    sources = await bank_account_sources(db, company=company)
    assert [s.level for s in sources] == [BankDataLevel.FIL, BankDataLevel.TILKOBLET]

    # Set up again after those statements were made: it has delivered nothing yet.
    connection.created_at = utc_now() + timedelta(minutes=5)
    await db.commit()
    sources = await bank_account_sources(db, company=company)
    assert [s.level for s in sources] == [BankDataLevel.FIL, BankDataLevel.FIL]


async def test_another_company_s_bank_data_is_never_seen(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_fake_bank(monkeypatch)
    ours = await _company(db, ACCOUNT_A)
    theirs = await _company(db, ACCOUNT_A, orgnr="910000012")
    await _consent(db, theirs)
    await _connection(db, theirs)
    await _statement(
        db,
        theirs,
        to_date=date(2026, 3, 31),
        balance="700.00",
        label=FAKE_BANK.statement_format,
        reference=FAKE_BANK.statement_reference(ACCOUNT_A),
        line_on=date(2026, 3, 30),
    )
    assert (await _only(db, theirs)).level is BankDataLevel.TILKOBLET
    assert (await _only(db, ours)).level is BankDataLevel.INGEN
    covered = await bank_service.direct_connections_by_account(db, [ours.id])
    assert covered == {}


def test_every_bank_connector_can_be_told_apart_by_its_statements() -> None:
    banks = [a for a in registry.list_adapters() if isinstance(a, registry.BankConnectorAdapter)]
    labels = [bank.statement_format for bank in banks]
    assert len(set(labels)) == len(labels)
    for label in labels:
        assert len(label) <= 16, f"{label} does not fit bank_statement_file.camt_version"
        assert label not in {"ztl-v2", "csv-v1", "pdf-v1"} and not label.startswith("001.")


# --- The day a PSD2 balance belongs to --------------------------------------------------


class _Bank(ztl.ZtlClient):
    async def list_supported_banks(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        return ()

    async def get_account_entries(self, **kwargs: Any) -> Any:
        del kwargs
        return [], None

    async def get_account_balance(self, **kwargs: Any) -> ztl.ZtlAccountBalance:
        del kwargs
        return ztl.ZtlAccountBalance(
            account_id="ext",
            booked_amount=Decimal("4200.00"),
            booked_currency="NOK",
            available_amount=Decimal("4100.00"),
            available_currency="NOK",
            ztl_request_id=None,
        )


Psd2Sync = Callable[..., Awaitable[BankStatement]]


@pytest.fixture
def psd2_sync(db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Psd2Sync:
    async def sync(company: Company, *, now: datetime, to_date: date | None) -> BankStatement:
        monkeypatch.setattr(ztl_service, "utc_now", lambda: now)
        connected = await _consent(db, company, balance="1.00", fetched_at=now)
        result = await ztl_service.sync_connected_account_transactions(
            db,
            LocalDocumentStorage(tmp_path),
            company=company,
            connected_account_id=connected.id,
            to_date=to_date,
            client=_Bank(),
        )
        statement = await db.scalar(
            select(BankStatement).where(BankStatement.id == result.statement_id)
        )
        assert statement is not None
        return statement

    return sync


async def test_a_sync_of_an_earlier_period_does_not_store_todays_balance_on_it(
    db: AsyncSession, psd2_sync: Psd2Sync
) -> None:
    company = await _company(db, ACCOUNT_A)
    now = datetime(2026, 12, 24, 12, tzinfo=UTC)
    statement = await psd2_sync(company, now=now, to_date=date(2026, 3, 31))
    assert statement.to_date == date(2026, 3, 31)
    assert (statement.has_verified_balance, statement.closing_balance) == (False, Decimal(0))
    # The balance itself is kept, on the day it was fetched.
    assert _balance(await _only(db, company)) == (Decimal("4200.00"), date(2026, 12, 24))


async def test_a_sync_up_to_today_stores_the_balance_as_verified(
    db: AsyncSession, psd2_sync: Psd2Sync
) -> None:
    company = await _company(db, ACCOUNT_A)
    now = datetime(2026, 12, 24, 12, tzinfo=UTC)
    statement = await psd2_sync(company, now=now, to_date=None)
    assert statement.to_date == date(2026, 12, 24)
    assert (statement.has_verified_balance, statement.closing_balance) == (True, Decimal("4200.00"))


async def test_yesterdays_statement_is_not_closed_just_after_midnight_in_oslo(
    db: AsyncSession, psd2_sync: Psd2Sync
) -> None:
    company = await _company(db, ACCOUNT_A)
    # Still 23 December in UTC, but the 24th in Norway.
    now = datetime(2026, 12, 23, 23, 5, tzinfo=UTC)
    statement = await psd2_sync(company, now=now, to_date=date(2026, 12, 23))
    assert (statement.has_verified_balance, statement.closing_balance) == (False, Decimal(0))
    assert _balance(await _only(db, company)) == (Decimal("4200.00"), date(2026, 12, 24))


async def test_a_balance_stored_on_the_wrong_day_earlier_is_passed_over(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    today = oslo_today()
    trusted = today - timedelta(days=60)
    await _statement(db, company, to_date=trusted, balance="10.00")
    await _statement(
        db, company, to_date=today - timedelta(days=30), balance="999.00", label="ztl-v2"
    )
    assert _balance(await _only(db, company)) == (Decimal("10.00"), trusted)

    # The other places that compare the ledger with the bank follow the same rule.
    (row,) = await bank_service.compare_all_bank_account_balances(db, company=company)
    assert (row.statement_closing_balance, row.statement_date, row.as_of) == (
        Decimal("10.00"),
        trusted,
        trusted,
    )
    (bank_check,) = (
        check
        for check in (
            await build_reconciliation(db, company, year=today.year, as_of=today, today=today)
        ).checks
        if check.code == "bank"
    )
    assert bank_check.reference_balance == Decimal("10.00")
    listed = await bank_service.list_statements(db, company=company)
    assert [bank_service.has_known_balance(statement) for statement in listed] == [False, True]


async def test_a_wrong_day_alone_means_no_statement_to_compare_with(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    today = oslo_today()
    await _statement(
        db, company, to_date=today - timedelta(days=30), balance="999.00", label="ztl-v2"
    )
    (row,) = await bank_service.compare_all_bank_account_balances(db, company=company)
    assert (row.status, row.difference) == ("mangler_utskrift", None)
    report = await build_reconciliation(db, company, year=today.year, as_of=today, today=today)
    assert report.bank_details.statement_closing_balance is None


async def test_todays_psd2_statement_is_still_compared(db: AsyncSession) -> None:
    company = await _company(db, ACCOUNT_A)
    await _statement(db, company, to_date=oslo_today(), balance="0.00", label="ztl-v2")
    (row,) = await bank_service.compare_all_bank_account_balances(db, company=company)
    assert (row.status, row.statement_closing_balance) == ("avstemt", Decimal("0.00"))
