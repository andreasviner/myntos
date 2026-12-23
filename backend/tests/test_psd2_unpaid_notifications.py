"""Tests for PSD2-confirmed unpaid sales invoice detection and push notifications."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.core.config import Settings
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import CompanyBankAccount
from myntos.domain.notifications import psd2_unpaid, transport
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.models import PushDevice, PushPlatform
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from tests.conftest import register, write
from tests.test_faktura_api import create_draft, issue, make_company

OSLO = ZoneInfo("Europe/Oslo")
UTC = ZoneInfo("UTC")

# Matches the default 10 * 1500.00 + 25% VAT draft in tests.test_faktura_api.
GROSS = Decimal("18750.00")


def _session_factory(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _org_id(reg: dict[str, Any]) -> int:
    memberships = reg["memberships"]
    assert isinstance(memberships, list) and memberships
    return int(memberships[0]["organization_id"])


def _issue_invoice(
    client: TestClient,
    company_id: int,
    *,
    due_date: date,
    delivery_date: date | None = None,
    unit_price: str = "1500.00",
    quantity: str = "10",
    payment_reference_auto: bool | None = None,
) -> dict[str, Any]:
    overrides: dict[str, Any] = {
        "due_date": due_date.isoformat(),
        "lines": [
            {
                "description": "Konsulentbistand",
                "quantity": quantity,
                "unit_price": unit_price,
                "tax_code": "3",
            }
        ],
    }
    if delivery_date is not None:
        overrides["delivery_date"] = delivery_date.isoformat()
    if payment_reference_auto is not None:
        overrides["payment_reference_auto"] = payment_reference_auto
    draft = create_draft(client, company_id, **overrides)
    res = issue(client, company_id, draft["id"])
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _pay_invoice(
    client: TestClient,
    company_id: int,
    document_id: int,
    amount: Decimal,
    *,
    paid_on: date,
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura/{document_id}/innbetalinger",
        json={
            "paid_on": paid_on.isoformat(),
            "amount": str(amount),
            "payment_method": "bank",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


async def _add_bank_line(
    db: AsyncSession,
    *,
    company_id: int,
    booking_date: date,
    amount: Decimal,
    direction: CashFlowDirection = CashFlowDirection.INN,
    kid: str | None = None,
    currency: str = "NOK",
    transaction_pk: int | None = None,
    match_kind: str | None = None,
    tag: str = "line-1",
) -> BankStatementLine:
    account = await db.scalar(
        select(CompanyBankAccount).where(CompanyBankAccount.company_id == company_id).limit(1)
    )
    assert account is not None

    digest = hashlib.sha256(f"{company_id}:{tag}:{booking_date}:{amount}".encode()).hexdigest()
    statement_file = BankStatementFile(
        company_id=company_id,
        filename=f"{tag}.xml",
        content_type="application/xml",
        byte_size=128,
        sha256=digest,
        storage_key=f"test/{company_id}/{digest}",
        camt_version="001.08",
    )
    db.add(statement_file)
    await db.flush()

    statement = BankStatement(
        company_id=company_id,
        file_id=statement_file.id,
        bank_account_id=account.id,
        statement_ref=f"STMT-{tag}",
        from_date=booking_date,
        to_date=booking_date,
        opening_balance=Decimal("0.00"),
        closing_balance=amount,
        lines_new=1,
        lines_known=0,
    )
    db.add(statement)
    await db.flush()

    line = BankStatementLine(
        company_id=company_id,
        statement_id=statement.id,
        bank_account_id=account.id,
        dedup_key=f"dedup-{tag}",
        booking_date=booking_date,
        amount=amount,
        direction=direction,
        currency=currency,
        kid=kid,
        transaction_pk=transaction_pk,
        match_kind=match_kind,
    )
    db.add(line)
    await db.flush()
    return line


async def _register_owner_device(
    db: AsyncSession,
    user_id: int,
    *,
    installation_id: str = "install-unpaid-owner-01",
    push_handle: str = "ExponentPushToken[unpaidOwnerToken123]",
) -> User:
    user = await db.get(User, user_id)
    assert user is not None
    await notifications_service.register_device(
        db,
        user,
        installation_id=installation_id,
        platform=PushPlatform.IOS,
        expo_push_token=push_handle,
    )
    return user


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _add_psd2_consent(
    db: AsyncSession,
    *,
    company_id: int,
    status: BankConsentStatus = BankConsentStatus.AKTIV,
    last_synced_at: datetime | None = None,
    account_last_synced_at: datetime | None = None,
    expires_at: datetime | None = None,
    revoked_at: datetime | None = None,
    external_account_id: str = "acct-ext-1",
) -> BankConsent:
    # SQLite drops tzinfo on DateTime(timezone=True) without converting offsets;
    # store UTC just like production PostgreSQL TIMESTAMPTZ and utc_now().
    consent = BankConsent(
        company_id=company_id,
        provider="ztl",
        status=status.value,
        last_synced_at=_to_utc(last_synced_at),
        expires_at=_to_utc(expires_at),
        revoked_at=_to_utc(revoked_at),
    )
    db.add(consent)
    await db.flush()

    if account_last_synced_at is not None:
        db.add(
            BankConnectedAccount(
                company_id=company_id,
                consent_id=consent.id,
                provider="ztl",
                external_account_id=external_account_id,
                last_synced_at=_to_utc(account_last_synced_at),
            )
        )
        await db.flush()

    return consent


# ---------------------------------------------------------------------------
# Pure unit tests
# ---------------------------------------------------------------------------


def test_pure_civil_hours_stages_and_kid_normalization() -> None:
    assert psd2_unpaid.is_civil_hours(datetime(2026, 4, 15, 7, 59, tzinfo=OSLO)) is False
    assert psd2_unpaid.is_civil_hours(datetime(2026, 4, 15, 8, 0, tzinfo=OSLO)) is True
    assert psd2_unpaid.is_civil_hours(datetime(2026, 4, 15, 20, 59, tzinfo=OSLO)) is True
    assert psd2_unpaid.is_civil_hours(datetime(2026, 4, 15, 21, 0, tzinfo=OSLO)) is False
    assert psd2_unpaid.is_civil_hours(datetime(2026, 4, 15, 3, 0, tzinfo=OSLO)) is False

    assert psd2_unpaid.stage_for_days_overdue(2) is None
    assert psd2_unpaid.stage_for_days_overdue(3) == "overdue_3d"
    assert psd2_unpaid.stage_for_days_overdue(13) == "overdue_3d"
    assert psd2_unpaid.stage_for_days_overdue(14) == "overdue_14d"
    assert psd2_unpaid.stage_for_days_overdue(90) == "overdue_14d"
    assert psd2_unpaid.stage_for_days_overdue(91) is None

    assert psd2_unpaid.normalize_kid(None) == ""
    assert psd2_unpaid.normalize_kid("   ") == ""
    assert psd2_unpaid.normalize_kid("0000 2026 0401 12") == "2026040112"
    assert psd2_unpaid.normalize_kid("2026040112") == "2026040112"
    assert psd2_unpaid.normalize_kid("INV-42 ") == "inv-42"

    due = date(2026, 4, 10)
    assert (
        psd2_unpaid.is_sync_fresh_for_due_date(datetime(2026, 4, 10, 23, 30, tzinfo=OSLO), due)
        is False
    )
    assert (
        psd2_unpaid.is_sync_fresh_for_due_date(datetime(2026, 4, 11, 0, 5, tzinfo=OSLO), due)
        is True
    )


def test_pure_bank_line_matching_rules() -> None:
    issue_on = date(2026, 4, 1)
    # Line before issue_date never matches.
    earlier = psd2_unpaid.IncomingBankLine(
        booking_date=date(2026, 3, 31),
        amount=Decimal("1000.00"),
        currency="NOK",
        kid="2026040112",
    )
    assert (
        psd2_unpaid.has_matching_unmatched_bank_line(
            issue_date=issue_on,
            payment_reference="2026040112",
            remaining_amount=Decimal("1000.00"),
            currency_code="NOK",
            bank_lines=[earlier],
        )
        is False
    )

    # Zero-padded KID matches even if amount differs (partial incoming transfer).
    padded_kid = psd2_unpaid.IncomingBankLine(
        booking_date=date(2026, 4, 12),
        amount=Decimal("500.00"),
        currency="NOK",
        kid="00002026040112",
    )
    assert (
        psd2_unpaid.has_matching_unmatched_bank_line(
            issue_date=issue_on,
            payment_reference="2026040112",
            remaining_amount=Decimal("1000.00"),
            currency_code="NOK",
            bank_lines=[padded_kid],
        )
        is True
    )

    # Exact remaining Decimal amount matches even without KID.
    exact_amount = psd2_unpaid.IncomingBankLine(
        booking_date=date(2026, 4, 12),
        amount=Decimal("1000.00"),
        currency="NOK",
        kid=None,
    )
    assert (
        psd2_unpaid.has_matching_unmatched_bank_line(
            issue_date=issue_on,
            payment_reference="2026040112",
            remaining_amount=Decimal("1000.00"),
            currency_code="NOK",
            bank_lines=[exact_amount],
        )
        is True
    )

    # Different amount and no KID does not match.
    wrong_amount = psd2_unpaid.IncomingBankLine(
        booking_date=date(2026, 4, 12),
        amount=Decimal("999.99"),
        currency="NOK",
        kid=None,
    )
    assert (
        psd2_unpaid.has_matching_unmatched_bank_line(
            issue_date=issue_on,
            payment_reference="2026040112",
            remaining_amount=Decimal("1000.00"),
            currency_code="NOK",
            bank_lines=[wrong_amount],
        )
        is False
    )


# ---------------------------------------------------------------------------
# End-to-end PSD2 unpaid sweep tests
# ---------------------------------------------------------------------------


def test_no_active_psd2_consent_sends_zero_notifications(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="no-psd2@example.no", full_name="No PSD2")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="No PSD2 AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)
    _issue_invoice(client, company_id, due_date=due)
    sweep_time = datetime.combine(due + timedelta(days=5), time(10, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _register_owner_device(db, user_id)
                await db.commit()

                sent_payloads: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    # 1. No consent row at all.
                    summary = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_time)
                    assert summary.companies_checked == 0
                    assert summary.notifications_sent == 0
                    assert sent_payloads == []

                    # 2. Inactive, revoked, expired, or never-synced consents still do not qualify.
                    await _add_psd2_consent(
                        db,
                        company_id=company_id,
                        status=BankConsentStatus.VENTER,
                        last_synced_at=sweep_time,
                    )
                    await _add_psd2_consent(
                        db,
                        company_id=company_id,
                        status=BankConsentStatus.AKTIV,
                        last_synced_at=sweep_time,
                        revoked_at=sweep_time - timedelta(hours=1),
                    )
                    await _add_psd2_consent(
                        db,
                        company_id=company_id,
                        status=BankConsentStatus.AKTIV,
                        last_synced_at=sweep_time,
                        expires_at=sweep_time - timedelta(minutes=5),
                    )
                    await _add_psd2_consent(
                        db,
                        company_id=company_id,
                        status=BankConsentStatus.AKTIV,
                        last_synced_at=None,
                    )
                    await db.commit()

                    summary2 = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_time)
                    assert summary2.companies_checked == 0
                    assert summary2.notifications_sent == 0
                    assert sent_payloads == []
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_stale_psd2_sync_before_due_date_sends_zero_notifications(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="stale-psd2@example.no", full_name="Stale PSD2")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="Stale PSD2 AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)
    _issue_invoice(client, company_id, due_date=due)
    sweep_time = datetime.combine(due + timedelta(days=5), time(10, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _register_owner_device(db, user_id)
                # Synced the day before due_date (and even on due_date itself) is stale.
                consent = await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.AKTIV,
                    last_synced_at=datetime.combine(
                        due - timedelta(days=1), time(16, 0), tzinfo=OSLO
                    ),
                )
                await db.commit()

                sent_payloads: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    summary_before = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_time)
                    assert summary_before.companies_checked == 1
                    assert summary_before.notifications_sent == 0
                    assert sent_payloads == []

                    # Synced on due_date itself (23:30 Oslo) is still not >= due_date + 1 day.
                    consent.last_synced_at = _to_utc(
                        datetime.combine(due, time(23, 30), tzinfo=OSLO)
                    )
                    await db.commit()

                    summary_same_day = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_time)
                    assert summary_same_day.notifications_sent == 0
                    assert sent_payloads == []
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_overdue_3d_dispatch_dedupe_preferences_and_role_isolation(
    client: TestClient, database_url: str
) -> None:
    reg_owner = register(client, email="owner-unpaid@example.no", full_name="Owner Unpaid")
    owner_id = int(reg_owner["user"]["id"])
    company_id = int(make_company(client, _org_id(reg_owner), name="Unpaid AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)
    invoice = _issue_invoice(client, company_id, due_date=due)
    doc_id = int(invoice["id"])

    # Second user registered as ANSATT (employee) must never receive unpaid invoice alerts.
    write(client, "POST", "/api/v1/auth/logout")
    reg_emp = register(client, email="ansatt-unpaid@example.no", full_name="Ansatt Unpaid")
    emp_id = int(reg_emp["user"]["id"])

    sweep_4d = datetime.combine(due + timedelta(days=4), time(10, 0), tzinfo=OSLO)
    sync_after_due = datetime.combine(due + timedelta(days=2), time(9, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                db.add(
                    CompanyMembership(
                        company_id=company_id,
                        user_id=emp_id,
                        role=OrganizationRole.EMPLOYEE.value,
                    )
                )
                owner = await _register_owner_device(
                    db,
                    owner_id,
                    installation_id="install-owner-unpaid",
                    push_handle="ExponentPushToken[ownerUnpaidTok11111]",
                )
                await _register_owner_device(
                    db,
                    emp_id,
                    installation_id="install-emp-unpaid",
                    push_handle="ExponentPushToken[empUnpaidTok2222222]",
                )
                # Sync timestamp recorded on attached BankConnectedAccount (utlop_snart consent).
                await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.UTLOP_SNART,
                    last_synced_at=None,
                    account_last_synced_at=sync_after_due,
                    expires_at=sweep_4d + timedelta(days=10),
                )
                await db.commit()

                sent_payloads: list[tuple[int, PushPayload]] = []

                async def fake_sender(
                    device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append((device.user_id, payload))
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    # 4 days overdue -> 1 overdue_3d push to owner only, not time-sensitive.
                    summary1 = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_4d)
                    await db.commit()
                    assert summary1.companies_checked == 1
                    assert summary1.notifications_sent == 1
                    assert len(sent_payloads) == 1
                    uid, payload = sent_payloads[0]
                    assert uid == owner_id
                    assert payload.category == "unpaid_invoices"
                    assert payload.event_type == "unpaid_invoice"
                    assert payload.time_sensitive is False
                    assert payload.data["route"] == f"/faktura/{doc_id}"
                    assert payload.data["document_id"] == doc_id
                    assert "\u2014" not in payload.title and "\u2014" not in payload.body

                    # Second sweep in overdue_3d stage deduplicates cleanly (0 new pushes).
                    summary_dup = await psd2_unpaid.sweep_unpaid_invoices(
                        db, now=sweep_4d + timedelta(days=2)
                    )
                    await db.commit()
                    assert summary_dup.notifications_sent == 0
                    assert len(sent_payloads) == 1

                    # Disabling unpaid_invoices preference suppresses even a new overdue_14d stage.
                    await notifications_service.update_preferences(db, owner, unpaid_invoices=False)
                    await db.commit()

                    sweep_15d = datetime.combine(due + timedelta(days=15), time(10, 0), tzinfo=OSLO)
                    summary_disabled = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_15d)
                    await db.commit()
                    assert summary_disabled.companies_checked == 0
                    assert summary_disabled.notifications_sent == 0
                    assert len(sent_payloads) == 1
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_unmatched_incoming_bank_line_suppresses_false_alarm_by_kid_or_amount(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="bank-guard@example.no", full_name="Bank Guard")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="Bank Guard AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)
    inv_kid = _issue_invoice(
        client,
        company_id,
        due_date=due,
        unit_price="1000.00",
        quantity="1",
        payment_reference_auto=True,
    )
    inv_amt = _issue_invoice(client, company_id, due_date=due, unit_price="2000.00", quantity="1")
    inv_unpaid = _issue_invoice(
        client, company_id, due_date=due, unit_price="3000.00", quantity="1"
    )
    # Partially pay inv_amt by 500 kr so remaining outstanding is 2000.00 kr (2500.00 - 500.00).
    _pay_invoice(client, company_id, int(inv_amt["id"]), Decimal("500.00"), paid_on=today)

    sweep_time = datetime.combine(due + timedelta(days=5), time(10, 0), tzinfo=OSLO)
    sync_time = datetime.combine(due + timedelta(days=2), time(12, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _register_owner_device(db, user_id)
                await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.AKTIV,
                    last_synced_at=sync_time,
                )

                # 1. Unmatched incoming line matching inv_kid's KID (with zero padding/spaces).
                await _add_bank_line(
                    db,
                    company_id=company_id,
                    booking_date=today + timedelta(days=1),
                    amount=Decimal("600.00"),
                    direction=CashFlowDirection.INN,
                    kid=f"000 {inv_kid['payment_reference']}",
                    tag="kid-match",
                )
                # 2. Unmatched incoming line matching inv_amt's exact remaining Decimal (2000.00).
                await _add_bank_line(
                    db,
                    company_id=company_id,
                    booking_date=today + timedelta(days=2),
                    amount=Decimal("2000.00"),
                    direction=CashFlowDirection.INN,
                    kid=None,
                    tag="amount-match",
                )
                # 3. Outgoing line with inv_unpaid's exact amount (3750.00) must NOT suppress!
                await _add_bank_line(
                    db,
                    company_id=company_id,
                    booking_date=today + timedelta(days=2),
                    amount=Decimal("3750.00"),
                    direction=CashFlowDirection.UT,
                    kid=None,
                    tag="outgoing-same-amount",
                )
                # 4. Already-matched incoming line (split match_kind) must NOT suppress.
                await _add_bank_line(
                    db,
                    company_id=company_id,
                    booking_date=today + timedelta(days=2),
                    amount=Decimal("3750.00"),
                    direction=CashFlowDirection.INN,
                    kid=None,
                    match_kind="splittet_bilag",
                    tag="matched-split",
                )
                await db.commit()

                sent_payloads: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    summary = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_time)
                    await db.commit()
                    assert summary.notifications_sent == 1
                    assert len(sent_payloads) == 1
                    assert sent_payloads[0].data["document_id"] == int(inv_unpaid["id"])
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_paid_invoice_credited_invoice_credit_note_and_draft_are_skipped(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="settled-unpaid@example.no", full_name="Settled Unpaid")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="Settled Unpaid AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)

    # 1. Paid invoice (PaymentState.BETALT)
    inv_paid = _issue_invoice(client, company_id, due_date=due)
    _pay_invoice(client, company_id, int(inv_paid["id"]), GROSS, paid_on=today)

    # 2. Credited invoice (PaymentState.KREDITERT) + its issued KREDITNOTA
    inv_credited = _issue_invoice(client, company_id, due_date=due)
    credit_res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura/{inv_credited['id']}/kreditnota",
        json={},
    )
    assert credit_res.status_code == 201, credit_res.text

    # 3. Draft invoice (InvoiceStatus.UTKAST)
    create_draft(client, company_id, due_date=due.isoformat())

    sweep_time = datetime.combine(due + timedelta(days=6), time(11, 0), tzinfo=OSLO)
    sync_time = datetime.combine(due + timedelta(days=2), time(11, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _register_owner_device(db, user_id)
                await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.AKTIV,
                    last_synced_at=sync_time,
                )
                await db.commit()

                sent_payloads: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    summary = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_time)
                    assert summary.companies_checked == 1
                    assert summary.notifications_sent == 0
                    assert sent_payloads == []
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_overdue_14d_escalation_is_time_sensitive_and_respects_user_toggle(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="urgent-unpaid@example.no", full_name="Urgent Unpaid")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="Urgent Unpaid AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)
    inv_ts_on = _issue_invoice(client, company_id, due_date=due)
    inv_ts_off = _issue_invoice(client, company_id, due_date=due)

    sync_time = datetime.combine(due + timedelta(days=2), time(9, 0), tzinfo=OSLO)
    sweep_4d = datetime.combine(due + timedelta(days=4), time(10, 0), tzinfo=OSLO)
    sweep_15d = datetime.combine(due + timedelta(days=15), time(10, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await _register_owner_device(db, user_id)
                await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.AKTIV,
                    last_synced_at=sync_time,
                )
                await db.commit()

                sent_payloads: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    # First alert at day 4: overdue_3d (time_sensitive=False).
                    summary_4d = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_4d)
                    await db.commit()
                    assert summary_4d.notifications_sent == 2
                    assert all(p.time_sensitive is False for p in sent_payloads)

                    # Escalation at day 15: overdue_14d fires with time_sensitive=True.
                    sent_payloads.clear()
                    summary_15d = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_15d)
                    await db.commit()
                    assert summary_15d.notifications_sent == 2
                    assert {p.data["document_id"] for p in sent_payloads} == {
                        int(inv_ts_on["id"]),
                        int(inv_ts_off["id"]),
                    }
                    assert all(p.time_sensitive is True for p in sent_payloads)

                    # Repeat at day 20 deduplicates overdue_14d cleanly.
                    sent_payloads.clear()
                    summary_20d = await psd2_unpaid.sweep_unpaid_invoices(
                        db, now=datetime.combine(due + timedelta(days=20), time(10, 0), tzinfo=OSLO)
                    )
                    await db.commit()
                    assert summary_20d.notifications_sent == 0
                    assert sent_payloads == []

                    # Verify time_sensitive_enabled=False downgrades overdue_14d to non-urgent.
                    await notifications_service.update_preferences(
                        db, user, time_sensitive_enabled=False
                    )
                    await db.commit()
                    inv_third = _issue_invoice(client, company_id, due_date=due)
                    summary_muted_ts = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_15d)
                    await db.commit()
                    assert summary_muted_ts.notifications_sent == 1
                    assert len(sent_payloads) == 1
                    assert sent_payloads[0].data["document_id"] == int(inv_third["id"])
                    assert sent_payloads[0].time_sensitive is False
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_legacy_invoice_over_90_days_overdue_is_skipped(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="legacy-unpaid@example.no", full_name="Legacy Unpaid")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="Legacy Unpaid AS")["id"])

    today = today_in_norway()
    due_old = today + timedelta(days=7)
    _issue_invoice(client, company_id, due_date=due_old)

    sweep_91d = datetime.combine(due_old + timedelta(days=91), time(10, 0), tzinfo=OSLO)
    sync_time = datetime.combine(due_old + timedelta(days=80), time(10, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _register_owner_device(db, user_id)
                await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.AKTIV,
                    last_synced_at=sync_time,
                )
                await db.commit()

                sent_payloads: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent_payloads.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    summary = await psd2_unpaid.sweep_unpaid_invoices(db, now=sweep_91d)
                    assert summary.companies_checked == 1
                    assert summary.notifications_sent == 0
                    assert sent_payloads == []
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_overnight_quiet_hours_skips_until_daytime_and_sweep_once_integration(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="quiet-unpaid@example.no", full_name="Quiet Unpaid")
    user_id = int(reg["user"]["id"])
    company_id = int(make_company(client, _org_id(reg), name="Quiet Unpaid AS")["id"])

    today = today_in_norway()
    due = today + timedelta(days=7)
    invoice = _issue_invoice(client, company_id, due_date=due)

    night_time = datetime.combine(due + timedelta(days=4), time(3, 0), tzinfo=OSLO)
    morning_time = datetime.combine(due + timedelta(days=4), time(8, 15), tzinfo=OSLO)
    sync_time = datetime.combine(due + timedelta(days=2), time(10, 0), tzinfo=OSLO)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await _register_owner_device(db, user_id)
                await _add_psd2_consent(
                    db,
                    company_id=company_id,
                    status=BankConsentStatus.AKTIV,
                    last_synced_at=sync_time,
                )
                await db.commit()

            sent_payloads: list[PushPayload] = []

            async def fake_sender(
                _device: PushDevice, payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                sent_payloads.append(payload)
                return DeliveryOutcome(sent=True, provider="test")

            transport.set_sender_override(fake_sender)
            try:
                # 03:00 Oslo: skipped completely during quiet hours.
                async with sessions() as db:
                    night_summary = await psd2_unpaid.sweep_unpaid_invoices(db, now=night_time)
                    assert night_summary.companies_checked == 0
                    assert night_summary.notifications_sent == 0
                    assert sent_payloads == []

                # 08:15 Oslo via sweep_once: runs both sweeps and dispatches the unpaid push.
                day_summary = await notifications_service.sweep_once(sessions, now=morning_time)
                assert day_summary.unpaid_companies_checked == 1
                assert day_summary.unpaid_notifications_sent == 1
                assert day_summary.notifications_sent >= 1
                unpaid_pushes = [p for p in sent_payloads if p.category == "unpaid_invoices"]
                assert len(unpaid_pushes) == 1
                assert unpaid_pushes[0].data["document_id"] == int(invoice["id"])
            finally:
                transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())
