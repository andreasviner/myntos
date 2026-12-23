"""Tests for PSD2 unplanned supplier/incoming bill due-date reminders and editable cadence."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos import ext
from myntos.core.config import Settings
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.identity.models import User
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import CompanyBankAccount
from myntos.domain.notifications import psd2_planned_payments as planned
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications import transport
from myntos.domain.notifications.models import PushDevice, PushPlatform
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

OSLO = ZoneInfo("Europe/Oslo")


def _org_id(reg: dict[str, object]) -> int:
    memberships = reg["memberships"]
    assert isinstance(memberships, list) and memberships
    first = memberships[0]
    assert isinstance(first, dict)
    return int(first["organization_id"])


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Pure schedule and planning detection unit tests
# ---------------------------------------------------------------------------


def test_due_stage_windows_exact_48_24_6_0_offsets_at_oslo_cutoff() -> None:
    due_date = date(2026, 6, 15)

    # Too early (before 48h window starts at June 13 15:00 Oslo)
    assert (
        planned.evaluate_due_hours_for_bill(
            due_date, now=datetime(2026, 6, 13, 14, 55, tzinfo=OSLO)
        )
        == []
    )
    # 48h before cutoff (June 13 15:10 Oslo)
    assert planned.evaluate_due_hours_for_bill(
        due_date, now=datetime(2026, 6, 13, 15, 10, tzinfo=OSLO)
    ) == [48]
    # 24h before cutoff (June 14 15:10 Oslo)
    assert planned.evaluate_due_hours_for_bill(
        due_date, now=datetime(2026, 6, 14, 15, 10, tzinfo=OSLO)
    ) == [24]
    # 6h before cutoff (June 15 09:10 Oslo)
    assert planned.evaluate_due_hours_for_bill(
        due_date, now=datetime(2026, 6, 15, 9, 10, tzinfo=OSLO)
    ) == [6]
    # 0h at cutoff (June 15 15:10 Oslo)
    assert planned.evaluate_due_hours_for_bill(
        due_date, now=datetime(2026, 6, 15, 15, 10, tzinfo=OSLO)
    ) == [0]
    # Past evening window (June 15 21:05 Oslo) -> silent overnight
    assert (
        planned.evaluate_due_hours_for_bill(due_date, now=datetime(2026, 6, 15, 21, 5, tzinfo=OSLO))
        == []
    )


def test_is_bill_planned_or_paid_matching_rules() -> None:
    bill = planned.DueBill(
        company_id=1,
        source="leverandorfaktura",
        bill_id=10,
        supplier_invoice_id=10,
        issue_date=date(2026, 6, 1),
        due_date=date(2026, 6, 15),
        remaining_amount=Decimal("2500.00"),
        currency="NOK",
        payment_reference="000123456",
        supplier_bank_account="1234.56.78901",
        route="/innkommende/leverandor/10",
    )

    assert (
        planned.is_bill_planned_or_paid(bill, planned_payments=[], outgoing_bank_lines=[]) is False
    )
    # Match by supplier_invoice_id
    assert (
        planned.is_bill_planned_or_paid(
            bill,
            planned_payments=[
                planned.PlannedPaymentRef(
                    supplier_invoice_id=10,
                    amount=Decimal("100.00"),
                    currency="NOK",
                    kid=None,
                    creditor_account=None,
                )
            ],
            outgoing_bank_lines=[],
        )
        is True
    )
    # Match by normalized KID (leading zeros stripped)
    assert (
        planned.is_bill_planned_or_paid(
            bill,
            planned_payments=[
                planned.PlannedPaymentRef(
                    supplier_invoice_id=None,
                    amount=Decimal("2500.00"),
                    currency="NOK",
                    kid="123456",
                    creditor_account=None,
                )
            ],
            outgoing_bank_lines=[],
        )
        is True
    )
    # Match by exact amount + normalized supplier bank account
    assert (
        planned.is_bill_planned_or_paid(
            bill,
            planned_payments=[
                planned.PlannedPaymentRef(
                    supplier_invoice_id=None,
                    amount=Decimal("2500.00"),
                    currency="NOK",
                    kid=None,
                    creditor_account="12345678901",
                )
            ],
            outgoing_bank_lines=[],
        )
        is True
    )
    # Match by unmatched outgoing bank line dated on/after issue_date
    assert (
        planned.is_bill_planned_or_paid(
            bill,
            planned_payments=[],
            outgoing_bank_lines=[
                planned.OutgoingBankLine(
                    booking_date=date(2026, 6, 10),
                    amount=Decimal("2500.00"),
                    currency="NOK",
                    kid=None,
                )
            ],
        )
        is True
    )
    # Earlier bank line before issue_date does not suppress
    assert (
        planned.is_bill_planned_or_paid(
            bill,
            planned_payments=[],
            outgoing_bank_lines=[
                planned.OutgoingBankLine(
                    booking_date=date(2026, 5, 20),
                    amount=Decimal("2500.00"),
                    currency="NOK",
                    kid="123456",
                )
            ],
        )
        is False
    )


# ---------------------------------------------------------------------------
# API cadence validation, PSD2 visibility, brand awareness & DB sweep tests
# ---------------------------------------------------------------------------


def test_preferences_cadence_crud_validation_and_psd2_visibility(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="cadence@example.no", full_name="Cadence User")
    company_id = int(create_company(client, _org_id(reg), name="Cadence AS")["id"])

    # Defaults include all 4 supplier due hours, all 4 deadline stages, and has_active_psd2=False
    res = client.get("/api/v1/account/notifications/preferences")
    assert res.status_code == 200
    body = res.json()
    assert body["supplier_due_reminders"] is True
    assert body["supplier_due_hours"] == [48, 24, 6, 0]
    assert body["deadline_stages"] == [
        "deliverable",
        "reminder_7d",
        "reminder_24h",
        "reminder_6h",
    ]
    assert body["unpaid_invoice_stages"] == ["overdue_3d", "overdue_14d"]
    assert body["has_active_psd2"] is False
    assert body["psd2_company_ids"] == []

    # Update custom cadence (e.g. reduce spam to only 24h and 6h, and deadlines to 24h+6h)
    upd = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={
            "supplier_due_hours": [6, 24],
            "deadline_stages": ["reminder_6h", "reminder_24h"],
            "unpaid_invoice_stages": ["overdue_14d"],
        },
    )
    assert upd.status_code == 200
    # Canonically sorted
    assert upd.json()["supplier_due_hours"] == [24, 6]
    assert upd.json()["deadline_stages"] == ["reminder_24h", "reminder_6h"]
    assert upd.json()["unpaid_invoice_stages"] == ["overdue_14d"]

    # Invalid hour value rejected with 422 in nb and translated in en
    bad = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        headers={"Accept-Language": "en"},
        json={"supplier_due_hours": [72]},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_push_device"
    assert "48, 24, 6, and 0 hours" in bad.json()["detail"]

    # Adding an active PSD2 consent flips has_active_psd2=True and lists company_id
    async def _add_consent() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                db.add(
                    BankConsent(
                        company_id=company_id,
                        provider=OpenBankingProviderCode.ZTL.value,
                        status=BankConsentStatus.AKTIV.value,
                        valid_days=180,
                        expires_at=datetime.now(OSLO) + timedelta(days=90),
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_add_consent())

    after = client.get("/api/v1/account/notifications/preferences").json()
    assert after["has_active_psd2"] is True
    assert after["psd2_company_ids"] == [company_id]


def test_sweep_unplanned_ehf_respects_editable_hours_and_planned_payment_suppression(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="planned-sweep@example.no", full_name="Plan Sweep")
    user_id = int(reg["user"]["id"])
    company_id = int(create_company(client, _org_id(reg), name="Plan Sweep AS")["id"])
    due_date = date(2026, 6, 15)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-plan-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[planDeviceToken1234]",
                )
                # User opted out of 48h spam, keeping only 24h, 6h, 0h
                await notifications_service.update_preferences(
                    db, user, supplier_due_hours=[24, 6, 0]
                )
                ehf = PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-unplanned-001",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-2026-99",
                    issue_date=date(2026, 6, 1),
                    due_date=due_date,
                    currency="NOK",
                    net_amount=Decimal("2000.00"),
                    vat_amount=Decimal("500.00"),
                    gross_amount=Decimal("2500.00"),
                    seller_name="Leverandør AS",
                    seller_peppol_id="0192:912345678",
                    payment_reference="987654321",
                    seller_bank_account="15031234567",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="a" * 64,
                    received_at=datetime(2026, 6, 1, 10, 0, tzinfo=OSLO),
                    status=IncomingStatus.NY,
                )
                db.add(ehf)
                await db.commit()

                sent: list[PushPayload] = []

                async def fake_sender(
                    _dev: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    # Without PSD2 consent -> 0 notifications even at 24h before due
                    t24 = datetime(2026, 6, 14, 15, 10, tzinfo=OSLO)
                    res_no_psd2 = await planned.sweep_unplanned_bills(db, now=t24)
                    assert res_no_psd2.supplier_due_notifications_sent == 0

                    # Activate PSD2 consent
                    db.add(
                        BankConsent(
                            company_id=company_id,
                            provider=OpenBankingProviderCode.ZTL.value,
                            status=BankConsentStatus.AKTIV.value,
                            valid_days=180,
                            expires_at=datetime(2026, 12, 1, 12, 0, tzinfo=OSLO),
                        )
                    )
                    await db.commit()

                    # At 48h before: user disabled 48h -> 0 notifications!
                    t48 = datetime(2026, 6, 13, 15, 10, tzinfo=OSLO)
                    res48 = await planned.sweep_unplanned_bills(db, now=t48)
                    await db.commit()
                    assert res48.supplier_due_notifications_sent == 0

                    # At 24h before: fires standard notification
                    res24 = await planned.sweep_unplanned_bills(db, now=t24)
                    await db.commit()
                    assert res24.supplier_due_notifications_sent == 1
                    assert sent[-1].event_type == "supplier_due_24h"
                    assert sent[-1].time_sensitive is False
                    assert "\u2014" not in sent[-1].title and "\u2014" not in sent[-1].body

                    # Repeat sweep deduplicates
                    res24_dup = await planned.sweep_unplanned_bills(
                        db, now=t24 + timedelta(minutes=15)
                    )
                    await db.commit()
                    assert res24_dup.supplier_due_notifications_sent == 0

                    # At 6h before: fires Time-Sensitive notification on iOS
                    t6 = datetime(2026, 6, 15, 9, 10, tzinfo=OSLO)
                    res6 = await planned.sweep_unplanned_bills(db, now=t6)
                    await db.commit()
                    assert res6.supplier_due_notifications_sent == 1
                    assert sent[-1].event_type == "supplier_due_6h"
                    assert sent[-1].time_sensitive is True

                    # User now plans a PSD2 payment with matching KID -> 0h alert MUST NOT fire!
                    db.add(
                        BankPaymentInstruction(
                            company_id=company_id,
                            provider=OpenBankingProviderCode.ZTL.value,
                            kind="domestic",
                            end_to_end_id="e2e-sched-001",
                            source_account="15030000001",
                            status="Scheduled",
                            due_date=due_date,
                            amount=Decimal("2500.00"),
                            currency="NOK",
                            kid="987654321",
                            creditor_account="15031234567",
                            creditor_name="Leverandør AS",
                        )
                    )
                    await db.commit()

                    t0 = datetime(2026, 6, 15, 15, 10, tzinfo=OSLO)
                    res0 = await planned.sweep_unplanned_bills(db, now=t0)
                    await db.commit()
                    assert res0.supplier_due_notifications_sent == 0
                    assert len(sent) == 2
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_rejected_payment_does_not_suppress_and_batch_or_bank_line_does(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="batch-suppress@example.no", full_name="Batch Suppress")
    user_id = int(reg["user"]["id"])
    company_id = int(create_company(client, _org_id(reg), name="Batch Suppress AS")["id"])
    due_date = date(2026, 7, 10)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-batch-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[batchDeviceToken999]",
                )
                db.add(
                    BankConsent(
                        company_id=company_id,
                        provider=OpenBankingProviderCode.ZTL.value,
                        status=BankConsentStatus.AKTIV.value,
                        valid_days=180,
                        expires_at=datetime(2026, 12, 1, 12, 0, tzinfo=OSLO),
                    )
                )
                ehf_rejected = PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-rejected-001",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-REJ-1",
                    issue_date=date(2026, 7, 1),
                    due_date=due_date,
                    currency="NOK",
                    net_amount=Decimal("800.00"),
                    vat_amount=Decimal("200.00"),
                    gross_amount=Decimal("1000.00"),
                    seller_name="Test AS",
                    seller_peppol_id="0192:911111111",
                    payment_reference="111222333",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="b" * 64,
                    received_at=datetime(2026, 7, 1, 10, 0, tzinfo=OSLO),
                    status=IncomingStatus.NY,
                )
                ehf_batched = PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-batched-002",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-BAT-2",
                    issue_date=date(2026, 7, 1),
                    due_date=due_date,
                    currency="NOK",
                    net_amount=Decimal("1600.00"),
                    vat_amount=Decimal("400.00"),
                    gross_amount=Decimal("2000.00"),
                    seller_name="Batch AS",
                    seller_peppol_id="0192:922222222",
                    payment_reference="444555666",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="c" * 64,
                    received_at=datetime(2026, 7, 1, 10, 0, tzinfo=OSLO),
                    status=IncomingStatus.NY,
                )
                ehf_bankpaid = PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-bankpaid-003",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-BNK-3",
                    issue_date=date(2026, 7, 1),
                    due_date=due_date,
                    currency="NOK",
                    net_amount=Decimal("2400.00"),
                    vat_amount=Decimal("600.00"),
                    gross_amount=Decimal("3000.00"),
                    seller_name="BankPaid AS",
                    seller_peppol_id="0192:933333333",
                    payment_reference="777888999",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="d" * 64,
                    received_at=datetime(2026, 7, 1, 10, 0, tzinfo=OSLO),
                    status=IncomingStatus.NY,
                )
                db.add_all([ehf_rejected, ehf_batched, ehf_bankpaid])
                await db.flush()

                # Rejected ZTL instruction does NOT count as planned!
                db.add(
                    BankPaymentInstruction(
                        company_id=company_id,
                        provider=OpenBankingProviderCode.ZTL.value,
                        kind="domestic",
                        end_to_end_id="e2e-rej-001",
                        source_account="15030000001",
                        status="Rejected",
                        due_date=due_date,
                        amount=Decimal("1000.00"),
                        currency="NOK",
                        kid="111222333",
                        creditor_account="15031111111",
                        creditor_name="Test AS",
                    )
                )
                bank_acct = CompanyBankAccount(
                    company_id=company_id,
                    account="15030000001",
                    label="Driftskonto",
                    currency="NOK",
                    is_primary=True,
                    ledger_account_number="1920",
                )
                db.add(bank_acct)
                await db.flush()

                # Approved pain.001 PaymentBatch item DOES suppress!
                batch = PaymentBatch(
                    company_id=company_id,
                    source_bank_account_id=bank_acct.id,
                    batch_reference="BATCH-TEST-001",
                    batch_kind=PaymentBatchKind.LEVERANDOR.value,
                    execution_date=due_date,
                    status=PaymentBatchStatus.GODKJENT.value,
                    total_amount=Decimal("2000.00"),
                    item_count=1,
                )
                db.add(batch)
                await db.flush()
                db.add(
                    PaymentBatchItem(
                        batch_id=batch.id,
                        company_id=company_id,
                        end_to_end_id="e2e-batch-item-1",
                        item_kind=PaymentItemKind.LEVERANDORFAKTURA.value,
                        creditor_name="Batch AS",
                        creditor_account="15032222222",
                        amount=Decimal("2000.00"),
                        currency="NOK",
                        kid="444555666",
                        status=PaymentItemStatus.VENTER.value,
                    )
                )
                # Unmatched outgoing bank line DOES suppress!
                sf = BankStatementFile(
                    company_id=company_id,
                    filename="ztl.json",
                    content_type="application/json",
                    byte_size=128,
                    sha256="a" * 64,
                    storage_key="bank/test-ztl.json",
                    camt_version="ztl-v2",
                )
                db.add(sf)
                await db.flush()
                st = BankStatement(
                    company_id=company_id,
                    file_id=sf.id,
                    bank_account_id=bank_acct.id,
                    statement_ref="stmt-001",
                    from_date=date(2026, 7, 1),
                    to_date=date(2026, 7, 10),
                    opening_balance=Decimal("50000.00"),
                    closing_balance=Decimal("47000.00"),
                )
                db.add(st)
                await db.flush()
                db.add(
                    BankStatementLine(
                        statement_id=st.id,
                        company_id=company_id,
                        bank_account_id=bank_acct.id,
                        booking_date=date(2026, 7, 5),
                        amount=Decimal("3000.00"),
                        direction=CashFlowDirection.UT,
                        currency="NOK",
                        kid="777888999",
                        dedup_key="dedup-out-777",
                    )
                )
                await db.commit()

                sent: list[PushPayload] = []

                async def fake_sender(
                    _dev: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    sent.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    t0 = datetime(2026, 7, 10, 15, 10, tzinfo=OSLO)
                    res = await planned.sweep_unplanned_bills(db, now=t0)
                    await db.commit()
                    assert res.supplier_due_notifications_sent == 1
                    assert len(sent) == 1
                    assert sent[0].data["bill_id"] == ehf_rejected.id
                    assert sent[0].time_sensitive is True
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_brand_display_name_is_used_in_push_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    custom_brand = ext.BrandConfig(name="nordbok", mobile_scheme="nordbok")
    monkeypatch.setattr(ext, "brand", lambda: custom_brand)
    payload = notifications_service._unplanned_bill_payload(
        company_id=1,
        source="ehf",
        bill_id=5,
        due_date=date(2026, 6, 15),
        hours_before=0,
        route="/innkommende/ehf/5",
        language="nb",
        allow_time_sensitive=True,
    )
    assert "Nordbok" in payload.body
    assert "Myntos" not in payload.body
    apns = transport.build_apns_body(payload)
    assert apns["aps"]["thread-id"] == "nordbok-supplier_due_reminders"
    assert apns["aps"]["interruption-level"] == "time-sensitive"
