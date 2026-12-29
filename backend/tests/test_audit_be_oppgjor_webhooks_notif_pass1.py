"""Pass-1 deep audit regression tests for oppgjor, webhooks, notifications, and meldinger."""

from __future__ import annotations

import asyncio
import ipaddress
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.service import Frist
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.chart import OPPGJOR_JOURNAL_ID
from myntos.domain.ledger.models import Company, Journal
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications import email_reminders, psd2_unpaid, transport
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.models import (
    ApnsEnvironment,
    NotificationCategory,
    NotificationDeliveryLog,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from myntos.domain.oppgjor.common import ensure_oppgjor_journal
from myntos.domain.oppgjor.parsers import PaymentProvider, SettlementRowKind, parse_settlement_csv
from myntos.domain.webhooks import crypto as webhook_crypto
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.models import WebhookDelivery
from myntos.domain.webhooks.ssrf import (
    build_ssrf_transport,
    is_blocked_ip,
    validate_webhook_url,
)
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

OSLO = ZoneInfo("Europe/Oslo")


def _session_factory(
    database_url: str, *, expire_on_commit: bool = False
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=expire_on_commit)


def _org_id(reg: dict[str, object]) -> int:
    memberships = reg["memberships"]
    assert isinstance(memberships, list) and memberships
    first = memberships[0]
    assert isinstance(first, dict)
    return int(first["organization_id"])


def _set_webhook_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    return key


# ---------------------------------------------------------------------------
# 1. Webhooks SSRF, signature, and lifecycle safety
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ip_text",
    [
        "2001:4860:4860::8888%eth0",
        "2001:4860:4860::8888%wg0",
        "fe80::1%eth0",
        "64:ff9b::127.0.0.1",
        "64:ff9b::169.254.169.254",
        "64:ff9b:1::10.0.0.1",
    ],
)
def test_ssrf_blocks_ipv6_zone_ids_and_nat64_prefixes(ip_text: str) -> None:
    assert is_blocked_ip(ipaddress.ip_address(ip_text)) is True


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://[2001:4860:4860::8888%eth0]/hook",
        "https://[2001:4860:4860::8888%25eth0]/hook",
        "https://127.0.0.1\\foo/",
        "https://127.0.0.1\\.example.com/",
        "https://foo.localhost%2e/hook",
        "https://127.0.0.1%2e/hook",
        "https://localhost%00.example.com/hook",
        "https://bad_host.example.com/hook",
    ],
)
def test_validate_webhook_url_rejects_zone_ids_backslashes_and_percent_hosts(bad_url: str) -> None:
    with pytest.raises(InvalidWebhookUrlError):
        validate_webhook_url(bad_url)


@pytest.mark.parametrize(
    "good_url",
    [
        "https://hooks.example.com:443/myntos",
        "https://hooks.example.com:8443/myntos",
        "https://[2001:4860:4860:0000::8888]/hook",
    ],
)
def test_validate_webhook_url_accepts_default_port_and_public_ipv6(good_url: str) -> None:
    assert validate_webhook_url(good_url) == good_url


@pytest.mark.asyncio
async def test_ssrf_transport_rejects_percent_zone_host_before_tcp_connect() -> None:
    transport_obj = build_ssrf_transport()
    async with httpx.AsyncClient(transport=transport_obj, timeout=1.0) as client:
        with pytest.raises(InvalidWebhookUrlError):
            await client.get("https://[2001:4860:4860::8888%25eth0]/hook")


def test_webhook_compute_signature_accepts_bytes_and_str_identically() -> None:
    sig_str = webhook_crypto.compute_signature("whsec_testsecret", 1700000000, '{"a":1}')
    sig_bytes = webhook_crypto.compute_signature("whsec_testsecret", 1700000000, b'{"a":1}')
    assert sig_str == sig_bytes
    assert webhook_crypto.verify_signature("whsec_testsecret", 1700000000, b'{"a":1}', sig_str)


