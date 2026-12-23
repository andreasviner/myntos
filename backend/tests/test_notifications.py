"""Tests for mobile push notifications: deadlines, preferences, devices, dispatch, and GDPR."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.core.config import Settings
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.service import Frist
from myntos.domain.identity import erasure
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications import transport
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from tests.conftest import PASSWORD, agent_header, register, write
from tests.test_cashflow_api import create_company

OSLO = ZoneInfo("Europe/Oslo")


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Pure deadline scheduling unit tests
# ---------------------------------------------------------------------------


def _mva_frist(*, done: bool | None = False) -> Frist:
    # 1. termin 2026 (jan-feb): ends 2026-02-28, deliverable 2026-03-01, deadline 2026-04-10.
    return Frist(
        kind=Kind.MVA_MELDING,
        deadline=date(2026, 4, 10),
        label="MVA-melding 1. termin 2026 (januar-februar)",
        year=2026,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=True,
        done=done,
        termin=1,
    )


def _mva_ctx() -> deadline_rules.CompanyDeadlineContext:
    return deadline_rules.CompanyDeadlineContext(
        company_id=42,
        wound_up_on=None,
        mva_period_types={None: PeriodType.TO_MAANEDER},
        year_closed_at={},
        payroll_posted_at={},
    )


def test_mva_four_stage_schedule_and_time_sensitive_flags() -> None:
    frist = _mva_frist(done=False)
    ctx = _mva_ctx()

    # Period just ended (March 1 10:00 - only 10h after first deliverable): too early.
    assert (
        deadline_rules.evaluate_due_for_frist(
            frist, ctx, now=datetime(2026, 3, 1, 10, 0, tzinfo=OSLO)
        )
        == []
    )

    # 24h+ after first deliverable (March 2 09:00 Oslo): fires deliverable (not time-sensitive).
    due_deliverable = deadline_rules.evaluate_due_for_frist(
        frist, ctx, now=datetime(2026, 3, 2, 9, 15, tzinfo=OSLO)
    )
    assert len(due_deliverable) == 1
    assert due_deliverable[0].stage is deadline_rules.DeadlineStage.DELIVERABLE
    assert due_deliverable[0].time_sensitive is False
    assert due_deliverable[0].route == "/frister/mva"

    # 7 days before April 10 deadline (April 3 09:00 Oslo): fires reminder_7d (not time-sensitive).
    due_7d = deadline_rules.evaluate_due_for_frist(
        frist, ctx, now=datetime(2026, 4, 3, 9, 5, tzinfo=OSLO)
    )
    assert [item.stage for item in due_7d] == [deadline_rules.DeadlineStage.REMINDER_7D]
    assert due_7d[0].time_sensitive is False

    # Evening before deadline (April 9 18:00 Oslo): fires reminder_24h (Time-Sensitive on iOS).
    due_24h = deadline_rules.evaluate_due_for_frist(
        frist, ctx, now=datetime(2026, 4, 9, 18, 10, tzinfo=OSLO)
    )
    assert [item.stage for item in due_24h] == [deadline_rules.DeadlineStage.REMINDER_24H]
    assert due_24h[0].time_sensitive is True

    # 6 hours before 23:59:59 cutoff (April 10 18:00 Oslo): fires reminder_6h (Time-Sensitive).
    due_6h = deadline_rules.evaluate_due_for_frist(
        frist, ctx, now=datetime(2026, 4, 10, 18, 5, tzinfo=OSLO)
    )
    assert [item.stage for item in due_6h] == [deadline_rules.DeadlineStage.REMINDER_6H]
    assert due_6h[0].time_sensitive is True

    # Past midnight (April 11 00:05 Oslo): never fires.
    assert (
        deadline_rules.evaluate_due_for_frist(
            frist, ctx, now=datetime(2026, 4, 11, 0, 5, tzinfo=OSLO)
        )
        == []
    )


def test_delivered_legal_document_never_notifies_at_any_stage() -> None:
    frist = _mva_frist(done=True)
    ctx = _mva_ctx()
    for ts in (
        datetime(2026, 3, 2, 9, 15, tzinfo=OSLO),
        datetime(2026, 4, 3, 9, 15, tzinfo=OSLO),
        datetime(2026, 4, 9, 18, 15, tzinfo=OSLO),
        datetime(2026, 4, 10, 18, 15, tzinfo=OSLO),
    ):
        assert deadline_rules.evaluate_due_for_frist(frist, ctx, now=ts) == []


def test_aarsregnskap_waits_for_year_close_for_deliverable_but_keeps_deadline_reminders() -> None:
    frist = Frist(
        kind=Kind.ARSREGNSKAP,
        deadline=date(2026, 7, 31),
        label="Årsregnskapet for 2025",
        year=2025,
        recipient=Recipient.BRONNOYSUND,
        files_from_myntos=True,
        done=None,
    )
    unclosed = deadline_rules.CompanyDeadlineContext(
        company_id=42,
        wound_up_on=None,
        mva_period_types={},
        year_closed_at={},
        payroll_posted_at={},
    )
    # Year not closed -> no deliverable alert on Jan 2.
    assert (
        deadline_rules.evaluate_due_for_frist(
            frist, unclosed, now=datetime(2026, 1, 2, 9, 15, tzinfo=OSLO)
        )
        == []
    )
    # But 7d/24h/6h reminders still fire so the 31 July deadline is never missed.
    due_6h = deadline_rules.evaluate_due_for_frist(
        frist, unclosed, now=datetime(2026, 7, 31, 18, 15, tzinfo=OSLO)
    )
    assert [item.stage for item in due_6h] == [deadline_rules.DeadlineStage.REMINDER_6H]
    assert due_6h[0].time_sensitive is True

    # Once closed on March 10 14:00 Oslo, deliverable fires 24h later (March 11 14:00 Oslo).
    closed = deadline_rules.CompanyDeadlineContext(
        company_id=42,
        wound_up_on=None,
        mva_period_types={},
        year_closed_at={2025: datetime(2026, 3, 10, 14, 0, tzinfo=OSLO)},
        payroll_posted_at={},
    )
    assert (
        deadline_rules.evaluate_due_for_frist(
            frist, closed, now=datetime(2026, 3, 11, 13, 0, tzinfo=OSLO)
        )
        == []
    )
    due_after_close = deadline_rules.evaluate_due_for_frist(
        frist, closed, now=datetime(2026, 3, 11, 14, 15, tzinfo=OSLO)
    )
    assert [item.stage for item in due_after_close] == [deadline_rules.DeadlineStage.DELIVERABLE]


def test_amelding_uses_payroll_posted_at_for_deliverable_stage() -> None:
    frist = Frist(
        kind=Kind.A_MELDING,
        deadline=date(2026, 5, 5),
        label="A-melding for april 2026",
        year=2026,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=True,
        done=False,
        termin=4,
    )
    ctx = deadline_rules.CompanyDeadlineContext(
        company_id=42,
        wound_up_on=None,
        mva_period_types={},
        year_closed_at={},
        payroll_posted_at={(2026, 4): datetime(2026, 4, 20, 11, 0, tzinfo=OSLO)},
    )
    due = deadline_rules.evaluate_due_for_frist(
        frist, ctx, now=datetime(2026, 4, 21, 11, 15, tzinfo=OSLO)
    )
    assert [item.stage for item in due] == [deadline_rules.DeadlineStage.DELIVERABLE]


def test_payload_localization_and_transport_interruption_levels() -> None:
    frist = _mva_frist(done=False)
    now = datetime(2026, 4, 10, 18, 10, tzinfo=OSLO)
    due = deadline_rules.evaluate_due_for_frist(frist, _mva_ctx(), now=now)[0]

    nb_payload = deadline_rules.build_deadline_payload(
        due, language="nb", now=now, allow_time_sensitive=True
    )
    en_payload = deadline_rules.build_deadline_payload(
        due, language="en", now=now, allow_time_sensitive=True
    )
    muted_ts_payload = deadline_rules.build_deadline_payload(
        due, language="nb", now=now, allow_time_sensitive=False
    )

    assert "\u2014" not in nb_payload.title and "\u2014" not in nb_payload.body
    assert "6 timer" in nb_payload.title
    assert "6 hours" in en_payload.title
    assert nb_payload.time_sensitive is True
    assert muted_ts_payload.time_sensitive is False

    apns_urgent = transport.build_apns_body(nb_payload)
    assert apns_urgent["aps"]["interruption-level"] == "time-sensitive"
    apns_standard = transport.build_apns_body(muted_ts_payload)
    assert apns_standard["aps"]["interruption-level"] == "active"

    expo_urgent = transport.build_expo_body("ExponentPushToken[abc12345678]", nb_payload)
    assert expo_urgent["interruptionLevel"] == "time-sensitive"
    assert expo_urgent["channelId"] == "urgent_deadlines"


# ---------------------------------------------------------------------------
# API endpoints, device takeover, company isolation, dispatch & GDPR tests
# ---------------------------------------------------------------------------


def _org_id(reg: dict[str, object]) -> int:
    memberships = reg["memberships"]
    assert isinstance(memberships, list) and memberships
    first = memberships[0]
    assert isinstance(first, dict)
    return int(first["organization_id"])


def test_preferences_device_crud_isolation_and_agent_refusal(client: TestClient) -> None:
    reg_a = register(client, email="kari-push@example.no", full_name="Kari Push")
    company_a = create_company(client, _org_id(reg_a), name="Kari Push AS")
    company_a_id = int(company_a["id"])

    # Default preferences
    res = client.get("/api/v1/account/notifications/preferences")
    assert res.status_code == 200
    body = res.json()
    assert body["enabled"] is True
    assert body["deadlines"] is True
    assert body["incoming_invoices"] is True
    assert body["unpaid_invoices"] is True
    assert body["approvals"] is True
    assert body["time_sensitive_enabled"] is True
    assert body["muted_company_ids"] == []
    assert body["active_device_count"] == 0

    # Register an iOS push device
    reg = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-iphone-001",
            "platform": "ios",
            "device_name": "Kari sin iPhone",
            "expo_push_token": "ExponentPushToken[testtoken1234567890]",
            "native_push_token": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
            "apns_environment": "production",
            "app_version": "1.0.0",
        },
    )
    assert reg.status_code == 200
    dev_json = reg.json()
    assert dev_json["installation_id"] == "install-iphone-001"
    assert dev_json["platform"] == "ios"
    assert "expo_push_token" not in dev_json
    assert "native_push_token" not in dev_json

    # Listing devices never leaks raw tokens
    listed = client.get("/api/v1/account/notifications/devices")
    assert listed.status_code == 200
    assert len(listed.json()["devices"]) == 1
    assert "expo_push_token" not in listed.json()["devices"][0]

    # Test push endpoint delivers time-sensitive payload cleanly
    captured: list[PushPayload] = []

    async def fake_sender(
        _device: PushDevice, payload: PushPayload, _settings: Settings
    ) -> DeliveryOutcome:
        captured.append(payload)
        return DeliveryOutcome(sent=True, provider="test")

    transport.set_sender_override(fake_sender)
    try:
        test_res = write(
            client,
            "POST",
            "/api/v1/account/notifications/test",
            json={"time_sensitive": True},
        )
        assert test_res.status_code == 200
        assert test_res.json()["sent"] == 1
        assert len(captured) == 1
        assert captured[0].time_sensitive is True
    finally:
        transport.set_sender_override(None)

    # Updating preferences (deadlines only + muting own company)
    upd = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={
            "incoming_invoices": False,
            "unpaid_invoices": False,
            "approvals": False,
            "time_sensitive_enabled": True,
            "muted_company_ids": [company_a_id],
        },
    )
    assert upd.status_code == 200
    assert upd.json()["deadlines"] is True
    assert upd.json()["incoming_invoices"] is False
    assert upd.json()["muted_company_ids"] == [company_a_id]
    assert upd.json()["active_device_count"] == 1

    # Agent key cannot call account notification endpoints (403)
    key_headers = agent_header(client, company_a_id)
    assert (
        client.get("/api/v1/account/notifications/preferences", headers=key_headers).status_code
        == 403
    )

    # Second user registers and tries to mute User A's company -> 404 (no enumeration)
    write(client, "POST", "/api/v1/auth/logout")
    reg_b = register(client, email="ola-push@example.no", full_name="Ola Push")
    create_company(client, _org_id(reg_b), name="Ola Push AS")

    bad_mute = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={"muted_company_ids": [company_a_id]},
    )
    assert bad_mute.status_code == 404
    assert bad_mute.json()["code"] == "push_company_not_found"

    # Cross-account token takeover: User B registering same token detaches it from User A
    takeover = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-iphone-001",
            "platform": "ios",
            "expo_push_token": "ExponentPushToken[testtoken1234567890]",
        },
    )
    assert takeover.status_code == 200

    # Invalid token format -> 422 in nb and translated in en
    bad_tok = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-bad-002",
            "platform": "android",
            "expo_push_token": "not-a-valid-token",
        },
    )
    assert bad_tok.status_code == 422
    assert bad_tok.json()["code"] == "invalid_push_device"
    bad_tok_en = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        headers={"Accept-Language": "en"},
        json={
            "installation_id": "install-bad-002",
            "platform": "android",
            "expo_push_token": "not-a-valid-token",
        },
    )
    assert bad_tok_en.status_code == 422
    assert "Invalid Expo push token" in bad_tok_en.json()["detail"]

    # Unregister device (idempotent 204)
    rem = write(client, "DELETE", "/api/v1/account/notifications/devices/install-iphone-001")
    assert rem.status_code == 204
    rem_again = write(client, "DELETE", "/api/v1/account/notifications/devices/install-iphone-001")
    assert rem_again.status_code == 204

    # Log back in as User A and verify the stolen/reassigned token was detached
    write(client, "POST", "/api/v1/auth/logout")
    login_a = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari-push@example.no", "password": PASSWORD},
    )
    assert login_a.status_code == 200
    assert client.get("/api/v1/account/notifications/devices").json()["devices"] == []


def test_deadline_sweep_respects_delivery_status_roles_and_dedupe(
    client: TestClient, database_url: str
) -> None:
    reg_a = register(client, email="owner-sweep@example.no", full_name="Owner Sweep")
    user_a_id = int(reg_a["user"]["id"])
    company_a = create_company(client, _org_id(reg_a), name="Sweep AS")
    company_id = int(company_a["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_emp = register(client, email="ansatt-sweep@example.no", full_name="Ansatt Sweep")
    employee_id = int(reg_emp["user"]["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                company = await db.get(Company, company_id)
                assert company is not None
                company.vat_registered = True
                company.vat_registered_from = date(2026, 1, 1)
                company.vat_period_type = PeriodType.TO_MAANEDER.value
                fy = await db.scalar(
                    select(FinancialYear).where(
                        FinancialYear.company_id == company_id, FinancialYear.year == 2026
                    )
                )
                if fy is None:
                    db.add(
                        FinancialYear(
                            company_id=company_id,
                            year=2026,
                            start_date=date(2026, 1, 1),
                            end_date=date(2026, 12, 31),
                        )
                    )
                # Add second user as ANSATT (employee) - must NEVER get company accounting pushes.
                db.add(
                    CompanyMembership(
                        company_id=company_id,
                        user_id=employee_id,
                        role=OrganizationRole.EMPLOYEE.value,
                    )
                )
                user_a = await db.get(User, user_a_id)
                user_emp = await db.get(User, employee_id)
                assert user_a is not None and user_emp is not None
                await notifications_service.register_device(
                    db,
                    user_a,
                    installation_id="install-owner-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[ownerDeviceToken111]",
                )
                await notifications_service.register_device(
                    db,
                    user_emp,
                    installation_id="install-emp-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[empDeviceToken22222]",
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
                    # 24h before 1. termin 2026 MVA deadline (April 9 18:10 Oslo).
                    t_24h = datetime(2026, 4, 9, 18, 10, tzinfo=OSLO)
                    summary1 = await notifications_service.sweep_deadlines(db, now=t_24h)
                    await db.commit()
                    assert summary1.notifications_sent == 1
                    assert len(sent_payloads) == 1
                    assert sent_payloads[0][0] == user_a_id
                    assert sent_payloads[0][1].time_sensitive is True
                    assert sent_payloads[0][1].event_type == "deadline_reminder_24h"

                    # Repeat sweep in same window deduplicates (0 new pushes).
                    summary_dup = await notifications_service.sweep_deadlines(
                        db, now=t_24h + timedelta(minutes=15)
                    )
                    await db.commit()
                    assert summary_dup.notifications_sent == 0
                    assert len(sent_payloads) == 1

                    # Mark MVA 1. termin 2026 as delivered -> 6h-before alert must NOT fire.
                    db.add(
                        MvaFiling(
                            company_id=company_id,
                            year=2026,
                            period_type=PeriodType.TO_MAANEDER.value,
                            period_index=1,
                            category="alminnelig",
                            status=FilingStatus.MOTTATT.value,
                            reference="00000000-0000-4000-8000-000000000001",
                            melding_xml="<mva/>",
                            content_hash="0" * 64,
                            fastsatt_merverdiavgift=Decimal("0.00"),
                            lines=[],
                            validation_status="validertOK",
                            validation_xml="<ok/>",
                        )
                    )
                    await db.commit()

                    t_6h = datetime(2026, 4, 10, 18, 10, tzinfo=OSLO)
                    summary_after_filed = await notifications_service.sweep_deadlines(db, now=t_6h)
                    await db.commit()
                    assert summary_after_filed.notifications_sent == 0
                    assert len(sent_payloads) == 1
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_incoming_invoice_notification_category_and_invalid_token_deactivation(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="inv-push@example.no", full_name="Inv Push")
    user_id = int(reg["user"]["id"])
    company_id = int(create_company(client, _org_id(reg), name="Inv Push AS")["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                dev = await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-inv-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[invoiceDevice12345]",
                )
                await db.commit()

                received: list[PushPayload] = []

                async def fake_sender(
                    _device: PushDevice, payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    received.append(payload)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(fake_sender)
                try:
                    sent = await notifications_service.notify_incoming_invoice(
                        db, company_id=company_id, channel="ehf", document_id=77
                    )
                    await db.commit()
                    assert sent == 1
                    assert len(received) == 1
                    assert received[0].data["route"] == "/innkommende/ehf/77"
                    assert received[0].time_sensitive is False

                    # Disabling incoming_invoices suppresses subsequent invoice notifications.
                    await notifications_service.update_preferences(
                        db, user, incoming_invoices=False
                    )
                    await db.commit()
                    sent2 = await notifications_service.notify_incoming_invoice(
                        db, company_id=company_id, channel="ehf", document_id=78
                    )
                    assert sent2 == 0
                    assert len(received) == 1
                finally:
                    transport.set_sender_override(None)

                # Re-enable and simulate DeviceNotRegistered -> deactivates PushDevice.
                await notifications_service.update_preferences(db, user, incoming_invoices=True)
                await db.commit()

                async def invalid_sender(
                    _device: PushDevice, _payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    return DeliveryOutcome(
                        sent=False,
                        invalid_token=True,
                        provider="expo",
                        error="DeviceNotRegistered",
                    )

                transport.set_sender_override(invalid_sender)
                try:
                    sent3 = await notifications_service.notify_incoming_invoice(
                        db, company_id=company_id, channel="email", document_id=79
                    )
                    await db.commit()
                    assert sent3 == 0
                    await db.refresh(dev)
                    assert dev.is_active is False
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_gdpr_erasure_removes_all_push_tables(client: TestClient, database_url: str) -> None:
    reg = register(client, email="gdpr-push@example.no", full_name="GDPR Push")
    user_id = int(reg["user"]["id"])
    company_id = int(create_company(client, _org_id(reg), name="GDPR Push AS")["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-gdpr-01",
                    platform=PushPlatform.ANDROID,
                    expo_push_token="ExponentPushToken[gdprDeleteToken1234]",
                )
                await notifications_service.update_preferences(
                    db, user, deadlines=False, muted_company_ids=[company_id]
                )
                db.add(
                    NotificationDeliveryLog(
                        dedupe_key=f"user:{user_id}:test:gdpr",
                        user_id=user_id,
                        company_id=company_id,
                        category="deadlines",
                        event_type="deadline_reminder_7d",
                        status="sent",
                    )
                )
                await db.commit()

                await erasure.erase_account(db, user)
                await db.commit()

                assert (
                    await db.scalar(select(PushDevice).where(PushDevice.user_id == user_id)) is None
                )
                assert (
                    await db.scalar(
                        select(NotificationPreference).where(
                            NotificationPreference.user_id == user_id
                        )
                    )
                    is None
                )
                assert (
                    await db.scalar(
                        select(NotificationCompanyMute).where(
                            NotificationCompanyMute.user_id == user_id
                        )
                    )
                    is None
                )
                assert (
                    await db.scalar(
                        select(NotificationDeliveryLog).where(
                            NotificationDeliveryLog.user_id == user_id
                        )
                    )
                    is None
                )
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_ansatt_employee_never_sees_psd2_company_ids_in_notification_prefs(
    client: TestClient, database_url: str
) -> None:
    """M-2: An `ansatt` employee cannot learn whether a company has active PSD2 consents."""
    from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus
    from tests.conftest import join_company

    reg = register(client, email="owner-notif-psd2@example.no", full_name="Owner Notif")
    company = create_company(client, _org_id(reg), name="PSD2 Notif AS")
    cid = int(company["id"])

    async def _seed_consent() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                db.add(
                    BankConsent(
                        company_id=cid,
                        provider="ztl",
                        external_consent_id=f"c-notif-{cid}",
                        status=BankConsentStatus.AKTIV.value,
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_seed_consent())

    # Owner (has LEDGER_READ) sees active PSD2 company id.
    owner_prefs = client.get("/api/v1/account/notifications/preferences")
    assert owner_prefs.status_code == 200, owner_prefs.text
    assert owner_prefs.json()["has_active_psd2"] is True
    assert cid in owner_prefs.json()["psd2_company_ids"]

    # Ansatt employee (zero books wall, no LEDGER_READ) MUST NOT see PSD2 metadata.
    join_company(client, cid, email="emp-notif-psd2@example.no", role="ansatt")
    emp_prefs = client.get("/api/v1/account/notifications/preferences")
    assert emp_prefs.status_code == 200, emp_prefs.text
    assert emp_prefs.json()["has_active_psd2"] is False
    assert emp_prefs.json()["psd2_company_ids"] == []


def test_register_device_recovers_from_concurrent_unique_insert_race(
    client: TestClient, database_url: str
) -> None:
    """Concurrent PUT /account/notifications/devices on the same installation_id must upsert."""
    reg_a = register(client, email="race-a@example.no", full_name="Race A")
    user_a_id = int(reg_a["user"]["id"])
    write(client, "POST", "/api/v1/auth/logout")
    reg_b = register(client, email="race-b@example.no", full_name="Race B")
    user_b_id = int(reg_b["user"]["id"])

    shared_native = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"
    winner_expo = "ExponentPushToken[winnerExpoTok1234]"

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            # Seed User A holding the shared native token and User B's winning
            # concurrent row that committed right after our initial SELECT.
            async with sessions() as seed_db:
                seed_db.add(
                    PushDevice(
                        user_id=user_a_id,
                        installation_id="install-old-user-a",
                        platform=PushPlatform.IOS.value,
                        device_name="Old A Phone",
                        native_push_token=shared_native,
                    )
                )
                seed_db.add(
                    PushDevice(
                        user_id=user_b_id,
                        installation_id="install-race-001",
                        platform=PushPlatform.IOS.value,
                        device_name="Winner iPhone",
                        expo_push_token=winner_expo,
                        native_push_token=None,
                    )
                )
                await seed_db.commit()

            async with sessions() as db:
                user_b = await db.get(User, user_b_id)
                assert user_b is not None

                # Simulate the exact TOCTOU window: first PushDevice SELECT sees
                # None, forcing INSERT into uq_push_device_user_install to hit
                # IntegrityError and recover inside a savepoint.
                orig_scalar = db.scalar
                device_selects = 0

                async def raced_scalar(statement: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal device_selects
                    if "FROM push_device" in str(statement):
                        device_selects += 1
                        if device_selects == 1:
                            return None
                    return await orig_scalar(statement, *args, **kwargs)

                db.scalar = raced_scalar  # type: ignore[method-assign]

                device = await notifications_service.register_device(
                    db,
                    user_b,
                    installation_id="install-race-001",
                    platform=PushPlatform.IOS,
                    device_name="Updated iPhone",
                    expo_push_token=None,
                    native_push_token=shared_native,
                    app_version="2.2.1",
                )
                await db.commit()

                assert device_selects == 2
                assert device.user_id == user_b_id
                assert device.installation_id == "install-race-001"
                assert device.device_name == "Updated iPhone"
                assert device.expo_push_token == winner_expo
                assert device.native_push_token == shared_native
                assert device.app_version == "2.2.1"

            async with sessions() as verify_db:
                b_devices = list(
                    await verify_db.scalars(
                        select(PushDevice).where(PushDevice.user_id == user_b_id)
                    )
                )
                assert len(b_devices) == 1
                assert b_devices[0].expo_push_token == winner_expo
                assert b_devices[0].native_push_token == shared_native
                assert b_devices[0].device_name == "Updated iPhone"

                # Outer DELETE detaching User A's token survived the savepoint rollback.
                a_devices = list(
                    await verify_db.scalars(
                        select(PushDevice).where(PushDevice.user_id == user_a_id)
                    )
                )
                assert a_devices == []
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_register_device_reraises_non_race_integrity_error(
    client: TestClient, database_url: str
) -> None:
    """Genuine non-race IntegrityError (e.g. missing user FK) must not be swallowed."""
    register(client, email="fk-check@example.no", full_name="FK Check")

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                await db.execute(text("PRAGMA foreign_keys = ON"))
                ghost = User(
                    id=999_999_999,
                    email="ghost@example.no",
                    full_name="Ghost",
                )
                with pytest.raises(IntegrityError):
                    await notifications_service.register_device(
                        db,
                        ghost,
                        installation_id="install-ghost-001",
                        platform=PushPlatform.IOS,
                        expo_push_token="ExponentPushToken[ghostToken123456]",
                    )
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_update_preferences_recovers_from_concurrent_insert_and_mute_races(
    client: TestClient, database_url: str
) -> None:
    """Concurrent first-time PATCH on preferences and company mutes must merge cleanly."""
    reg = register(client, email="prefs-race@example.no", full_name="Prefs Race")
    user_id = int(reg["user"]["id"])
    company = create_company(client, _org_id(reg), name="Prefs Race AS")
    company_id = int(company["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            # Seed the winning concurrent preference + company mute rows.
            async with sessions() as seed_db:
                seed_db.add(
                    NotificationPreference(
                        user_id=user_id,
                        incoming_invoices=False,
                    )
                )
                seed_db.add(
                    NotificationCompanyMute(
                        user_id=user_id,
                        company_id=company_id,
                    )
                )
                await seed_db.commit()

            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None

                orig_scalar = db.scalar
                orig_scalars = db.scalars
                pref_selects = 0
                mute_list_selects = 0

                async def raced_scalar(statement: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal pref_selects
                    if "FROM notification_preference" in str(statement):
                        pref_selects += 1
                        if pref_selects == 1:
                            return None
                    return await orig_scalar(statement, *args, **kwargs)

                async def raced_scalars(statement: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal mute_list_selects
                    if "FROM notification_company_mute" in str(statement):
                        mute_list_selects += 1
                        if mute_list_selects == 1:
                            return []
                    return await orig_scalars(statement, *args, **kwargs)

                db.scalar = raced_scalar  # type: ignore[method-assign]
                db.scalars = raced_scalars  # type: ignore[method-assign]

                snap = await notifications_service.update_preferences(
                    db,
                    user,
                    deadlines=False,
                    muted_company_ids=[company_id],
                )
                await db.commit()

                assert pref_selects >= 2
                assert mute_list_selects >= 2
                # Winning request's incoming_invoices=False AND this request's deadlines=False.
                assert snap.incoming_invoices is False
                assert snap.deadlines is False
                assert snap.muted_company_ids == [company_id]

            async with sessions() as verify_db:
                prefs_rows = list(
                    await verify_db.scalars(
                        select(NotificationPreference).where(
                            NotificationPreference.user_id == user_id
                        )
                    )
                )
                assert len(prefs_rows) == 1
                assert prefs_rows[0].incoming_invoices is False
                assert prefs_rows[0].deadlines is False

                mute_rows = list(
                    await verify_db.scalars(
                        select(NotificationCompanyMute).where(
                            NotificationCompanyMute.user_id == user_id
                        )
                    )
                )
                assert len(mute_rows) == 1
                assert mute_rows[0].company_id == company_id
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_register_device_skips_redundant_writes_when_unchanged(
    client: TestClient, database_url: str
) -> None:
    """Identical active device re-registrations within 5 min must not issue DB writes."""
    from myntos.core.clock import as_utc

    reg = register(client, email="noop-push@example.no", full_name="Noop Push")
    user_id = int(reg["user"]["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                first = await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-noop-001",
                    platform=PushPlatform.IOS,
                    device_name="Kari sin iPhone",
                    expo_push_token="ExponentPushToken[noopToken123456789]",
                    native_push_token="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
                    app_version="2.2.1",
                )
                await db.commit()
                first_seen = as_utc(first.last_seen_at)
                first_updated = as_utc(first.updated_at)

            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                executed_writes = 0
                orig_execute = db.execute

                async def spy_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal executed_writes
                    sql = str(statement).lstrip().upper()
                    if sql.startswith(("DELETE", "UPDATE", "INSERT")):
                        executed_writes += 1
                    return await orig_execute(statement, *args, **kwargs)

                db.execute = spy_execute  # type: ignore[method-assign]

                second = await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-noop-001",
                    platform=PushPlatform.IOS,
                    device_name="Kari sin iPhone",
                    expo_push_token="ExponentPushToken[noopToken123456789]",
                    native_push_token="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
                    app_version="2.2.1",
                )
                assert executed_writes == 0
                assert not db.dirty
                assert as_utc(second.last_seen_at) == first_seen
                assert as_utc(second.updated_at) == first_updated

                # Rotating a token DOES write and update the row.
                third = await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-noop-001",
                    platform=PushPlatform.IOS,
                    device_name="Kari sin iPhone",
                    expo_push_token="ExponentPushToken[rotatedToken987654]",
                    native_push_token="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
                    app_version="2.2.1",
                )
                assert executed_writes == 1
                assert third.expo_push_token == "ExponentPushToken[rotatedToken987654]"
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_put_push_device_rate_limits_before_db_session(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looping PUT /account/notifications/devices must shed load with 429 before DB auth."""
    from myntos.api import deps as api_deps
    from myntos.core.config import get_settings

    register(client, email="storm-push@example.no", full_name="Storm Push")
    payload = {
        "installation_id": "install-storm-001",
        "platform": "ios",
        "device_name": "Looping iPhone",
        "expo_push_token": "ExponentPushToken[stormToken12345678]",
        "native_push_token": "f1e2d3c4b5a6f1e2d3c4b5a6f1e2d3c4",
        "apns_environment": "production",
        "app_version": "2.2.1",
    }

    limit = get_settings().push_device_register_max_per_minute
    for _ in range(limit):
        ok = write(client, "PUT", "/api/v1/account/notifications/devices", json=payload)
        assert ok.status_code == 200, ok.text

    # Once rate-limited, the route MUST reject with 429 before resolve_session touches DB.
    async def fail_if_db_auth_called(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("resolve_session must not be called once rate-limited")

    monkeypatch.setattr(api_deps, "resolve_session", fail_if_db_auth_called)

    throttled = write(client, "PUT", "/api/v1/account/notifications/devices", json=payload)
    assert throttled.status_code == 429
    assert throttled.json()["code"] == "push_device_rate_limited"
    retry_after = int(throttled.headers["Retry-After"])
    assert 1 <= retry_after <= 60

    throttled_en = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        headers={"Accept-Language": "en"},
        json=payload,
    )
    assert throttled_en.status_code == 429
    assert "Too many push device registration requests" in throttled_en.json()["detail"]