@pytest.mark.asyncio
async def test_webhook_dispatch_and_claim_skip_closed_and_test_companies(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_webhook_key(monkeypatch)
    reg = register(client, email="wh-closed@example.no", full_name="Closed WH")
    company = create_company(client, _org_id(reg), name="Closed WH AS")
    cid = int(company["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "ERP",
            "url": "https://hooks.example.com/closed-check",
            "events": ["faktura.utstedt"],
        },
    )
    assert created.status_code == 201, created.text

    app = cast(FastAPI, client.app)
    sessions_factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[
        get_import_sessions
    ]()

    # Queue one delivery while open, then mark company closed before background worker runs.
    async with sessions_factory() as db:
        queued = await webhook_service.dispatch_event(
            db,
            company_id=cid,
            event_type="faktura.utstedt",
            resource_type="sales_document",
            resource_id=1,
            deliver_now=False,
        )
        assert len(queued) == 1
        delivery_id = queued[0].id
        co = await db.get(Company, cid)
        assert co is not None
        co.closed_at = utc_now()
        await db.commit()

        # New dispatches for closed company produce zero delivery rows.
        after_close = await webhook_service.dispatch_event(
            db,
            company_id=cid,
            event_type="faktura.utstedt",
            resource_type="sales_document",
            resource_id=2,
            deliver_now=False,
        )
        assert after_close == []

    called = False

    def fail_if_called(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    await webhook_service.deliver_queued_by_ids(
        sessions_factory,
        [delivery_id],
        transport=httpx.MockTransport(fail_if_called),
    )
    assert called is False
    async with sessions_factory() as db:
        row = await db.get(WebhookDelivery, delivery_id)
        assert row is not None
        assert row.status == "failed"
        assert row.error_code == "endpoint_inactive"


# ---------------------------------------------------------------------------
# 2. Oppgjor Decimal bounds, concurrent journal creation, and CSV parsing
# ---------------------------------------------------------------------------


def test_oppgjor_extreme_decimals_return_422_not_500(client: TestClient) -> None:
    reg = register(client, email="oppgjor-dec@example.no", full_name="Decimal Oppgjor")
    company = create_company(client, _org_id(reg), name="Decimal Oppgjor AS")
    cid = int(company["id"])

    # Huge Z-report amounts (1e27 and 1e16) must return 422 invalid_amount, never 500.
    for huge in ("1e27", "1e16"):
        res_z = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
            json={
                "settlement_date": "2026-02-10",
                "sales_lines": [{"tax_code": "3", "gross_amount": huge}],
                "payment_lines": [{"method": "kontant", "amount": huge}],
            },
        )
        assert res_z.status_code == 422, res_z.text
        assert res_z.json()["code"] == "invalid_amount"

    # Huge variance_tolerance (0E+50 / 1e27) also returns 422.
    res_tol = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
        json={
            "settlement_date": "2026-02-10",
            "sales_lines": [{"tax_code": "3", "gross_amount": "100.00"}],
            "payment_lines": [{"method": "kontant", "amount": "100.00"}],
            "variance_tolerance": "1e27",
        },
    )
    assert res_tol.status_code == 422, res_tol.text
    assert res_tol.json()["code"] == "invalid_amount"

    # Huge settlement fees / gross_sales return 422 invalid_amount.
    res_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "vipps",
            "settlement_reference": "V-HUGE",
            "settlement_date": "2026-02-10",
            "gross_sales": "1000.00",
            "refunds": "0.00",
            "fees": "1e27",
            "tax_code": "3",
        },
    )
    assert res_fee.status_code == 422, res_fee.text
    assert res_fee.json()["code"] == "invalid_amount"


def test_ensure_oppgjor_journal_recovers_from_concurrent_integrity_error(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = register(client, email="oppgjor-race@example.no", full_name="Journal Race")
    cid = int(create_company(client, _org_id(reg), name="Journal Race AS")["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            # Seed the winning concurrent BILAG journal first.
            async with sessions() as seed_db:
                seed_db.add(
                    Journal(
                        company_id=cid,
                        journal_id=OPPGJOR_JOURNAL_ID,
                        description="Bilag",
                        journal_type="diverse",
                    )
                )
                await seed_db.commit()

            async with sessions() as db:
                company = await db.get(Company, cid)
                assert company is not None

                orig_scalar = db.scalar
                journal_selects = 0

                async def raced_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal journal_selects
                    if "FROM journal" in str(stmt):
                        journal_selects += 1
                        if journal_selects == 1:
                            return None
                    return await orig_scalar(stmt, *args, **kwargs)

                monkeypatch.setattr(db, "scalar", raced_scalar)

                journal = await ensure_oppgjor_journal(db, company)
                assert journal_selects == 2
                assert journal.journal_id == OPPGJOR_JOURNAL_ID
                assert journal.company_id == cid
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_settlement_csv_negative_sale_rows_blank_net_and_shopify_payout_failure() -> None:
    # 1. Negative-amount row tagged "Sale" in Vipps must classify as REFUND, never add revenue.
    vipps_neg_sale = (
        b"SettlementDate;SettlementId;TransactionType;Amount;Fee;NetAmount;Currency\n"
        b"14.01.2026;V-NEG;Sale;1000,00;20,00;980,00;NOK\n"
        b"14.01.2026;V-NEG;Sale;-250,00;0,00;-250,00;NOK\n"
    )
    parsed = parse_settlement_csv(vipps_neg_sale, provider="vipps")
    assert parsed.gross_sales == Decimal("1000.00")
    assert parsed.refunds == Decimal("250.00")
    assert parsed.net_payout == Decimal("730.00")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.rows[1].kind is SettlementRowKind.REFUND

    # 2. CSV with a Net column header whose cells are all blank must not emit bogus 0.00 avvik.
    vipps_blank_net = (
        b"SettlementDate;SettlementId;TransactionType;Amount;Fee;NetAmount;Currency\n"
        b"14.01.2026;V-BLANK;Sale;500,00;10,00;;NOK\n"
    )
    parsed_blank = parse_settlement_csv(vipps_blank_net, provider="vipps")
    assert parsed_blank.reported_net_payout is None
    assert parsed_blank.discrepancy == Decimal("0.00")
    assert parsed_blank.warnings == ()

    # 3. Shopify payout_failure must offset a prior payout rather than doubling it.
    shopify_fail = (
        b"Transaction Date,Type,Order,Card Brand,Payout Status,Payout Date,"
        b"Amount,Fee,Net,Currency,Payout ID\n"
        b"2026-04-01,charge,#1,visa,paid,2026-04-04,1000.00,25.00,975.00,NOK,SHP-FAIL\n"
        b"2026-04-04,payout,,visa,paid,2026-04-04,975.00,0.00,975.00,NOK,SHP-FAIL\n"
        b"2026-04-04,payout_failure,,visa,paid,2026-04-04,975.00,0.00,975.00,NOK,SHP-FAIL\n"
        b"2026-04-05,payout,,visa,paid,2026-04-05,975.00,0.00,975.00,NOK,SHP-FAIL\n"
    )
    parsed_shop = parse_settlement_csv(shopify_fail, provider="shopify")
    assert parsed_shop.provider is PaymentProvider.SHOPIFY
    assert parsed_shop.reported_net_payout == Decimal("975.00")
    assert parsed_shop.discrepancy == Decimal("0.00")


# ---------------------------------------------------------------------------
# 3. Notifications: token isolation, APNs cache, dispatch safety, ORM snapshots
# ---------------------------------------------------------------------------


def test_reinstall_same_user_detaches_duplicate_token_and_validates_ios_hex(
    client: TestClient,
) -> None:
    register(client, email="reinstall-push@example.no", full_name="Reinstall Push")

    # Non-hex native_push_token rejected for iOS at registration time (422).
    bad_ios = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-ios-bad-01",
            "platform": "ios",
            "native_push_token": "not-hex-token-1234567890",
        },
    )
    assert bad_ios.status_code == 422
    assert bad_ios.json()["code"] == "invalid_push_device"

    # Non-hex FCM native token still accepted for Android.
    ok_android = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-and-001",
            "platform": "android",
            "native_push_token": "fcm_token:APA91bFakeAndroidToken12345",
        },
    )
    assert ok_android.status_code == 200, ok_android.text

    # Reinstalling app on same user with new installation_id + same APNs token detaches old row.
    same_apns = "abcdef0123456789abcdef0123456789"
    first = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-ios-old-01",
            "platform": "ios",
            "native_push_token": same_apns,
        },
    )
    assert first.status_code == 200, first.text

    second = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-ios-new-02",
            "platform": "ios",
            "native_push_token": same_apns,
        },
    )
    assert second.status_code == 200, second.text

    listed = client.get("/api/v1/account/notifications/devices").json()["devices"]
    ios_installs = [d["installation_id"] for d in listed if d["platform"] == "ios"]
    assert ios_installs == ["install-ios-new-02"]