def test_deadline_sweep_commits_per_company_so_mid_sweep_failure_never_duplicates(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If company #2 fails mid-sweep, company #1's delivery log stays committed (no resend)."""
    reg = register(client, email="multi-sweep@example.no", full_name="Multi Sweep")
    user_id = int(reg["user"]["id"])
    org_id = _org_id(reg)
    company_a = int(create_company(client, org_id, orgnr="910000004", name="Selskap A AS")["id"])
    company_b = int(create_company(client, org_id, orgnr="910000012", name="Selskap B AS")["id"])
    assert company_a < company_b

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-multi-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[multiCompanyToken1234]",
                )
                await db.commit()

            sent_companies: list[int] = []
            should_fail_b = [True]
            orig_dispatch = notifications_service.dispatch_to_recipient

            async def flaky_dispatch(
                db: Any,
                *,
                company_id: int | None,
                **kwargs: Any,
            ) -> Any:
                if company_id == company_b and should_fail_b[0]:
                    raise RuntimeError("simulated mid-sweep crash on company B")
                return await orig_dispatch(db, company_id=company_id, **kwargs)

            async def fake_sender(
                _device: PushDevice, payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                sent_companies.append(int(payload.data["company_id"]))
                return DeliveryOutcome(sent=True, provider="test")

            monkeypatch.setattr(notifications_service, "dispatch_to_recipient", flaky_dispatch)
            transport.set_sender_override(fake_sender)
            try:
                t_24h = datetime(2026, 4, 9, 18, 10, tzinfo=OSLO)
                # First sweep: company A succeeds and commits; company B crashes and rolls back.
                async with sessions() as db:
                    s1 = await notifications_service.sweep_deadlines(db, now=t_24h)
                    assert s1.notifications_sent == 1
                    assert s1.notifications_failed >= 1
                assert sent_companies == [company_a]

                # Second sweep 30 minutes later after company B recovers: company A MUST NOT
                # receive a duplicate push, while company B now receives its first push.
                should_fail_b[0] = False
                async with sessions() as db:
                    s2 = await notifications_service.sweep_deadlines(
                        db, now=t_24h + timedelta(minutes=30)
                    )
                    assert s2.notifications_sent == 1
                assert sent_companies == [company_a, company_b]
            finally:
                transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())