def test_dispatch_token_rotation_race_and_aborted_send_cleanup(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="rot-race@example.no", full_name="Rot Race")
    user_id = int(reg["user"]["id"])
    company_id = int(create_company(client, _org_id(reg), name="Rot Race AS")["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                dev = await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-rot-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[oldTokenBeforeRot]",
                )
                await db.commit()
                dev_id = dev.id

            # 1. During slow HTTP send returning DeviceNotRegistered for old token,
            #    the phone rotates to a new token -> device MUST stay active!
            async def slow_invalid_sender(
                _device: PushDevice, _payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                async with sessions() as concurrent_db:
                    u = await concurrent_db.get(User, user_id)
                    assert u is not None
                    await notifications_service.register_device(
                        concurrent_db,
                        u,
                        installation_id="install-rot-01",
                        platform=PushPlatform.IOS,
                        expo_push_token="ExponentPushToken[freshRotatedTok12]",
                    )
                    await concurrent_db.commit()
                return DeliveryOutcome(
                    sent=False,
                    invalid_token=True,
                    provider="expo",
                    error="DeviceNotRegistered",
                )

            transport.set_sender_override(slow_invalid_sender)
            try:
                async with sessions() as db:
                    await notifications_service.notify_incoming_invoice(
                        db, company_id=company_id, channel="ehf", document_id=501
                    )
                    await db.commit()
            finally:
                transport.set_sender_override(None)

            async with sessions() as verify_db:
                row = await verify_db.get(PushDevice, dev_id)
                assert row is not None
                assert row.is_active is True
                assert row.expo_push_token == "ExponentPushToken[freshRotatedTok12]"

            # 2. If send_to_device raises unexpectedly before any send succeeds,
            #    the claimed dedupe log row MUST be removed so retry succeeds later.
            async def crashing_sender(
                _device: PushDevice, _payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                raise RuntimeError("unexpected transport crash")

            transport.set_sender_override(crashing_sender)
            try:
                async with sessions() as db:
                    with pytest.raises(RuntimeError, match="unexpected transport crash"):
                        await notifications_service.notify_incoming_invoice(
                            db, company_id=company_id, channel="ehf", document_id=502
                        )
            finally:
                transport.set_sender_override(None)

            async with sessions() as verify_db:
                leftover = await verify_db.scalar(
                    select(NotificationDeliveryLog).where(
                        NotificationDeliveryLog.dedupe_key
                        == f"user:{user_id}:incoming:{company_id}:ehf:502"
                    )
                )
                assert leftover is None
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_multi_recipient_dispatch_survives_expire_on_commit_true(
    client: TestClient, database_url: str
) -> None:
    reg1 = register(client, email="multi1@example.no", full_name="Multi One")
    u1_id = int(reg1["user"]["id"])
    company_id = int(create_company(client, _org_id(reg1), name="Multi Recip AS")["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg2 = register(client, email="multi2@example.no", full_name="Multi Two")
    u2_id = int(reg2["user"]["id"])

    async def _run() -> None:
        # Deliberately use expire_on_commit=True to verify zero MissingGreenlet crashes.
        engine, sessions = _session_factory(database_url, expire_on_commit=True)
        try:
            async with sessions() as db:
                db.add(
                    CompanyMembership(
                        company_id=company_id,
                        user_id=u2_id,
                        role=OrganizationRole.ADMIN.value,
                    )
                )
                u1 = await db.get(User, u1_id)
                u2 = await db.get(User, u2_id)
                assert u1 is not None and u2 is not None
                await notifications_service.register_device(
                    db,
                    u1,
                    installation_id="install-m1-001",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[multiRecipTok0001]",
                )
                await notifications_service.register_device(
                    db,
                    u2,
                    installation_id="install-m2-001",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[multiRecipTok0002]",
                )
                await db.commit()

            delivered_to: list[int] = []

            async def ok_sender(
                device: PushDevice, _payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                delivered_to.append(device.user_id)
                return DeliveryOutcome(sent=True, provider="test")

            transport.set_sender_override(ok_sender)
            try:
                async with sessions() as db:
                    sent = await notifications_service.notify_incoming_invoice(
                        db, company_id=company_id, channel="ehf", document_id=777
                    )
                    assert sent == 2
                assert set(delivered_to) == {u1_id, u2_id}
            finally:
                transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_apns_jwt_cache_evicts_on_expired_provider_token_and_key_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _gen_pem() -> bytes:
        key = ec.generate_private_key(ec.SECP256R1())
        return key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    pem_a = _gen_pem()
    pem_b = _gen_pem()
    settings_a = Settings(
        environment="test",
        apns_key_id="KEYID12345",
        apns_team_id="TEAMID1234",
        apns_private_key=pem_a.decode("ascii"),
    )
    settings_b = Settings(
        environment="test",
        apns_key_id="KEYID12345",
        apns_team_id="TEAMID1234",
        apns_private_key=pem_b.decode("ascii"),
    )

    transport._apns_jwt_cache = None
    tok_a = transport._apns_provider_jwt(settings_a)
    tok_b = transport._apns_provider_jwt(settings_b)
    assert tok_a != tok_b

    # Simulate APNs rejecting with 403 ExpiredProviderToken -> cache must clear immediately.
    def _expired_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"reason": "ExpiredProviderToken"})

    orig_async_client = httpx.AsyncClient

    def _mock_client(*_args: Any, **_kwargs: Any) -> httpx.AsyncClient:
        return orig_async_client(transport=httpx.MockTransport(_expired_handler))

    monkeypatch.setattr(httpx, "AsyncClient", _mock_client)
    device = PushDevice(
        id=9,
        user_id=1,
        installation_id="install-apns-exp",
        platform=PushPlatform.IOS.value,
        native_push_token="abcdef0123456789abcdef0123456789",
        apns_environment=ApnsEnvironment.PRODUCTION.value,
    )
    payload = PushPayload(title="T", body="B", category="deadlines", event_type="test")
    outcome = asyncio.run(transport._send_apns(device, payload, settings_b))
    assert outcome.sent is False
    assert outcome.error == "ExpiredProviderToken"
    assert transport._apns_jwt_cache is None


def test_deadline_email_subject_sanitizes_newlines_in_company_name() -> None:
    user = User(id=7, email="kari@bedrift.no", full_name="Kari Nordmann", preferred_language="nb")
    frist = Frist(
        kind=Kind.MVA_MELDING,
        deadline=date(2026, 4, 10),
        label="MVA-melding 1. termin 2026",
        year=2026,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=True,
        done=False,
        termin=1,
    )
    item = deadline_rules.DueDeadlineNotification(
        company_id=1,
        frist=frist,
        stage=deadline_rules.DeadlineStage.REMINDER_7D,
        event_key="frist:1:mva_melding:2026:1:default:reminder_7d",
        time_sensitive=False,
        route="/frister/mva",
    )
    rendered = email_reminders.render_deadline_reminder_email(
        user=user,
        company_name="Bad\r\nBcc: attacker@evil.com AS",
        item=item,
        now=datetime(2026, 4, 3, 9, 30, tzinfo=OSLO),
        settings=Settings(environment="test"),
    )
    assert "\r" not in rendered.subject
    assert "\n" not in rendered.subject
    assert "Bad Bcc: attacker@evil.com AS" in rendered.subject


def test_psd2_unpaid_sweep_recovers_after_mid_sweep_rollback(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rolling back after invoice #1 fails must not expire invoice #2 (no MissingGreenlet)."""
    reg = register(client, email="unpaid-rb@example.no", full_name="Unpaid RB")
    user_id = int(reg["user"]["id"])
    created_co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": _org_id(reg),
            "orgnr": "910000004",
            "name": "Unpaid RB AS",
            "first_financial_year": 2026,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert created_co.status_code == 201, created_co.text
    company_id = int(created_co.json()["id"])

    # Create a customer and two overdue issued invoices.
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "name": "Kunde RB AS",
            "party_type": "kunde",
            "address_line": "Kundegata 2",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert cust.status_code == 201, cust.text
    party_id = int(cust.json()["id"])

    doc_ids: list[int] = []
    for idx in range(2):
        draft = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/faktura",
            json={
                "party_id": party_id,
                "issue_date": "2026-01-05",
                "due_date": "2026-01-15",
                "delivery_date": "2026-01-05",
                "delivery_place": "Oslo",
                "lines": [
                    {
                        "description": f"Konsulent {idx + 1}",
                        "quantity": "1",
                        "unit_price": "1000.00",
                        "tax_code": "3",
                    }
                ],
            },
        )
        assert draft.status_code == 201, draft.text
        did = int(draft.json()["id"])
        issued = write(client, "POST", f"/api/v1/companies/{company_id}/faktura/{did}/utsted")
        assert issued.status_code == 201, issued.text
        doc_ids.append(did)

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            now_dt = datetime(2026, 1, 20, 10, 0, tzinfo=OSLO)
            async with sessions() as db:
                user = await db.get(User, user_id)
                assert user is not None
                await notifications_service.register_device(
                    db,
                    user,
                    installation_id="install-unpaid-rb-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[unpaidRbTok123456]",
                )
                db.add(
                    BankConsent(
                        company_id=company_id,
                        provider="ztl",
                        external_consent_id="consent-unpaid-rb",
                        status=BankConsentStatus.AKTIV.value,
                        last_synced_at=datetime(2026, 1, 18, 12, 0, tzinfo=OSLO),
                    )
                )
                await db.commit()

            orig_notify = notifications_service.notify_unpaid_invoice
            delivered_docs: list[int] = []

            async def flaky_notify(
                db: AsyncSession, *, sales_document_id: int, **kwargs: Any
            ) -> int:
                if sales_document_id == doc_ids[0]:
                    raise IntegrityError("stmt", {}, Exception("simulated db error"))
                delivered_docs.append(sales_document_id)
                return await orig_notify(db, sales_document_id=sales_document_id, **kwargs)

            async def ok_sender(
                _device: PushDevice, _payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                return DeliveryOutcome(sent=True, provider="test")

            monkeypatch.setattr(notifications_service, "notify_unpaid_invoice", flaky_notify)
            transport.set_sender_override(ok_sender)
            try:
                async with sessions() as db:
                    summary = await psd2_unpaid.sweep_unpaid_invoices(db, now=now_dt)
                    assert summary.unpaid_notifications_sent == 1
                assert delivered_docs == [doc_ids[1]]
            finally:
                transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_claim_dedupe_key_truncates_consistently_on_lookup_and_insert(
    client: TestClient, database_url: str
) -> None:
    from myntos.domain.notifications.service.dispatch import _claim_dedupe_key

    reg = register(client, email="dedupe-len@example.no", full_name="Dedupe Len")
    user_id = int(reg["user"]["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            long_key = "k" * 240
            async with sessions() as db:
                first = await _claim_dedupe_key(
                    db,
                    dedupe_key=long_key,
                    user_id=user_id,
                    company_id=None,
                    category=NotificationCategory.DEADLINES,
                    event_type="test",
                )
                assert first is not None
                await db.commit()

                second = await _claim_dedupe_key(
                    db,
                    dedupe_key=long_key,
                    user_id=user_id,
                    company_id=None,
                    category=NotificationCategory.DEADLINES,
                    event_type="test",
                )
                assert second is None
        finally:
            await engine.dispose()

    asyncio.run(_run())
